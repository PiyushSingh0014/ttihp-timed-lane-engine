# Assembler guide

This guide shows how to write, build and load a lane program. The machine itself is described in
[`architecture.md`](architecture.md), and the exact semantics of each instruction in
[`isa.md`](isa.md). The syntax follows the RP2040's pioasm where the two machines agree, so PIO
programs are a good starting point.

- [1. A first program](#1-a-first-program)
- [2. Running the assembler](#2-running-the-assembler)
- [3. Source files](#3-source-files)
- [4. Directives](#4-directives)
- [5. Instructions](#5-instructions)
- [6. Using the coding chain](#6-using-the-coding-chain)
- [7. Writing a new protocol, step by step](#7-writing-a-new-protocol-step-by-step)
- [8. Common mistakes](#8-common-mistakes)

## 1. A first program

This lane waits for a number N from the host and answers with N+1 pulses, each 1 µs high and 1 µs low.

```asm
; Send N+1 pulses, 1 us high and 1 us low. Host: write N to the TX FIFO.
.lane 0 burst
.tick 1000000              ; one tick per microsecond
.set_pins 0 1              ; `set pins` drives lane pin 0
.out_shift right           ; take words from bit 0 upwards
.pad uo0 0                 ; lane pin 0 appears on uo_out[0]

.wrap_target
    pull block             ; wait here, line low, until the host sends a count
    out x, 16              ; x = N
pulse:
    set pins, 1     @b     ; rising edge exactly on a tick
    set pins, 0     @b     ; falling edge one tick later
    jmp x--, pulse         ; runs in the gap before the next tick
.wrap
```

The `@b` tags carry the timing. `set pins, 1 @b` waits for the next tick and then executes, so the
instructions between two ticks do not affect the edges as long as they fit in the gap, here 60 clocks.
Changing `.tick` changes the speed and nothing else.

Save it as `burst.tla` and try it on the golden model, without any hardware. From `model/`, with `PYTHONPATH=.`:

```python
from tle.asm import assemble_file
from tle.hostlib import Tle
from tle.model import Engine
from tle.modelport import ModelPort

trace = []
def bus(uo, uio, oe):          # called every clock with the pad outputs
    trace.append(uo & 1)       # record uo_out[0]
    return 0, 0                # the inputs: (ui_in, uio_in)

chip = Tle(ModelPort(Engine(), bus))
chip.load(assemble_file('burst.tla'))
chip.send(0, [2])              # N = 2: three pulses
for _ in range(20):
    chip.idle()                # 32 clocks each

edges = [i for i in range(1, len(trace)) if trace[i] != trace[i - 1]]
print(len(edges), 'edges, gaps', [b - a for a, b in zip(edges, edges[1:])])
```

It prints `6 edges, gaps [60, 60, 60, 60, 60]`: three pulses, every edge exactly 60 clocks (1 µs) apart. The same `Tle` class
drives the real chip when it is given the SPI port of the demo board instead of the model
([`host/micropython`](../host/micropython/README.md)).

## 2. Running the assembler

Run it from the `model/` directory. It needs Python 3 and no packages.

```sh
cd model
PYTHONPATH=. python -m tle.asm ../examples/uart_tx.tla -l            # listing
PYTHONPATH=. python -m tle.asm ../examples/uart_tx.tla -o uart.json  # load image for the host library
PYTHONPATH=. python -m tle.asm ../examples/uart_tx.tla --c uart.h    # the same as a C array
```

| Option | Effect |
|---|---|
| `-l`, `--listing` | print the program words and the real tick rates (the default if no output file is given) |
| `-o FILE` | write a JSON load image |
| `--c FILE` | write a C header |
| `--clock HZ` | chip clock used to compute tick rates; default 60,000,000 |

The listing gives the exact rate the NCO can make and its error:

```
lane 0 (burst): 5 instructions
  tick bank 0: 1e+06 Hz requested, 999999.046 Hz actual (-1.0 ppm)
   0 4000a0             pushpull 0x00a0 sd=0
   1 300050             out 0x0050 sd=0
   2 640001  pulse:     set 0x0001 sd=0 @b
```

**Load image.** Both outputs hold the same thing: an ordered list of `(address, data)` register writes that configures
the lane, fills its program memory and sets the pad routes, and one last write that starts it. A loader
only has to do the writes in order. In JSON these are `writes` and `start`. In C they are the array
`<name>_writes` and the constants `<NAME>_START_ADDR` and `<NAME>_START_DATA`. The loader function itself is
yours to write, because it depends on your SPI driver.

An image sets all 15 pad routes. To run programs from several files at once, merge the routes instead of
letting the last image win. `Tle.load()` does this: pass it the `pads` value that the previous `load()` returned.

## 3. Source files

- One statement per line. `;` and `//` start a comment.
- `name:` defines a label. It may stand alone or in front of an instruction.
- Numbers are decimal, `0x` hexadecimal or `0b` binary, or a name from `.define`.
- A file can hold programs for several lanes. Each `.lane` starts a new one, and everything up to the next
  `.lane` belongs to it. `.clock`, `.define`, `.filter` and `.pad` routes apply to the whole chip.
- Each lane has room for 32 instructions.

Errors name the line and the reason, for example `line 2: delay 32 does not fit in 5 bits`.

## 4. Directives

### Lane, clock and program flow

| Directive | Effect |
|---|---|
| `.lane N [name]` | start the program and settings of lane N (0 to 2) |
| `.define NAME VALUE` | name a number |
| `.clock HZ` | chip clock for the tick rates that follow; overrides `--clock` |
| `.tick HZ [bank B]` | tick (`@b`) rate of NCO bank 0 (default) or 1 |
| `.wrap_target` | the next instruction is where the program continues after `.wrap` |
| `.wrap` | the previous instruction is the last one of the loop; costs no time |

### Pins

Lane programs use lane pin numbers 0 to 7 for outputs and tap numbers 0 to 7 for inputs. `.pad` and `.tap`
connect those to real pads, so a program moves to other pins by editing only these lines.

| Directive | Effect |
|---|---|
| `.pad PAD PIN [pp/od/os/inv]` | drive output pad `uo0`-`uo6` or `uio0`-`uio7` from lane pin PIN: push-pull (default), open drain, open source or inverted |
| `.tap I SRC` | tap I reads SRC: `ui0`-`ui7`, `uio0`-`uio7`, `lane1.0` (pin 0 or 1 of a lane), `evt2`, or a source number |
| `.set_pins BASE COUNT` | lane pins written by `set pins` and `set pindirs` |
| `.out_pins BASE COUNT` | lane pins written by `out pins`, `out pindirs`, `mov pins` and `mov pindirs` |
| `.side_set COUNT [opt]` | give COUNT bits of the delay field to side-set; with `opt` it can be left out per instruction and costs one more bit |
| `.side_pins BASE` | first lane pin driven by side-set |
| `.jmp_pin TAP` | tap tested by `jmp pin` and `jmp !pin` |
| `.filter N PAD...` | glitch filter on these input pads: accept a change after N+1 equal samples (N = 0 to 3) |

A `uio` pad drives only while its lane direction bit is 1, so programs that use one start with
`set pindirs, ...`. `uo` pads always drive.

### Shifting

| Directive | Effect |
|---|---|
| `.out_shift left/right [auto] [N]` | direction of `out`. `auto` refills OSR from the TX FIFO after N bits (default 32) |
| `.in_shift left/right [auto] [N]` | direction of `in`. `auto` pushes ISR to the RX FIFO after N bits (default 32) |
| `.match M VALUE [MASK]` | value and mask (default `0xFFFF`) for `cmp M`, M = 0 or 1 |

`left` works from the most significant bit (MSB first on the wire), `right` from the least significant.
The default is `left`.

### Clock recovery

Fractions of a bit are written as `75%` or `0.75`, from 0 up to but not including 1.

| Directive | Effect |
|---|---|
| `.sync_pin TAP [rise/fall/both]` | tap watched for edges, also the input of the receive chain |
| `.sample F [bank B]` | position of the sample tick `@s` in the bit |
| `.preset F` | phase loaded by a hard sync; `0%` puts the bit boundary on the edge |
| `.sjw F` | largest correction of one soft sync |
| `.window F` | soft sync ignores edges that are further than this from the boundary |

### Coding chain

| Directive | Effect |
|---|---|
| `.encoder nrz/nrzi/manchester [options]` | line code for `out enc` |
| `.decoder nrz/nrzi [options]` | turn on the receive chain and choose its line code |
| `.decoder neural` | receive with the trained decoder instead; needs the next two |
| `.neuron N w0 ... w15` | weights of neuron N (0 to 2), -7 to 7, one for each 1/16 of a bit |
| `.table 0x...` | the 64-entry decision table. `python -m tle.train` prints all these lines |
| `.repair T [pair]` | lane 0 only: frame repair from bits with a doubt below T (1 to 63); `pair` for NRZI |
| `.stuff N [ones/identical]` | stuff and destuff after N (1 to 7) ones or N identical bits; default `ones` |
| `.readback` | compare every received sample with the driven level and set `mismatch`; needs `.decoder` |
| `.crc poly=P [width=W] [init=zeros/ones] [xorout=zeros/ones] [residue=R] [src=tx/rx]` | CRC over transmitted or received data bits; defaults are width 16, zeros, zeros, 0, `tx` |

Options for `.encoder` and `.decoder`, which share one set of bits per lane: `pin P` (encoder output lane pin),
`diff` (drive the complement on pin P+1), `invert`, `toggle_on_1` or `toggle_on_0` (NRZI polarity; the default,
toggle on 0, is USB's) and `man_pol` (Manchester polarity: with it, 1 is low then high as in IEEE 802.3).

## 5. Instructions

```
label:  mnemonic operands   side N   [delay]   @b
```

The three modifiers are optional and can come in any order.

| Modifier | Meaning |
|---|---|
| `@b`, `@s`, `@m` | wait for the bit boundary, sample point or mid-bit tick, then execute |
| `side N` | drive the side-set pins with N, from the moment the instruction starts, even if it then stalls |
| `[N]` | stay idle for N clocks after the instruction completes |

Side-set and delay share five bits. With `.side_set 1` the longest delay is 15 clocks, with `.side_set 1 opt` it is 7.

| Instruction | What it does |
|---|---|
| `nop` | nothing; useful for its modifiers |
| `jmp LABEL` | jump |
| `jmp COND, LABEL` | jump if COND: `!x`, `!y`, `x--`, `y--` (true if non-zero, then decrement), `x!=y`, `pin`, `!pin`, `!osre` (OSR not used up), `!txe` (TX FIFO not empty), `match`, `crc_ok`, and the sticky flags `mismatch`, `stuff_err`, `edge`, which the test also clears |
| `wait P pin T` | wait until tap T is P |
| `wait P gpio SRC` | wait until any source is P, without using a tap |
| `wait P edge T` | wait for a change of tap T to P |
| `wait P evt K` | wait until event flag K is P |
| `in SRC, N` | shift N bits into ISR from `pins`, `x`, `y`, `null` (zeros), `time`, `isr` or `osr` |
| `in dec, 1` | shift in the next bit from the receive chain; waits for it |
| `out DST, N` | shift N bits from OSR to `pins`, `pindirs`, `x`, `y`, `null` (drop), `pc` or `isr` |
| `out enc, 1` | send one bit through the transmit chain; completes at `@b` |
| `push`, `pull` | move ISR to the RX FIFO, or the TX FIFO to OSR. Options: `iffull` or `ifempty`, `block` (default) or `noblock` |
| `mov DST, SRC` | copy; `!SRC` inverts and `::SRC` reverses the bits. DST: `pins`, `pindirs`, `x`, `y`, `osr`, `isr`, `pc`, `crc`. SRC: `pins`, `x`, `y`, `null`, `time`, `crc`, `isr`, `osr` |
| `set DST, V` | V = 0 to 255 into `pins`, `pindirs`, `x` or `y` |
| `set sym, V` | put a raw level on the encoder pin (bit 0) and, with `diff`, its partner (bit 1); completes at `@b` |
| `add x, V`, `add y, V` | add -128 to 127 |
| `cmp M` | set `match` if the last 16 bits shifted in equal match register M under its mask |
| `evt set K`, `evt clr K` | set or clear event flag K |
| `evt wait1 K`, `evt wait0 K` | wait for flag K to be 1 and clear it, or wait for it to be 0 |
| `sync hard` | restart the bit clock now |
| `sync arm` | restart it at the next edge on the sync pin |
| `sync soft`, `sync off` | start or stop following edges |
| `sync chain`, `sync clrf` | reset the coding chain, or clear the sticky flags |
| `sync nostuff`, `sync stuff` | turn stuffing off or on |
| `crc init`, `crc hold`, `crc run` | load the start value and run, pause, or continue |
| `crc fix [16]` | look for a frame repair; the 16 clocks of delay are the longest search |
| `mov DST, fix` | copy the repair word |
| `jmp fixed, L` | jump if the CRC was right or a repair was found |
| `cfg B` | use NCO bank B |

## 6. Using the coding chain

[`examples/usb_ls_tx.tla`](../examples/usb_ls_tx.tla) sends complete USB low-speed packets in 10 instructions:

```asm
.lane 1 usb_ls_tx
.tick 1500000
.encoder nrzi pin 0 diff   ; lane pin 0 = D-, lane pin 1 = D+ (complement)
.stuff 6 ones
.out_shift right auto 32
.set_pins 0 2
.pad uio0 0                ; D-
.pad uio1 1                ; D+

    set sym, 1                 ; J (D- = 1, D+ = 0) before enabling the drivers: no SE0 glitch
    set pindirs, 3
.wrap_target
    out x, 16                  ; bit count - 1 (right shift: low half first)
    out null, 16
    sync chain
bits:
    out enc, 1
    jmp x--, bits
    set sym, 0                 ; SE0 (after any pending stuff bit)
    set sym, 0                 ; two bit times of SE0
    set sym, 1                 ; J, then idle
.wrap
```

- The two directives `.encoder` and `.stuff` do the work that would otherwise fill the program: NRZI, the complementary
  D+ and the extra 0 after six ones.
- There are no tick tags. `out enc` and `set sym` always complete at a bit boundary, so the loop runs at the line rate.
- `sync chain` clears the stuffer's run counter. Start every stuffed frame with it.
- `set sym` bypasses the code to send levels that are not data. It waits for a stuff bit that is still due.

For the receive side, see [`usb_ls_rx.tla`](../examples/usb_ls_rx.tla) (hard sync, then soft sync, NRZI, end of packet)
and [`can_rx.tla`](../examples/can_rx.tla) (CRC check with an acknowledge in the same frame).

### Training a receiver

`tle.train` finds the weights and the table for a line code and prints the directives to paste into a program:

```
cd model
python -m tle.train manchester --rate 1e6 --edge 5%
```

`--edge` is how far edges may move, and the tool prints the proven limit: the longest false pulse that can never cause a
wrong bit. Frames that use clock recovery should give `--sjw` as well. `train()` takes a description of the signal,
which is a list of the levels for each bit, and `learn()` takes a recording with known bits. When the real
signal may differ from its description, teach from a recording: about 400 known bits are enough. `measure()` checks a
description against a recording. See [`can_rx_repair.tla`](../examples/can_rx_repair.tla) and
[`usb_ls_rx_repair.tla`](../examples/usb_ls_rx_repair.tla) for complete receivers.

## 7. Writing a new protocol, step by step

This is how the three [blind protocols](blind.md) were written.

1. **Find the time unit.** Pick the largest slot of which every pulse in the protocol is a whole multiple, and
   make it the tick. DShot600 uses 8 slots per bit, WS2812 uses 3, I2C 4.
2. **Decide who owns the clock.** If your side does, tag instructions with `@b`. If the other side sends a clock,
   use `wait` or the sticky `edge` flag and no ticks at all. If there is no clock line, sync the NCO to the data edges.
3. **Check for coding.** If the protocol has a CRC, stuffing or a line code, set up the chain and use `out enc` and `in dec`.
   Otherwise use `out pins` and `in pins`.
4. **Define the FIFO words.** Let the host do anything that is not urgent, such as addresses, checksums and
   retries. A good word has the count first and the data after it.
5. **Choose the idle state.** Decide what the line does while the lane waits at `pull` or `out`, and set it before
   turning on the drivers.
6. **Write the loop** with `.wrap_target` and `.wrap`, and read the listing for the tick error.
7. **Test on the model** against something that was not written from your program. `model/tests/buses.py` has device models to copy from.
   Then add a scenario to `model/tests/test_lockstep.py` to run it on the RTL as well.

Programs count ticks, not clocks, so a slow protocol can be simulated faster by lowering `--clock`.

## 8. Common mistakes

| Symptom | Cause |
|---|---|
| The lane does strange things after the last instruction | There is no `.wrap`. The program counter runs on to address 31 through memory that was never loaded. End with `.wrap` or a `jmp` |
| `out x, 8` gives 0 | The shift direction is `left`, so `out` takes the top bits. Use `.out_shift right` or place the data in the top bits |
| A loop runs once too often | `jmp x--` tests before it decrements, so x = N gives N+1 passes. Send N-1 |
| A `uio` pin never drives | Its direction bit is 0. Use `set pindirs`, `out pindirs` or `mov pindirs` |
| An SPI master reads the previous bit | An input is 2 clocks old and the output path adds more. Sample as late as possible, as in `spi_master.tla` |
| The first bit after a wait is short | The NCO runs freely. Tag the first edge with `@b`, or call `sync hard` first |
| Tick rates are all off by the same factor | The program was assembled for another clock. Use `--clock` or `.clock`, and put `.clock` above `.tick` |
| No stuff bit is inserted at the start of a frame | Stuffing was turned back on in the middle of a run. Use `sync chain` at the start of each frame |
| Two programs work alone but not together | The second image overwrote the first one's pad routes. Merge them (section 2) |
