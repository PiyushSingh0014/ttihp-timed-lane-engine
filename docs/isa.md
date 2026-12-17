# Timed-Lane Engine ISA v1

Status: **v1, frozen 2026-12-05** (week 1). The executable specification is the golden model,
[`model/tle/model.py`](../model/tle/model.py); encodings and register fields come from
[`model/tle/isa.py`](../model/tle/isa.py), which also generates the RTL headers. Where this
document and the model disagree, the model wins and this document has a bug.

## 1. Machine overview

The chip has three identical **timed lanes**, 0 to 2. Each lane is a deterministic, single-issue state
machine that executes one instruction per clock from a private 32-entry instruction memory.
A lane owns:

| State | Width | Notes |
|---|---|---|
| `PC` | 5 | wraps from `wrap_top` to `wrap_bottom` |
| `X`, `Y` | 16 each | scratch registers and loop counters |
| `OSR`, `ISR` | 32 each | output and input shift registers, with shift counts 0..32 |
| TX FIFO, RX FIFO | 4 x 32 each | host writes TX, host reads RX |
| NCO phase | 24 | plus three registered tick flags `@b`, `@s`, `@m` |
| CRC/LFSR | 32 | programmable polynomial and width |
| flags | | `match`, sticky `mismatch`, `stuff_err`, `edge` |
| lane pins | 8 out + 8 dir | routed to pads by the pin fabric |
| input taps | 8 | each selects any of 32 sources (section 6) |

The register map and the encodings keep room for a fourth lane (slot 3) so that programs and
host code do not change if a later chip builds it. On this chip slot 3 is empty: its registers
read 0 and ignore writes, pad source 4 drives nothing, and tap sources 22-23 read 0.

Eight **event flags** are shared by all lanes and the host. The **host port** (a 4-pin SPI slave)
loads programs and configuration, moves FIFO data and reads state.

## 2. Timing model

Everything is synchronous to `clk` (60 MHz on the demo board). In each cycle a running lane:

1. If its delay counter is non-zero, decrements it and does nothing else.
2. Otherwise fetches `IMEM[PC]`. If the instruction has a tick tag and the lane is not yet
   *armed*, it stalls until that tick flag is high. Once the tick arrives the lane is armed for
   this instruction and stays armed while the instruction stalls for any other reason.
3. Applies side-set as soon as it is armed (even if the instruction then stalls).
4. Executes. If the instruction completes, `PC` advances (or jumps), the arm is cleared and
   the delay counter is loaded from the instruction's delay field.

**Ticks.** Each cycle the NCO adds `inc` (24 bits) to its phase. The registered flags are
`@b` when the phase wrapped (bit boundary), `@s` when it crossed the sample point
`sp << 16`, and `@m` when it crossed half a bit (`0x800000`). An instruction sees the flags
produced by the previous cycle's update. `inc = round(f_tick / f_clk * 2^24)`, so any rate is
available with 3.6 Hz resolution at 60 MHz; individual edges are quantised to one clock.

**Pins.** Lane pin registers update at the end of the cycle that writes them; the pad output
register adds one more cycle. Inputs pass a two-flop synchroniser (and an optional glitch
filter), so a lane sees a pad value 2 cycles after it reaches the pad. A round trip from a
lane output to a lane input through an external wire is therefore about 4-5 cycles; programs
that sample a slave's response (SPI MISO) should sample late in the bit (see
`examples/spi_master.tla`).

**Write priority** on lane pins within one cycle: coding-chain encoder < instruction
(`out`/`set`/`mov` to pins) < side-set.

## 3. Instruction word

```
 23    20 19 18 17        13 12                      0
+--------+-----+------------+-------------------------+
| opcode | tick| side/delay |        operands         |
+--------+-----+------------+-------------------------+
tick: 0 none, 1 @b (boundary), 2 @s (sample point), 3 @m (mid-bit)
```

The 5-bit side/delay field is split per lane by `side_count` (0..5, including the optional
enable bit) and `side_opt`, as in RP2040 PIO. Delay counts clock cycles after completion.

## 4. Instructions

| Op | Mnemonic | Operands [12:0] | Semantics |
|---|---|---|---|
| 0 | `jmp [cond,] target` | cond[8:5], target[4:0] | jump if cond. `x--`/`y--` test non-zero then decrement. Testing `mismatch`, `stuff_err` or `edge` clears that flag. |
| 1 | `wait pol src idx` | pol[7], src[6:5], idx[4:0] | stall until: `pin` tap level, `gpio` absolute source level, `evt` flag level, or `edge` (a transition to `pol` on a tap this cycle) |
| 2 | `in src, n` | src[7:5], n[4:0] (0 = 32) | shift `n` bits into ISR. `dec` takes the next decoded RX-chain bit (n = 1, stalls until one is ready). Autopush at threshold; stalls if the RX FIFO is full. |
| 3 | `out dst, n` | dst[7:5], n[4:0] | shift `n` bits out of OSR (autopull at threshold, stalls if the TX FIFO is empty). `enc` sends 1 bit through the TX chain (section 5). |
| 4 | `push`/`pull` `[iffull/ifempty] [block/noblock]` | dir[7], if[6], block[5] | as PIO. `pull noblock` on an empty FIFO copies X to OSR. |
| 5 | `mov dst, [!/::]src` | dst[7:5], op[4:3], src[2:0] | copy with optional invert or bit-reverse |
| 6 | `set dst, imm8` | dst[10:8], imm[7:0] | `pins`, `pindirs`, `x`, `y`, or `sym` (raw line symbol, section 5) |
| 7 | `evt op k` | op[4:3], k[2:0] | `set`, `clr`, `wait1` (wait for 1, then clear it), `wait0` |
| 8 | `sync mode` | mode[2:0] | `hard` (phase := preset), `arm` (hard-sync on next qualifying edge), `soft` / `off` (DPLL tracking on/off; `off` also disarms), `clrf` (clear sticky flags), `chain` (reset coding-chain state), `nostuff`, `stuff` |
| 9 | `crc op` | op[1:0] | `init` (load all-0/all-1 and run), `hold`, `run` |
| 10 | `cmp m` | m[0] | `match := ((window ^ value_m) & mask_m) == 0`; window is the 16 most recently shifted ISR bits |
| 11 | `add x/y, imm` | dst[8], imm[7:0] signed | |
| 12 | `cfg b` | bank[0] | select NCO bank (rate and sample point), e.g. for CAN-FD data phase |
| 13-15 | reserved | | execute as NOP |

`nop` assembles to `mov y, y`.

**JMP conditions:** 0 always, 1 `!x`, 2 `x--`, 3 `!y`, 4 `y--`, 5 `x!=y`, 6 `pin` (tap
`jmp_tap`), 7 `!osre`, 8 `match`, 9 `mismatch`, 10 `crc_ok`, 11 `stuff_err`, 12 `edge`,
13 `!txe` (TX FIFO not empty), 14 `!pin`, 15 never.

**Sources and destinations:**

| | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|---|
| `in` src | pins (taps) | x | y | null | dec | time | isr | osr |
| `out` dst | pins | pindirs | x | y | null | enc | pc | isr |
| `mov` dst | pins | pindirs | x | y | osr | isr | pc | crc |
| `mov` src | pins | x | y | null | time | crc (final) | isr | osr |
| `set` dst | pins | pindirs | x | y | sym | | | |

`time` is the 24-bit timebase captured at the last qualifying edge on the sync tap.

## 5. Coding chain

Each lane has a TX chain (CRC -> bit stuffer -> line encoder -> lane pin `enc_pin`) and an RX
chain (sync tap -> decoder -> destuffer -> CRC -> one-bit holding register). Every stage can be
left unconfigured, in which case the lane behaves like a PIO state machine.

**TX.** `out enc, 1` and `set sym, v` complete only at a `@b` tick at which no stuff bit is
due; if one is due, the stuffer sends it at that tick and the instruction waits for the next
boundary. So a TX program never runs ahead of the line, stuff bits are never lost, and an
end-of-frame symbol always lands after the last stuffed bit.

- **Stuffer:** after `stuff_n` (1-7) consecutive ones (`ones` mode, USB/HDLC) or identical
  bits (`identical` mode, CAN), insert the complement. Disabled by `stuff_n = 0` or
  `sync nostuff`. Stuff bits are not fed to the CRC. The run counter keeps counting (up to 7)
  while stuffing is off and is cleared only by `sync chain`, `set sym` or a restart, so start
  every stuffed frame with `sync chain`; `sync stuff` in the middle of a run already longer
  than `stuff_n` inserts nothing until the run breaks (found by the formal proof, see
  `docs/verification.md`).
- **Encoder:** `nrz`, `nrzi` (toggle on 0 by default, or on 1), `manchester` (second half
  driven at `@m`), optional `invert` and `diff` (lane pin `enc_pin+1` = complement).
- **`set sym, v`:** drives `v[0]` on `enc_pin` and, with `diff`, `v[1]` on `enc_pin+1`; resets
  the stuffer run and the NRZI reference. Used for USB SE0/J/K, CAN recessive, idle states.

**RX.** At every `@s` tick (if `rx_en`): sample the sync tap; if `readback` is enabled, set
the sticky `mismatch` flag when the sample differs from the lane's own `enc_pin` (this is CAN
and I2C arbitration and collision detection); decode NRZ/NRZI; drop stuff bits (setting the
sticky `stuff_err` flag if a stuff bit has the wrong value); update the CRC; and place the bit
in the holding register for `in dec`. Manchester RX is NRZ sampled at 3/4 bit with the DPLL
tracking mid-bit transitions.

**CRC:** Galois LFSR, MSB of the `crc_width`-bit register first:
`fb = crc[w-1] ^ bit; crc = (crc << 1) & mask; if fb: crc ^= poly`. Fed from TX data bits or
RX data bits (`crc_src`). `crc_ok` compares the raw register with `crc_res`. `mov src crc`
returns the register XORed with all-ones if `crc_xor_ones`. Covers parity (`x+1`), CRC-5/16
(USB), CRC-15 (CAN), CRC-8, CRC-16-CCITT and CRC-32.

## 6. NCO, DPLL, taps and edges

- **Qualifying edge:** a transition of the sync tap (`sync_tap`) in the direction(s) selected
  by `sync_edge` (rise, fall, both). It sets the sticky `edge` flag and captures the timebase.
- **Hard sync:** `sync hard`, or an armed qualifying edge, sets the phase to
  `hs_preset << 16` and suppresses ticks for that cycle.
- **Soft sync (DPLL):** on a qualifying edge with soft sync on, the phase error `e` (top 8 bits
  of the phase, signed: negative means the edge came early) is corrected by
  `clamp(e, -sjw, +sjw)` if `|e| <= window`. `sjw` and `window` are in 1/256 of a bit. This is
  CAN's resynchronisation jump width, and with a window it tracks Manchester or NRZI data.
- **Taps:** each of the 8 taps selects one of 32 sources: `ui_in[0..7]` (0-7), `uio_in[0..7]`
  (8-15), lane `k` pin `j` (16 + 2k + j, for lane chaining; 22-23 read 0 because lane 3 is
  not built), event flag `i` (24 + i).

## 7. Pin fabric

Each output-capable pad (`uo_out[0..6]`, `uio[0..7]`) has an 8-bit route:
`src[2:0]` (0 off, 1-3 lane 0-2, 4 reserved for lane 3 and drives nothing, 5 host GPIO,
6 IRQ), `bit[5:3]` (lane pin), `mode[7:6]` (0 push-pull, 1 open drain, 2 open source,
3 inverted). Open drain drives low when the lane pin is 0 and its direction bit is 1, and
releases the pad otherwise; it never drives high.
`uo_out` pads ignore the direction bit. `uo_out[7]` is the host MISO. After reset every route
is "off", so all `uio` pads are inputs. Inputs have a 2-flop synchroniser and an optional
per-pad glitch filter (a change is accepted after `N+1` consecutive cycles, `N` = 0..3).

## 8. Host port

SPI mode 0 on `ui_in[5]` SCK, `ui_in[6]` CS_n, `ui_in[7]` MOSI, `uo_out[7]` MISO, MSB first.
Transaction: command byte (`0x02` write, `0x03` read), 16-bit word address, then 32-bit words.
Reads have one dummy byte after the address. Addresses auto-increment except at the FIFO ports.
Each read word is fetched at its first falling SCK edge, and an RX FIFO entry is popped only
after its 32nd bit has been clocked out, so a read that ends early never loses data.
SCK must be at most about clk/14 for reads (4 MHz at 60 MHz) because of the input
synchroniser; writes work up to about clk/6.

| Address | Register |
|---|---|
| `0x00` | ID = `0x544C4531` ("TLE1") |
| `0x01` | CTRL: [3:0] lane enable (bit 3 is stored but there is no lane 3); write 1 to [7:4] restarts lanes (clears all dynamic lane state and FIFOs, keeps configuration and IMEM) |
| `0x02` | EVT: [7:0] event flags, [15:8] IRQ mask |
| `0x03` | FILT: [15:0] per-pad filter enable (ui 0-7, uio 8-15), [17:16] N |
| `0x04` | TIME: 24-bit timebase (read only) |
| `0x05` | STEP: write [3:0] to run those lanes for exactly one cycle |
| `0x06` | HGPIO: [15:0] value, [31:16] direction for pads routed to `hgpio` |
| `0x08`-`0x0B` | PADCFG: four pad routes per word, pad `4n+i` in byte `i` |
| `0x40 + 0x20*L` | lane `L` registers (below) |
| `0x100 + 0x20*L + i` | lane `L` IMEM word `i` (write only) |

IMEM is a latch array and is not cleared by reset: load a lane's program before enabling it.

Lane registers (offsets): `0x00` SHIFTCTL, `0x01` PINCTL, `0x02`/`0x03` TAPS, `0x04`/`0x05` NCO
banks, `0x06` NCOSP (sample points, hard-sync preset), `0x07` DPLL (SJW, window), `0x08` CHAIN,
`0x09` CRCPOLY, `0x0A` CRCRES, `0x0B`/`0x0C` MATCH (value, mask), `0x10` TXF (write), `0x11` RXF
(read pops; 0 when empty), `0x12` FSTAT, `0x13` PC and flags, `0x14` X/Y, `0x15` ISR, `0x16` OSR,
`0x17` CRC, `0x18` TSTAMP. Bit fields are listed in `FIELDS` in `model/tle/isa.py`.

## 9. Assembler

`python -m tle.asm prog.tla -l` lists; `-o image.json` and `--c image.h` write a load image
(an ordered list of register writes). Syntax follows pioasm: labels, `.wrap_target`/`.wrap`,
`side N`, `[delay]`, plus `@b`/`@s`/`@m` tick tags. Directives:

| Directive | Effect |
|---|---|
| `.lane N name` | start lane N's program and settings |
| `.tick HZ [bank B]`, `.sample P%`, `.preset P%`, `.sjw P%`, `.window P%` | NCO and DPLL |
| `.side_set N [opt]`, `.side_pins B`, `.out_pins B N`, `.set_pins B N` | lane pin groups |
| `.tap I SRC`, `.jmp_pin T`, `.sync_pin T [rise/fall/both]` | inputs (`ui3`, `uio5`, `lane1.0`, `evt2`) |
| `.out_shift left/right [auto] [N]`, `.in_shift ...` | shift direction, autopull/autopush |
| `.encoder nrz/nrzi/manchester [pin P] [diff] [invert] [toggle_on_1] [man_pol]` | TX chain |
| `.decoder nrz/nrzi [invert]`, `.stuff N ones/identical`, `.readback` | RX chain |
| `.crc poly=P width=W init=zeros/ones xorout=zeros/ones residue=R src=tx/rx` | CRC |
| `.match M VALUE [MASK]` | match registers |
| `.pad PAD PIN [pp/od/os/inv]`, `.filter N PAD...`, `.clock HZ`, `.define` | chip-level |

## 10. Changes from the draft in the approach report

- Opcode map kept; JMP target is 5 bits (32-entry IMEM), condition 4 bits.
- `out enc` and `set sym` complete at the bit boundary instead of loading a one-bit buffer
  (a buffer let stuff bits collide with end-of-frame symbols).
- Lane inputs are 8 configurable taps rather than a contiguous `IN_BASE` window.
- `WAIT` on a global-time compare and the per-pad 0-3 cycle input delay were left out of v1.
- `sync` gained `clrf`, `chain`, `nostuff` and `stuff`; CRC init and final XOR are all-zeros or
  all-ones (other init values via `mov crc, x`).
