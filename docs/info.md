## How it works

The Timed-Lane Engine is a reprogrammable protocol emulator. It has three **lanes**. Each lane is a small
processor that runs a program of up to 32 instructions, one per clock, and drives and samples pins with exact
timing. A new protocol is a new program. Unlike a plain programmable I/O block, every lane also has:

- a **bit clock** (NCO) that makes bit-boundary, sample-point and mid-bit ticks at any rate, and can follow the sender's clock
  with hard and soft synchronisation;
- a **coding chain**: CRC of any polynomial up to 32 bits, bit stuffing (USB and CAN styles), NRZ, NRZI and Manchester
  coding, differential outputs, and readback that detects lost arbitration;
- a **trained decoder**: three small neurons and a table that turn a noisy signal into bits. They are trained on a PC, which also
  proves how much noise they survive. Lane 0 can also repair a frame whose CRC is wrong;
- eight **input taps**, each of which can watch any input, another lane's pins or an event flag;
- two 4-word **FIFOs** to and from the host.

A **pin fabric** connects any lane pin to `uo_out[6:0]` and `uio[7:0]` as push-pull, open-drain, open-source or inverted
output. A host, such as the RP2350 on the demo board, loads programs and moves data through a 4-pin **SPI port**.

There are programs for UART, SPI (controller and target), I2C, CAN 2.0A, USB low-speed packets, JTAG, SWD, 1-Wire, PS/2,
WS2812, NEC infrared, Joybus, Manchester, DShot600, SENT and Wiegand. Three can run at the same time. The architecture, instruction
set, assembler guide and verification report are at
[github.com/PiyushSingh0014/ttihp-timed-lane-engine](https://github.com/PiyushSingh0014/ttihp-timed-lane-engine).

The clock is 60 MHz. Timing is met at 60 MHz in every corner, including the hot, low-voltage extreme (125 C, 1.08 V core).

## How to test

**First check, no programs needed.** Select the project, start a 60 MHz clock and release reset. Read register 0 over SPI: send the
bytes `03 00 00 00`, then clock in four more. They must be `54 4C 45 31` ("TLE1").

**SPI host port.** Mode 0, most significant bit first, SCK up to 4 MHz.

| Signal | Pin | Demo board RP2350 GPIO |
|---|---|---|
| SCK | `ui_in[5]` | 22 |
| CS_n | `ui_in[6]` | 23 |
| MOSI | `ui_in[7]` | 24 |
| MISO | `uo_out[7]` | 40 |

To write, send `02`, a 16-bit word address and 32-bit data words. To read, send `03`, the address and one dummy byte, then read 32-bit words.
The GPIO numbers are those of the current demo board (v3) in the Tiny Tapeout MicroPython SDK.

**UART test.**

1. On a PC, in the `model/` directory of the repository, assemble the two programs:
   `PYTHONPATH=. python -m tle.asm ../examples/uart_tx.tla -o uart_tx.json`, and the same for `uart_rx`.
2. Copy the JSON files, `model/tle/hostlib.py` and `host/micropython/tle_rp2350.py` to the demo board.
3. Connect `uo_out[0]` to `ui_in[0]` with a jumper wire. Make sure the RP2350 does not drive `ui_in[0]` itself:
   `Pin(17, Pin.IN)` releases it.
4. In the MicroPython prompt:

```python
from tle_rp2350 import SpiPort, load_json
import hostlib
tle = hostlib.Tle(SpiPort(sck=22, mosi=24, miso=40, cs_n=23))
tle.check_id()
pads = load_json(tle, 'uart_tx.json')
load_json(tle, 'uart_rx.json', pads)
uart = hostlib.Uart(tle)
uart.write(b'TLE')
print(uart.read(3))
```

It should print `b'TLE'`. The line runs at 3 Mbaud. For another rate, change `.tick` in both programs and assemble them again.

These steps are tested in simulation only, because the chip has not been made yet.

## External hardware

None is needed for the tests above. To talk to real devices, connect them to the pins that the program uses. All pins are 3.3 V and are not 5 V tolerant.

| Program | Connect | Extra parts |
|---|---|---|
| UART | `uo_out[0]` TX, `ui_in[0]` RX | 3.3 V USB-UART adapter |
| SPI controller | `uo_out[1]` SCK, `uo_out[2]` MOSI, `ui_in[1]` MISO | |
| I2C | `uio[0]` SDA, `uio[1]` SCL | pull-ups to 3.3 V, 2.2k to 4.7k |
| CAN | `uo_out[0]` TX, `ui_in[0]` RX | 3.3 V CAN transceiver |
| USB low speed | `uio[0]` D-, `uio[1]` D+ | series resistors, pull-up or pull-downs |
| 1-Wire | `uio[4]` | 4.7k pull-up to 3.3 V |
| PS/2 | `uio[2]` CLK, `uio[3]` DATA | 5 V level shifter |
| WS2812 | `uo_out[3]` | 5 V level shifter |
| Infrared | `uo_out[6]` | IR LED with a transistor |

The repository's `docs/wiring.md` has the details for every program.
