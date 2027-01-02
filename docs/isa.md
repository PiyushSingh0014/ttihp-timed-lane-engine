# Timed-Lane Engine ISA v1

Status: **v1, frozen 2026-12-05**. The executable specification is the golden model,
[`model/tle/model.py`](../model/tle/model.py); encodings and register fields come from
[`model/tle/isa.py`](../model/tle/isa.py), which also generates the RTL headers. Where this
document and the model disagree, the model wins and this document has a bug.

This is the reference manual. [`architecture.md`](architecture.md) explains the design and shows block diagrams,
and [`assembler.md`](assembler.md) shows how to write programs.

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
| 5 | `mov dst, [!/::]src` | dst[7:5], op[4:3], src[2:0] | copy with optional invert (op 1) or bit-reverse (op 2). `mov dst, fix` is op 3: the repair word (section 5) |
| 6 | `set dst, imm8` | dst[10:8], imm[7:0] | `pins`, `pindirs`, `x`, `y`, or `sym` (raw line symbol, section 5) |
| 7 | `evt op k` | op[4:3], k[2:0] | `set`, `clr`, `wait1` (wait for 1, then clear it), `wait0` |
| 8 | `sync mode` | mode[2:0] | `hard` (phase := preset), `arm` (hard-sync on next qualifying edge), `soft` / `off` (DPLL tracking on/off; `off` also disarms), `clrf` (clear sticky flags), `chain` (reset coding-chain state), `nostuff`, `stuff` |
| 9 | `crc op` | op[1:0] | `init` (load all-0/all-1 and run), `hold`, `run`, `fix` (look for a frame repair, section 5) |
| 10 | `cmp m` | m[0] | `match := ((window ^ value_m) & mask_m) == 0`; window is the 16 most recently shifted ISR bits |
| 11 | `add x/y, imm` | dst[8], imm[7:0] signed | |
| 12 | `cfg b` | bank[0] | select NCO bank (rate and sample point), e.g. for CAN-FD data phase |
| 13-15 | reserved | | execute as NOP |

`nop` assembles to `mov y, y`.

**JMP conditions:** 0 always, 1 `!x`, 2 `x--`, 3 `!y`, 4 `y--`, 5 `x!=y`, 6 `pin` (tap
`jmp_tap`), 7 `!osre`, 8 `match`, 9 `mismatch`, 10 `crc_ok`, 11 `stuff_err`, 12 `edge`,
13 `!txe` (TX FIFO not empty), 14 `!pin`, 15 `fixed` (the CRC
was right or a repair was found; never true in a lane without the repair unit).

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
in the holding register for `in dec`. Manchester can be received as NRZ sampled at 3/4 bit with
the DPLL tracking the mid-bit transitions; no example program does this yet.

**CRC:** Galois LFSR, MSB of the `crc_width`-bit register first:
`fb = crc[w-1] ^ bit; crc = (crc << 1) & mask; if fb: crc ^= poly`. Fed from TX data bits or
RX data bits (`crc_src`). `crc_ok` compares the raw register with `crc_res`. `mov src crc`
returns the register XORed with all-ones if `crc_xor_ones`. Covers parity (`x+1`), CRC-5/16
(USB), CRC-15 (CAN), CRC-8, CRC-16-CCITT and CRC-32.

### Trained decoder

With `nn_en` set, received bits come from three small neurons and a table instead of one sample. The weights and
the table are trained on a PC with `python -m tle.train`, which also proves how much noise they withstand.

- **Neuron:** a signed 10-bit sum, kept within ±511. Once in each 1/64 of a bit, or on every clock if a bit has fewer than
  64, it adds a signed 4-bit weight if the sync tap is high and subtracts it if the tap is low. There are 16 weights, one
  for each 1/16 of the bit (`phase[23:20]`). The first clock of a bit starts a new sum.
- **Decision:** at each `@b` tick the signs of the three sums (1 if the sum is 0 or more) become `h`, and the signs of the
  bit before become `hp`. One clock later the bit is `table[{hp, h}]`. It then goes through the destuffer and the CRC
  like any received bit and is taken with `in dec, 1`. So a bit arrives just after its end, not at `@s`.
- **Certainty:** `|sum 0| >> 3` of the bit (0 to 63), called its `doubt`, is used by the frame repair. Small means uncertain.
- A hard sync drops the bit in progress. `rx_nrzi` and `invert` have no effect on these bits, because the table has learned
  the line code. The readback comparator still uses `@s`.

### Frame repair (lane 0 only)

From `crc init` to `crc fix`, the repair unit counts the received bits that enter the CRC (the first is number 0) and remembers
the four with the smallest `doubt`, if it is below `fix_thr`. For each one it also tracks what the CRC would differ by if that bit were wrong.

`crc fix` compares the CRC with `crc_res`. If they agree, `fixed` becomes true at once. If not, the unit tries all 15
combinations of the four bits, one per clock, and stops at the first one that makes the CRC right. That takes at most 16
clocks, so write `crc fix [16]`. Then `jmp fixed` tests the result, and `mov dst, fix` reads the repair word:

| Byte `i` of the repair word | Meaning |
|---|---|
| `0xFF` | candidate `i` needs no change |
| [6:0] | number of the wrong bit |
| [7] | the next data bit is wrong too (only with `fix_pair`) |

The host flips those bits ([`hostlib.repair`](../model/tle/hostlib.py)). `fix_pair` is for NRZI, where one wrong level
spoils two bits. Limits: CRCs up to 16 bits, and bits after number 126 are never repaired. A repair makes the CRC right, so it is very
likely, but not certainly, what was sent. Programs must not acknowledge a repaired frame.

## 6. NCO, DPLL, taps and edges

- **Qualifying edge:** a transition of the sync tap (`sync_tap`) in the direction(s) selected
  by `sync_edge` (rise, fall, both). It sets the sticky `edge` flag and captures the timebase.
- **Hard sync:** `sync hard`, or an armed qualifying edge, sets the phase to
  `hs_preset << 16` and suppresses ticks for that cycle.
- **Soft sync (DPLL):** on a qualifying edge with soft sync on, the phase error `e` (top 8 bits
  of the phase, signed: negative means the edge came early) is corrected by
  `clamp(e, -sjw, +sjw)` if `|e| <= window`. `sjw` and `window` are in 1/256 of a bit. This is
  CAN's resynchronisation jump width; `usb_ls_rx.tla` uses it to follow NRZI data.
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
| `0x180 + 0x20*L + i` | lane `L` trained decoder word `i`, 0-7 (write only). Words `2n` and `2n+1`: weights of neuron `n`, 4 bits each, slot 0 in the lowest bits. Words 6 and 7: the table, entry 0 in bit 0 of word 6 |

IMEM and the decoder words are latch arrays and are not cleared by reset: load them before enabling the lane.
While a lane runs, never overwrite the IMEM word it is executing at that moment or the decoder words it is using: what
the lane does in that clock is then undefined, and timing analysis does not check it. Other IMEM words may be rewritten.

### Lane registers

Offsets from `0x40 + 0x20*L`. Configuration registers read back what was written; unlisted bits read 0.

| Register | Bits | Field | Meaning |
|---|---|---|---|
| `0x00` SHIFTCTL | [4:0] | `pull_thresh` | autopull and `ifempty` threshold; 0 = 32 |
|  | [9:5] | `push_thresh` | autopush and `iffull` threshold; 0 = 32 |
|  | [10] | `out_right` | `out` direction: 0 left (MSB first), 1 right |
|  | [11] | `in_right` | `in` direction: 0 left, 1 right |
|  | [12] | `autopull` | refill OSR from the TX FIFO |
|  | [13] | `autopush` | push ISR to the RX FIFO |
|  | [16:14] | `side_count` | bits of the side/delay field used by side-set, 0-5, including the enable bit |
|  | [17] | `side_opt` | 1: the top side-set bit is a per-instruction enable |
|  | [22:18] | `wrap_top` | last instruction of the loop |
|  | [27:23] | `wrap_bottom` | first instruction of the loop |
| `0x01` PINCTL | [2:0] | `out_base` | first lane pin of `out`/`mov` pins |
|  | [6:3] | `out_count` | number of pins, 0-8 |
|  | [9:7] | `set_base` | first lane pin of `set` pins |
|  | [13:10] | `set_count` | number of pins, 0-8 |
|  | [16:14] | `side_base` | first side-set pin |
|  | [19:17] | `jmp_tap` | tap tested by `jmp pin` |
|  | [22:20] | `sync_tap` | tap used for edges and by the RX chain |
|  | [24:23] | `sync_edge` | qualifying edge: 0 none, 1 rise, 2 fall, 3 both |
| `0x02` TAPS0 | [4:0], [12:8], [20:16], [28:24] | `tap0`-`tap3` | source number of each tap (section 6) |
| `0x03` TAPS1 | [4:0], [12:8], [20:16], [28:24] | `tap4`-`tap7` | source number of each tap (section 6) |
| `0x04` NCO0 | [23:0] | `inc0` | bank 0 rate, `round(f_tick / f_clk * 2^24)` |
| `0x05` NCO1 | [23:0] | `inc1` | bank 1 rate |
| `0x06` NCOSP | [7:0] | `sp0` | bank 0 sample point, 1/256 bit |
|  | [15:8] | `sp1` | bank 1 sample point |
|  | [23:16] | `hs_preset` | phase after a hard sync, 1/256 bit |
| `0x07` DPLL | [7:0] | `sjw` | largest soft correction, 1/256 bit |
|  | [15:8] | `window` | largest phase error that is corrected, 1/256 bit |
|  | [21:16] | `fix_thr` | frame repair: only bits with a smaller `doubt` are candidates; 0 = none |
|  | [22] | `fix_pair` | frame repair: a wrong decision also spoils the next bit (NRZI) |
| `0x08` CHAIN | [0] | `nn_en` | received bits come from the trained decoder |
|  | [1] | `rx_en` | turn on the RX chain |
|  | [3:2] | `tx_code` | 0 NRZ, 1 NRZI, 2 Manchester |
|  | [4] | `rx_nrzi` | 0 NRZ, 1 NRZI |
|  | [5] | `invert` | invert the line level, TX and RX |
|  | [6] | `nrzi_one_toggles` | NRZI: 0 toggle on 0 (USB), 1 toggle on 1 |
|  | [7] | `diff` | drive the complement on `enc_pin + 1` |
|  | [10:8] | `enc_pin` | lane pin of the TX chain |
|  | [13:11] | `stuff_n` | stuff after this many bits; 0 = off |
|  | [14] | `stuff_identical` | 0 count ones (USB), 1 count identical bits (CAN) |
|  | [15] | `rbk_en` | compare samples with the driven level |
|  | [16] | `crc_src_rx` | CRC input: 0 TX bits, 1 RX bits |
|  | [17] | `man_pol` | 1: a 1 is low then high (IEEE 802.3) |
|  | [18] | `crc_init_ones` | `crc init` loads all ones |
|  | [19] | `crc_xor_ones` | `mov` reads the CRC inverted |
|  | [24:20] | `crc_width` | CRC width; 0 = 32 |
| `0x09` CRCPOLY | [31:0] | `crc_poly` | polynomial without the top bit |
| `0x0a` CRCRES | [31:0] | `crc_res` | expected register value for `crc_ok` |
| `0x0b` MATCH0 | [15:0] | `match0` | value for `cmp 0` |
|  | [31:16] | `mask0` | 1 = compare this bit |
| `0x0c` MATCH1 | [15:0] | `match1` | value for `cmp 1` |
|  | [31:16] | `mask1` | 1 = compare this bit |

| Register | Access | Contents |
|---|---|---|
| `0x10` TXF | write | push one word to the TX FIFO; dropped if it is full |
| `0x11` RXF | read | head of the RX FIFO, removed when its last bit has been read; 0 when empty |
| `0x12` FSTAT | read | [2:0] words in the TX FIFO, [6:4] words in the RX FIFO, 0-4 each |
| `0x13` PCFLAGS | read | [4:0] `PC`, [8] `mismatch`, [9] `stuff_err`, [10] `edge`, [11] `match`, [12] `crc_ok`, [13] armed, [14] NCO bank, [15] CRC running, [16] soft sync on, [17] hard sync armed, [18] `fixed` |
| `0x14` XY | read | [15:0] X, [31:16] Y |
| `0x15` ISR, `0x16` OSR, `0x17` CRC | read | the raw registers |
| `0x18` TSTAMP | read | [23:0] timebase at the last qualifying edge |

To debug a program, stop the lane, then alternate a write to STEP with reads of PCFLAGS and XY.

### Starting a program

1. Disable the lane in CTRL (it is disabled after reset). CTRL holds the enable bits of all lanes, so keep the
   others as they are.
2. Write its configuration registers and its IMEM words.
3. Write the PADCFG routes.
4. Write CTRL with the lane's enable bit and its restart bit set together, for example `0x11` for lane 0.

A restart clears everything dynamic in the lane: `PC`, X, Y, both shift registers, FIFOs, flags, NCO phase, pins and
directions (all 0). OSR starts empty, stuffing starts enabled, and the program starts at address 0, not at the wrap target.

## 9. Assembler

Programs are written in assembly and turned into a list of register writes by `model/tle/asm.py`. The
language, all directives and worked examples are in the [assembler guide](assembler.md).

## 10. Changes from the first draft

- Opcode map kept; JMP target is 5 bits (32-entry IMEM), condition 4 bits.
- `out enc` and `set sym` complete at the bit boundary instead of loading a one-bit buffer
  (a buffer let stuff bits collide with end-of-frame symbols).
- Lane inputs are 8 configurable taps rather than a contiguous `IN_BASE` window.
- `WAIT` on a global-time compare and the per-pad 0-3 cycle input delay were left out of v1.
- `sync` gained `clrf`, `chain`, `nostuff` and `stuff`; CRC init and final XOR are all-zeros or
  all-ones (other init values via `mov crc, x`).
- January 2027: the trained decoder and frame repair were added in encodings that were unused. Programs
  assembled before that behave exactly as they did.
