# Architecture

The Timed-Lane Engine (TLE) is a chip that speaks serial protocols from software. It has three
small processors, called **lanes**, that drive and sample pins on exact clock cycles. Around
each lane sits the hardware that most wire protocols need and that software is worst at: a bit
clock that follows the sender, CRC, bit stuffing and line codes. Each lane also has a
small **trained decoder** that learns on a PC how to read a noisy signal, with a proven noise limit, and lane 0 can
**repair** a frame whose CRC is wrong. A new protocol is a new
program of at most 32 instructions, not a new chip.

This page explains the structure and why it looks this way. The exact behaviour of every
instruction and register is in [`isa.md`](isa.md), and programs are written with the
[`assembler`](assembler.md).

| | |
|---|---|
| Process and slot | IHP sg13cmos5l (130 nm), Tiny Tapeout 8x4 tiles |
| Clock | 60 MHz target, one clock domain ([timing by corner](area.md#2-timing)) |
| Lanes | 3, one instruction per clock each |
| Program memory | 32 instructions x 24 bits per lane, writable by the host |
| Trained decoder | in every lane: 3 neurons with 16 weights of 4 bits, and a 64-entry table |
| Frame repair | in lane 0: up to 4 wrong decisions per frame, CRCs up to 16 bits |
| Data path to the host | two 4 x 32-bit FIFOs per lane, over a 4-pin SPI port |
| Pins | 13 lane inputs, 15 lane outputs (8 of them bidirectional), 4 pins for the host |
| RTL | [`tt_um_piyushsingh0014_tle.v`](../src/tt_um_piyushsingh0014_tle.v) (top, host port, fabric), [`tle_lane.v`](../src/tle_lane.v) (one lane), [`tle_neural.v`](../src/tle_neural.v) (trained decoder), [`tle_repair.v`](../src/tle_repair.v) (frame repair) |

## 1. The idea

Programmable I/O blocks such as the RP2040's PIO show that a tiny state machine with exact
timing can replace many fixed peripherals. Such a machine is comfortable with UART, SPI or
WS2812, where the program only moves bits. It runs out of instructions on protocols like CAN
or USB, where every bit also has to go through a CRC, a stuffing counter and a line code, and
where the receiver has to keep adjusting its clock to the sender's.

Those jobs are the same few functions with different parameters. CAN stuffs after five equal
bits, USB after six ones. CAN uses a 15-bit CRC, USB a 5-bit and a 16-bit one. So the TLE keeps
the PIO-style program for what differs between protocols, which is framing, and gives each lane one
configurable copy of what repeats:

| Job | In the program | In hardware, set by configuration |
|---|---|---|
| Frame structure, handshakes, direction changes | yes | |
| Bit rate, sample point, clock recovery | picks the tick with `@b`, `@s`, `@m` | NCO and DPLL |
| CRC, stuffing, line code, differential pair | starts and stops them | coding chain |
| Arbitration and collision detection | branches on the flag | readback comparator |
| Which pin, open drain or push-pull | | pin fabric |

Packets, addresses and retries are left to the host's software, where time is not critical.

The result is that a CAN 2.0 transmitter with stuffing, CRC-15, arbitration and acknowledge
detection takes 30 instructions, a USB low-speed packet transmitter 10, and a Manchester
transmitter at 10 Mbit/s one.

## 2. The chip

![Block diagram of the chip](img/chip.svg)

- **Input stage.** All 16 inputs go through two flip-flops to bring them into the chip's clock domain.
  A glitch filter can be turned on per pad; it accepts a change only after 1 to 4 equal samples.
- **Lanes.** Each lane sees all inputs, the first two output pins of every lane, and the eight event
  flags as one 32-bit *source vector*, and picks eight of them as its **taps**. Seeing another lane's
  pins lets lanes be chained without using pads.
- **Pin fabric.** Every output pad chooses its driver: any of the eight pins of any lane, a host
  GPIO bit or the interrupt line. It also chooses push-pull, open drain, open source or inverted.
- **Event flags.** Eight bits that lanes and the host can set, clear and wait for. They synchronise
  lanes with each other and, through a mask, raise the IRQ line that any pad can carry.
- **Host port.** A 4-pin SPI target gives the host a 32-bit register bus. Programs, settings, FIFO
  words and debug state all go through it.
- **Global registers.** Lane enable, restart and single-step, the filters, the pad routes and a
  free-running 24-bit time counter used for edge time stamps.

After reset every pad route is off, so all bidirectional pads are inputs and the outputs stay low, except
the host's MISO pin, until the host configures the chip. This is one of the properties
[proved formally](verification.md#5-formal-proofs).

## 3. A lane

![Block diagram of one timed lane](img/lane.svg)

A lane fetches, decodes and executes one instruction in one clock. There is no pipeline and there are
no interrupts, so the cycle on which a pin changes can be read off the program.

Each instruction word carries three things that would otherwise cost extra instructions:

- a **tick tag** (`@b`, `@s`, `@m`): wait for the bit boundary, the sample point or the middle of
  the bit before executing;
- a **side-set** value: drive up to five pins at the same moment as the main operation, for example SCK while
  MOSI shifts;
- a **delay**: stay idle for some clocks afterwards.

### Bit clock

![NCO phase and resynchronisation](img/bit_timing.svg)

A 24-bit phase accumulator (NCO) advances every clock. One full turn is one bit time, whatever the
rate, so rates do not have to divide the system clock: 115,200 baud and 1.5 Mbit/s both come out of 60 MHz
with a resolution of 3.6 Hz. Each edge lands on the nearest clock, so the short-term error is one clock
(16.7 ns) and does not add up.

A receiver has to follow the sender's clock. The lane watches one tap for edges:

- **Hard sync** restarts the phase on an edge. It is used for a start bit or a start of frame.
- **Soft sync** measures how early or late an edge came and corrects the phase by at most the
  configured jump width (SJW). It ignores edges outside a window. This is the resynchronisation rule of
  CAN, and the USB receiver uses it to follow NRZI data.

In the tests, UART reception works with the sender 2.5% fast or 2% slow, USB low speed at the ±1.5% its
standard allows, and CAN with the sender 1% slow.

Two rate banks (`cfg 0` and `cfg 1`) let a program change speed inside a frame. The 1-Wire
program uses one for the reset pulse and one for the bit slots.

### Coding chain

![Transmit and receive coding chains](img/coding_chain.svg)

`out enc, 1` hands one bit to the transmit chain and waits for the bit boundary at which it goes out. If
the stuffer owes the line a stuff bit, the stuffer sends it first and the instruction simply waits one more bit. A
program therefore never counts stuff bits, and an end-of-frame symbol can never overtake one.

The receive chain samples the line at `@s`, removes stuff bits, updates the CRC and holds the result
until the program takes it with `in dec, 1`. The readback stage compares each sample with what the lane itself is
driving. A difference sets a sticky flag, which is how the CAN program loses arbitration.

Every stage can be left off. A lane with the whole chain off is a plain timed state machine, which
is what the UART, SPI, I2C, JTAG and SWD programs use.

### Trained decoder

A normal receiver decides each bit from one sample. If a false pulse hits that sample, the bit is wrong. The trained
decoder looks at the whole bit. Three neurons add up the line level over the bit, each with its own 16 weights, and a
table turns the signs of the three sums, for this bit and the one before, into the decoded bit. There is no multiplier: a
neuron only adds or subtracts a 4-bit weight.

The weights are not written by hand. The [training tool](../model/tle/train.py) finds them from a description of the signal or
from a recording. It then proves, for every possible sequence of bits, how far edges may move and how long a false pulse may last
before any bit can be wrong. The chip only runs the trained decoder, so its timing stays as exact as that of everything else.

It reads line codes that the one-sample receiver has no mode for, such as Miller, FM0 or pulse-width codes.

### Frame repair

The first neuron's sum also says how certain a bit is. Lane 0 remembers the four least certain bits of each
frame. If the CRC is wrong at the end, it tries the 15 ways to flip them, one per clock, and the first that makes the CRC
right is the repair. The program reports to the host which bits were changed, so the host decides whether to trust them.

### Shift registers and FIFOs

`OSR` and `ISR` shift 1 to 32 bits per instruction in either direction and can refill from or
empty into the FIFOs by themselves (`auto`). Because programs stall on an empty TX FIFO or a full RX
FIFO instead of losing data, the host has no exact deadlines except the ones the protocol
itself imposes.

## 4. Pins

| Pads | Use |
|---|---|
| `ui_in[4:0]` | lane inputs |
| `ui_in[5]`, `ui_in[6]`, `ui_in[7]`, `uo_out[7]` | host SPI: SCK, CS_n, MOSI, MISO |
| `uo_out[6:0]` | lane outputs through the fabric |
| `uio[7:0]` | lane inputs and outputs, each with its own direction |

Open-drain mode is built so that a wrong program cannot damage a shared bus: a pad in open-drain
mode never drives high, whatever the lane does, and one in open-source mode never drives low.

Timing seen from a program: a lane pin register changes at the end of the cycle that writes it, the
pad one clock later, and an input is visible to the lane two clocks after it reaches the pad. An
external loop back to the lane therefore takes about 4 to 5 clocks.

## 5. Host interface

The host is any 3.3 V SPI controller, on the Tiny Tapeout demo board the RP2350. A transaction is a command
byte, a 16-bit word address and any number of 32-bit words. Addresses count up by themselves except at a
FIFO, so a whole program or a FIFO refill is one burst.

Reads work up to about clk/14 (4 MHz at 60 MHz) and writes up to about clk/6, because the port
oversamples SCK with the system clock instead of using it as a clock. That keeps the chip in one
clock domain. Its cost is throughput: at 4 MHz the port carries at most 500 kB/s, which is enough for
the protocols shown here (CAN at 1 Mbit/s is 125 kB/s) but would not stream 10 Mbit/s Ethernet.

A word read from an RX FIFO is removed only after its last bit has been clocked out, so a read that is cut
short loses nothing.

The host side of every protocol is in [`hostlib.py`](../model/tle/hostlib.py), one Python file that runs
on a PC against the model and is written to run under MicroPython on the demo board.

## 6. Clock, reset and memories

- **One clock.** Everything runs on `clk`. The only gated clocks are the write enables of the program memory and of the decoder weights.
- **Reset.** Asynchronous assert and synchronous release behind two flip-flops. All flip-flops use the
  asynchronous reset pin that the library's cells have anyway.
- **Program memory** is an array of latches, one clock gate per row. A latch bit takes about half the area of a
  flip-flop bit here and needs no hold buffer. It is not reset, so the host must load a lane before
  enabling it. The timing argument for the latches is in [`area.md`](area.md#why-the-imem-constraint-is-safe).
- **Restart.** The host can restart one lane at any time. This clears its registers and FIFOs, keeps its program
  and settings, and does not disturb the other lanes.

## 7. Main design decisions

| Decision | Alternative | Why |
|---|---|---|
| Three lanes | Four lanes, the original plan | Four lanes synthesised to 51% of the area but could not be wired: the only horizontal signal layer reached 97%. The register map keeps the fourth slot. See [`area.md`](area.md#4-four-lanes) |
| No processor on the chip | A small RISC-V core with SRAM | It did not fit next to four lanes, and the demo board already has an RP2350 |
| Coding chain per lane | One shared chain, or software only | Three protocols can run at once, and CAN or USB framing fits in 32 instructions |
| Per-lane program memory | One shared memory, as in PIO | Every lane can fetch on every clock, with no arbitration and no change in timing when another lane is loaded |
| 24-bit instructions | 16 bits, as in PIO | Room for the tick tag, 8-bit immediates and a full side-set/delay field together |
| Stuff bits sent by hardware while the instruction waits | A one-bit buffer in front of the encoder | With a buffer, a stuff bit could collide with an end-of-frame symbol |
| Trained decoder with a proof | A neural network that names or reads any protocol | In our tests a decision tree named protocols almost as well, and a network's answer for unseen noise cannot be guaranteed. Three neurons are small enough to check every case |
| Frame repair in one lane | In all three | It costs as much area as a trained decoder, and one repaired receiver at a time is enough for the protocols we have |
| Python model as the specification | Prose, or the RTL itself | RTL, assembler, tests and documents are all checked against one executable description |

## 8. Known limits

These are real limits of this version. The first three came out of the
[blind protocol exercise](blind.md), where programs were written for protocols chosen after the design was frozen.

- The CRC only sees bits that pass through the coding chain, not bits that a program shapes by itself.
- There is no "edge or timeout" wait, so protocols that end a frame with silence need a counted polling loop or
  a length from the host.
- A counted pulse is limited to 255 ticks per FIFO byte in the program that uses this.
- Turning stuffing back on in the middle of a long run does not insert a stuff bit until the run ends. Programs
  start stuffed frames with `sync chain`, which avoids it.
- Frame repair cannot fix a wrong stuff bit, because that shifts every bit after it, and it can only count to bit 126.
- A trained decoder delivers a bit after its end. A program that must answer within the same bit, such as a CAN
  acknowledge, has to use the one-sample receiver.
- 32 instructions per lane. The CAN receiver uses all of them.
- Host throughput, as described in section 5.
- At 60 MHz, timing is met in the typical and fast corners but not in the slow corner (1.08 V, 125 °C), where the
  limit is about 54 MHz. See [`area.md`](area.md#2-timing).
