## How it works

The Timed-Lane Engine is a reprogrammable protocol emulator. Three identical **lanes** each run
a small program (32 instructions of 24 bits) that drives and samples pins with exact timing.
Unlike a plain PIO-style state machine, every lane has:

- an **NCO** (24-bit phase accumulator) that produces bit-boundary, sample-point and mid-bit
  ticks at any rate, plus a **DPLL** with hard and soft synchronisation (CAN-style
  resynchronisation jump width), so receivers track the sender's clock;
- a **coding chain**: CRC/LFSR (any polynomial up to 32 bits), bit stuffing and destuffing
  (USB/HDLC "ones" or CAN "identical" style), NRZ/NRZI/Manchester encoding and decoding,
  differential outputs, and readback mismatch detection for arbitration and collisions;
- eight **input taps** that select any pad, another lane's pin or an event flag.

A **pin fabric** routes lane pins to `uo_out[6:0]` and `uio[7:0]` as push-pull, open-drain,
open-source or inverted outputs. Programs, configuration and data move through a 4-pin
**SPI host port** (mode 0). The full instruction set is in
[`docs/isa.md`](isa.md); the assembler and a cycle-accurate Python model are in `model/`.

## How to test

1. Assemble a program, e.g. `python -m tle.asm examples/uart_tx.tla -o uart.json`
   (run from `model/` with `PYTHONPATH=.`).
2. From the demo board, write the image's register list over SPI
   (`ui_in[5]` SCK, `ui_in[6]` CS_n, `ui_in[7]` MOSI, `uo_out[7]` MISO; command `0x02`
   write / `0x03` read, 16-bit word address, 32-bit data words, one dummy byte before read data).
3. Write bytes to the lane's TX FIFO and watch `uo_out[0]` for 8N1 serial data.

Reading register 0 returns `0x544C4531` ("TLE1").

## External hardware

None required. Protocol tests use jumpers between pins or the target device (UART adapter,
SPI/I2C peripheral, CAN transceiver, USB low-speed device through series resistors).
