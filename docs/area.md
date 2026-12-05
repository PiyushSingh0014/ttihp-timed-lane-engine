# Area report: week 1 gate

**Verdict: the four-lane engine passes the 65% gate (58.8% of core with flip-flop instruction
memory, 50.6% with latch instruction memory). Adding the RV32E core with 2 KB of SRAM does
not fit with four lanes (about 67%).** A choice is needed between dropping the core, dropping
a lane, or shrinking the core's memory (section 4).

Reproduce with `python3 synth/area.py` (and `--experiments`). Raw numbers are in
`synth/area.json` and `synth/area_experiments.json`.

## 1. Method

- Yosys `synth` + ABC mapped to the IHP `sg13cmos5l` typical library (1.2 V, 25 C); area is
  the sum of standard cell areas from `stat -liberty`. SRAM macros use their LEF sizes.
- Core area of the Tiny Tapeout IHP 8x4 slot with the template margins:
  1718.40 x 703.08 um = **1,208,173 um2**. The 65% budget is 785,312 um2.
- These are **pre-place-and-route** numbers. Placement, clock tree, hold fixing and buffering
  usually add 10-20%, and the template places at 60% target density. That is why the gate is
  65% and not 100%.
- Every flip-flop has a reset (`dfrbpq_1`, 49 um2), so storage dominates: a flip-flop costs
  about 49 um2 per bit, a latch about 31 um2.

## 2. Per block

| Block | Area (um2) | % of core | Cells | Flops | Latches |
|---|---:|---:|---:|---:|---:|
| Lane, flip-flop IMEM | 166,680 | 13.8 | 9,238 | 1,560 | 0 |
| Lane, latch IMEM | 142,529 | 11.8 | 8,283 | 905 | 704 |
| - IMEM 32 x 24, flip-flops | 63,807 | 5.3 | 3,192 | 768 | 0 |
| - IMEM 32 x 24, latches | 33,126 | 2.7 | 1,455 | 56 | 768 |
| - FIFO 4 x 32 (each lane has two) | 10,527 | 0.9 | 329 | 135 | 0 |
| Glue: host port, global registers, input sync and filters, pin fabric | 47,878 | 4.0 | 3,178 | 425 | 0 |
| **Chip, 4 lanes, flip-flop IMEM** | **710,739** | **58.8** | 40,131 | 6,665 | 0 |
| **Chip, 4 lanes, latch IMEM** | **611,735** | **50.6** | 37,323 | 3,979 | 2,816 |
| PicoRV32, minimal RV32E-style configuration | 88,585 | 7.3 | 4,682 | 938 | 0 |
| SRAM macro 256 x 32 (1 KB) | 49,488 | 4.1 | macro | | |
| SRAM macro 512 x 32 (2 KB) | 79,720 | 6.6 | macro | | |

Inside a lane (latch IMEM), the instruction memory is about 23%, the two FIFOs 15%, and the
rest is the NCO and DPLL, coding chain, shifters, taps and configuration registers.

## 3. Area-saving experiments (one lane, latch IMEM)

| Change | Lane area | Saving | Cost to the ISA |
|---|---:|---:|---|
| Baseline | 142,527 | | |
| Configuration registers write-only | 140,258 | 1.6% | host can't read back configuration |
| No second NCO bank | 140,065 | 1.7% | loses `cfg` bank switching (CAN FD data phase) |
| One match register instead of two | 139,810 | 1.9% | `cmp 1` goes away |
| All three together | 134,431 | 5.7% | all of the above |
| IN/OUT shift 1 bit per instruction | 130,941 | 8.1% | multi-bit `in`/`out` take n instructions; breaks SPI and WS2812 timing |

None of these trims is large. Four lanes with all three trims save about 32,000 um2 (2.7% of
core). The single big lever is latch versus flip-flop instruction memory (about 25,000 um2 per
lane, 8% of core for the chip).

## 4. Configurations against the gate

The RV32E option is PicoRV32 + an SRAM macro + about 25,000 um2 (estimate, not yet
synthesised) for the bus bridge between the core, the host port and the lane registers.

| Configuration | Area (um2) | % of core | Gate (65%) |
|---|---:|---:|---|
| 4 lanes, flip-flop IMEM, no core | 710,739 | 58.8 | pass |
| 4 lanes, latch IMEM, no core | 611,735 | 50.6 | pass |
| 4 lanes, latch IMEM, all trims, no core | 579,351 | 48.0 | pass |
| 4 lanes, latch IMEM + core with 2 KB SRAM | ~805,000 | ~66.6 | **fail** |
| 4 lanes, latch IMEM + core with 1 KB SRAM | ~775,000 | ~64.1 | marginal |
| 4 lanes, latch IMEM, all trims + core with 1 KB SRAM | ~742,000 | ~61.5 | pass, little margin |
| 3 lanes, latch IMEM + core with 2 KB SRAM | ~663,000 | ~54.8 | pass |

SRAM macros also constrain placement: the 512 x 32 macro is 417 um wide in a 703 um tall core
and needs a keep-out halo and power-strap connections, so real usage is worse than the table.

## 5. Timing

Logic-only critical path estimate for a lane (no wire load): 6.05 ns typical, 9.52 ns at the
slow corner, against 16.67 ns at 60 MHz. Routing will add to this, but there is room.
`src/config.json` still has the template's 20 ns `CLOCK_PERIOD`; it should be set to 16.6 ns
for the first hardening run in week 2.

## 6. Recommendation

1. **Drop the on-chip core and keep four lanes.** It is the only option with real margin,
   and the RP2350 on the demo board can run protocol logic over the host port. Spare area can
   go into deeper lane instruction memory: CAN TX already uses 31 of 32 slots.
2. **Start hardening with flip-flop IMEM** (58.8%). Switch to latches only if place and route
   is too full: LibreLane's linter rejects inferred latches by default
   (`LINTER_ERROR_ON_LATCH`), and latch timing needs extra STA care.
3. Keep the three trims in reserve. They save little and each removes a feature.
