# Protocol programs

Every program in [`examples/`](../examples) runs on one lane and is checked in
`model/tests/` against independent reference code: device models in
[`buses.py`](../model/tests/buses.py) and encoders/decoders in [`refs.py`](../model/tests/refs.py),
written from the protocol specifications without using the TLE model. Each new program also
runs in lockstep on the RTL (`test_lockstep.py`), which must match the model on every pad,
every cycle.

The host talks to a lane through its TX and RX FIFOs (4 words each). The formats below are
what the host library sends and receives.

## Summary

| Program | Lane | Pins | Words | Checked against |
|---|---|---|---|---|
| `uart_tx`, `uart_rx` | 0, 1 | uo0 / ui0 | 1 byte each | reference UART encoder/decoder, sender 2.5% fast to 2% slow |
| `spi_master` | 2 | uo1 SCK, uo2 MOSI, ui1 MISO | 1 byte each | loopback |
| `ws2812`, `joybus`, `manchester_tx`, `ps2_rx` | | | | pulse-width / reference decoders |
| `can_tx` | 0 | uo0 TX, ui0 RX | frame bits | reference stuffing and CRC-15, ACK, arbitration loss |
| `usb_ls_tx` | 1 | uio0 D-, uio1 D+ | packet bits | reference NRZI, bit stuffing, CRC16 |
| `i2c_controller` | 0 | uio0 SDA, uio1 SCL (open drain) | 1 per byte | I2C target model with clock stretching |
| `jtag` | 0 | uo0 TCK, uo1 TDI, uo2 TMS, ui0 TDO | 16 TCK cycles | IEEE 1149.1 TAP model (IDCODE, BYPASS, USER) |
| `swd` | 1 | uo3 SWCLK, uio2 SWDIO | 1..32 bits | ADIv5 SW-DP model (line reset, DPIDR, CTRL/STAT, parity) |
| `spi_target` | 2 | ui2 SCK, ui3 CS_n, ui4 MOSI, uo5 MISO | 1 per byte | SPI controller stimulus, mid-byte deselect |
| `ps2_host_tx` | 0 | uio2 CLK, uio3 DATA (open drain) | 1 per byte | PS/2 device model (inhibit, request-to-send, ACK) |
| `onewire` | 1 | uio4 (open drain) | 1 per reset or byte | DS18B20-like device: presence, READ ROM, scratchpad, CRC-8 |
| `nec_ir_tx` | 2 | uo6 (IR LED) | 1 per frame | NEC decoder working from the carrier bursts |
| `usb_ls_rx` | 0 | uio0 D-, uio1 D+ | packet bits + status | reference NRZI/stuffing encoder at ±1.5%, and `usb_ls_tx` loopback |
| `blind/dshot600`, `blind/sent_tx`, `blind/wiegand_rx` | 0, 2, 1 | uo0 / uo4 / uio5-6 | see [blind.md](blind.md) | decoders written from the public docs only |
| `can_rx` | 1 | ui0 RX, uo1 TX (ACK) | header + bit string | reference frames at 1% clock error, DLC 0/2/8, bad CRC; `can_tx` loopback |
| `can_rx_repair` | 0 | ui0 RX | header + bit string + repair word | reference frames with damaged bits; listen only |
| `usb_ls_rx_repair` | 0 | uio0 D-, uio1 D+ | packet bits + repair word + status | reference packets with damaged bits |

## I2C controller (`i2c_controller.tla`)

Open-drain SDA and SCL on `uio0`/`uio1` with external pull-ups. Each bit is four quarter-bit
ticks; 1.5 MHz ticks give SCL of about 360 kHz (fast mode; `.tick 400000` gives standard
mode). After releasing SCL the lane waits until SCL is really high and restarts its quarter
clock there (`sync hard`), so clock stretching by a target never shortens the high phase.

TX word, one per byte:

| Bits | Meaning |
|---|---|
| 31 | START (or repeated START) before the byte |
| 30 | STOP after the byte |
| 29 | no byte: only the START and/or STOP |
| 28:21 | byte to send; `0xFF` to read |
| 20 | ACK bit to send: 1 when writing, 0 to ACK a byte being read, 1 to NACK the last one |

RX word, one per byte: `[8:1]` the byte seen on SDA, `[0]` the ACK bit seen (0 =
acknowledged). For writes, `[8:1]` echoes what was sent; a difference means another
controller won arbitration. Between commands the lane holds SCL low, so the bus stays owned
until the host sends the next byte or a STOP.

Example, write 0x5A to register 0x10 of the device at 0x50, then read it back:

```
START 0xA0, 0x10, 0x5A + STOP
START 0xA0, 0x10, START 0xA1, read + NACK + STOP
```

## JTAG (`jtag.tla`)

TCK on side-set, TDI and TMS changed on the falling edge of TCK, TDO sampled just after the
rising edge (the target changes TDO on falling edges). 2 MHz ticks give TCK = 1 MHz.

TX word: 16 TCK cycles; cycle `i` uses bit `2i` as TDI and bit `2i+1` as TMS. RX word: the
16 TDO bits of the same cycles in `[31:16]` (cycle 0 in bit 16). Sequences are padded to
16 cycles in a stable TAP state (TMS = 0 in Run-Test/Idle). The host library turns IR and DR
scans into these words and picks the TDO bits back out.

## SWD (`swd.tla`)

SWCLK on `uo3`, SWDIO on `uio2` (push-pull, released for reads). The lane moves raw bit
strings and the host builds SWD transfers from them, as debug probes built on RP2040 PIO do.

TX word: `[4:0]` = number of bits - 1, `[5]` = read. A write is followed by one data word
(LSB first). RX word, one per read: the bits in `[31:32-n]` (shift right by `32-n`).

| Transfer | Commands |
|---|---|
| line reset | write 32 ones, write 24 ones, write 8 zeros |
| read register | write 8 (request), read 4 (turnaround + ACK), read 32 (data), read 2 (parity + turnaround) |
| write register | write 8 (request), read 5 (turnaround + ACK + turnaround), write 32, write 1 (parity), write 8 zeros |

The tests check that the probe and the target never drive SWDIO at the same time.

## SPI target (`spi_target.tla`)

Mode 0, MSB first, 8-bit frames, driven by an external controller on `ui2` SCK, `ui3` CS_n
and `ui4` MOSI; MISO on `uo5`. The SCK rising edge sets the lane's sticky edge flag; the lane
takes MOSI and puts out the next MISO bit at once, so MISO is stable for most of a period
before the edge that samples it. SCK up to about clk/16 (3.75 MHz at 60 MHz).

TX word: the reply byte in `[31:24]`; 0x00 goes out when none is queued. When a byte ends with
CS_n still low the lane fetches the next reply straight away, so queue the replies of one
transaction at a time. RX word: the byte received in `[7:0]`. Raising CS_n mid-byte drops
the partial byte and resynchronises. CS_n must be high (deselected) when the lane starts,
or the lane takes the first queued reply at once.

## PS/2 host-to-device (`ps2_host_tx.tla`)

Sends command bytes to a keyboard or mouse on the same pads as `ps2_rx.tla` (`uio2` CLK,
`uio3` DATA, open drain). The lane holds CLK low for at least 100 us (one whole 10 kHz tick),
pulls DATA low, releases CLK, then follows the device's clock: DATA changes after each
falling edge, the stop bit releases it, and the 11th clock carries the device's ACK.

TX word: `[7:0]` data, `[8]` odd parity. RX word: `[31]` = 0 if the device acknowledged.

## 1-Wire (`onewire.tla`)

Standard-speed 1-Wire master on `uio4` (open drain, external pull-up), using both NCO banks:
3 us ticks for bit slots and 8 us ticks for the 480 us reset. Every slot is 66 us; write-1 and
read slots are the same (6 us low, sample at 15 us), so reading a byte is writing 0xFF.

TX word: `1` = reset and presence detect; `byte << 1` = send one byte LSB first. RX word:
after a reset, `[31]` = 0 if a device answered; after a byte, the 8 bits seen on the line
in `[31:24]`.

## NEC infrared transmitter (`nec_ir_tx.tla`)

Drives an IR LED on `uo6` with the 38 kHz carrier made by the lane itself (one tick per half
carrier period), so no external modulator is needed. NEC unit = 21 carrier periods
(552.6 us). TX word: the 32 frame bits, bit 0 first: `address | ~address << 8 | command << 16
| ~command << 24`. The test decodes the frame from the carrier bursts alone.

## USB low-speed receiver (`usb_ls_rx.tla`)

Listens on the same pads as `usb_ls_tx.tla`. The coding chain decodes NRZI and drops stuffed
bits; the NCO hard-syncs on the first SYNC edge and the DPLL follows every edge after it, so
a sender off by ±1.5% (the USB low-speed limit) is received correctly. SE0 is seen through
the taps: taps 2-7 select a source that always reads 0, so `mov x, pins` is zero only when
both D- and D+ are low.

RX words per packet: the bits from SYNC to the CRC, 32 per word, first bit in bit 0; then a
word with the remaining bits at the top; then a status word whose `[15:0]` is
`0xFFFF - bits`. The last data word carries one extra bit (the SE0 sample), so it holds
`(bits + 1) % 32` bits. Event flag 0 is set after the status word.

## CAN receiver with ACK (`can_rx.tla`)

A classic CAN 2.0A node (11-bit ID, DLC 0-8). The NCO hard-syncs on the start-of-frame edge
and resynchronises (SJW 15%) on every recessive-to-dominant edge. The coding chain removes
stuffed bits and checks CRC-15; when the CRC is right the lane drives the ACK slot dominant on
`uo1`. The program uses all 32 instruction slots.

RX words per frame: word 0 holds the 15 bits SOF, ID, RTR, IDE, r0 in `[14:0]`; then the DLC,
data and CRC bits as one MSB-first string, 32 per word, the last word holding the rest in its
low bits (19 + 8 x DLC bits). Event flag 4 = frame received and acknowledged, 5 = CRC error.
Error frames and overload frames are not generated.

## Receivers for noisy lines (`can_rx_repair.tla`, `usb_ls_rx_repair.tla`)

These two use the trained decoder and frame repair in lane 0. They send the same bits to the host as the plain receivers,
followed by a repair word that says which bits to flip; `hostlib.repair()` applies it. The CAN program never
acknowledges a frame, because a repaired frame should not be confirmed to its sender.

Frames received correctly on the golden model (75 CAN frames and 60 USB packets per line):

| Line | Plain receiver | Trained decoder | Decoder and repair |
|---|---:|---:|---:|
| CAN, edges jitter by 12% of a bit (one sigma) | 5% | 95% | 96% |
| CAN, 15% | 1% | 76% | 80% |
| CAN, 3% jitter and false pulses in 3% of the bits | 25% | 100% | 100% |
| USB, 12% | 93% | 93% | 95% |
| USB, 15% | 73% | 75% | 85% |
| USB, false pulses | 83% | 98% | 98% |

Most of the CAN gain under jitter comes from where the bit is judged: `can_rx` samples at 75% of the bit, as networks with long
cables need, and with `.sample 50%` it reaches 95% and 73%. Under false pulses that only brings it to 57%.
At 15% jitter 3 of the 60 USB packets were accepted with wrong data by all three receivers, because a CRC cannot catch everything.

Start-up: `uo` pads come out of reset low, and a lane pin reads 0 until the program's first
`set pins, 1`, so `uo0` of `can_tx` is dominant for a few clocks when the lane starts (and
for the whole time before the program is loaded). Keep the CAN transceiver in standby until
the lanes run. A receiver started at the same clock on the same bus takes that pulse for a
start of frame; `test_can_tx_to_rx_loopback` models the standby by holding the bus recessive.

`usb_ls_tx.tla` was changed to put the bus in J before enabling its drivers; before, the pads
showed SE0 for up to one bit at start-up, which a receiver takes as a packet.

## Host library (`model/tle/hostlib.py`)

One plain-Python file that runs both on a PC and, under MicroPython, on the RP2350 of the
Tiny Tapeout demo board. `Tle(port)` loads assembler images (`load()` returns the merged pad
routes so several programs can share the chip), starts and stops lanes, and moves FIFO words
(`send()` keeps draining RX while it waits for TX room, so a lane never stalls). On top of it
there is one class per program: `Uart`, `I2c` (raises `Nack`), `Jtag`, `Swd` (checks ACK and
parity), `SpiTarget`, `Ps2Host`, `OneWire`, `NecTx`, `UsbLsRx`, `Can`, plus helpers for the
blind programs (`dshot_frame`, `sent_frame_pulses`, `wiegand26_decode`).

A port is anything with `write(addr, words)`, `read(addr, n)` and `idle()`:

- `tle.modelport.ModelPort(Engine(), bus)` drives the golden model with zero-time register
  access; `bus(uo, uio, oe)` returns the pad inputs (the device models in
  `model/tests/buses.py` fit here).
- `tle.modelport.PinPort` does the same through the chip's real 4-pin SPI host port, bit by
  bit, as the board does.
- `host/micropython/tle_rp2350.py` `SpiPort` drives the real chip; see
  `host/micropython/README.md`.

`model/tests/test_hostlib.py` runs every class against the device models.
