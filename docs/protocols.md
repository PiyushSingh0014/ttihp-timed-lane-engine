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
| `uart_tx`, `uart_rx` | 0, 1 | uo0 / ui0 | 1 byte each | reference UART encoder/decoder, ±2.5% baud error |
| `spi_master` | 2 | uo1 SCK, uo2 MOSI, ui1 MISO | 1 byte each | loopback |
| `ws2812`, `joybus`, `manchester_tx`, `ps2_rx` | | | | pulse-width / reference decoders |
| `can_tx` | 0 | uo0 TX, ui0 RX | frame bits | reference stuffing and CRC-15, ACK, arbitration loss |
| `usb_ls_tx` | 1 | uio0 D-, uio1 D+ | packet bits | reference NRZI, bit stuffing, CRC16 |
| `i2c_controller` | 0 | uio0 SDA, uio1 SCL (open drain) | 1 per byte | I2C target model with clock stretching |
| `jtag` | 0 | uo0 TCK, uo1 TDI, uo2 TMS, ui0 TDO | 16 TCK cycles | IEEE 1149.1 TAP model (IDCODE, BYPASS, USER) |
| `swd` | 1 | uo3 SWCLK, uio2 SWDIO | 1..32 bits | ADIv5 SW-DP model (line reset, DPIDR, CTRL/STAT, parity) |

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
