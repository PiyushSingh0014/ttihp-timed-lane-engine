# Area and timing report

**Verdict: the three-lane engine with a trained decoder in every lane and frame repair in lane 0 places, routes and
meets timing at 60 MHz in the typical corner on the Tiny Tapeout IHP 8x4 slot, and passes the Tiny Tapeout precheck and
the gate-level test. In the worst case, hot and at low voltage, it is good to about 54 MHz.** The LibreLane flow
completes with zero routing, LVS and antenna errors and no hold violations in any corner. Cells cover 55% of the core
(43% after synthesis). Four lanes did not route (section 4).

The numbers in sections 1 and 2 are from the build of commit `08e6654`, GitHub Actions
[run 53164595396](https://github.com/PiyushSingh0014/ttihp-timed-lane-engine/actions/runs/53164595396)
(1 January 2027, LibreLane 3.1.0, `ttihp27a` action). Its gds, precheck, gl_test and viewer jobs all passed. The
column "before" is the same chip before the speed rewrite, `main` at `a1ac385`,
[run 53161725864](https://github.com/PiyushSingh0014/ttihp-timed-lane-engine/actions/runs/53161725864)
(1 January 2027). Synthesis estimates from before place and route are in section 5 and come from
`python3 synth/area.py`.

## 1. Final design

| Item | Value | Before |
|---|---|---|
| Core area (8x4 tiles, template margins) | 1718.40 x 703.08 um = 1,208,173 um2 | the same |
| Synthesised cells (Yosys, `AREA 0`) | 517,109 um2 (42.8% of core) | 522,844 um2 (43.3%) |
| Utilisation at global placement | 46.9% (target density 55%) | 47.3% |
| Standard cells after place and route | 40,318 cells, 659,607 um2 (54.6% of core) | 44,525 cells, 728,743 um2 (60.3%) |
| - sequential (6,363: flip-flops and 2,880 latches) | 259,468 um2 | the same |
| - logic, inverters and antenna cells | 256,701 um2 | 264,879 um2 |
| - timing repair buffers | 8,445 cells, 91,633 um2 | 12,172 cells, 152,762 um2 |
| - of these, delay cells against hold violations | 2,736 cells | 6,105 cells |
| - clock tree buffers and inverters, and 120 clock gates of the latch rows | 51,805 um2 | 51,634 um2 |
| Routed wire length | 3.46 m | 3.34 m |
| Global routing usage, Metal2 / Metal3 / Metal4 | 85% / 92% / 40% | 79% / 86% / 38% |

Signal routing on this slot uses only Metal2 (vertical), Metal3 (horizontal) and Metal4
(vertical), so Metal3 is the only horizontal layer and it is the one that fills up. Four lanes failed to route with it at
97%, so at 92% there is no room for more blocks.

## 2. Timing

Constraints: the generic Tiny Tapeout SDC (16.667 ns clock, 0.25 ns setup uncertainty, 5% derate,
input and output delay 20% of the period) plus the rules for the IMEM latches, hold and edge times in
[`src/tle.sdc`](../src/tle.sdc). The resizer repairs all three corners on estimated wires. A build fails on
a setup violation in the typical corner or a hold violation in any corner. Setup in the other corners,
slew and capacitance are reported as warnings.

| Corner | Setup worst slack | Setup failing endpoints | Clock limit (about) | Hold worst slack |
|---|---:|---:|---:|---:|
| Typical, 1.20 V, 25 C | +5.03 ns | 0 | 86 MHz | +0.34 ns |
| Slow, 1.08 V, 125 C | -1.92 ns | 102 | 54 MHz | +0.57 ns |
| Fast, 1.32 V, -40 C | +8.99 ns | 0 | 130 MHz | +0.17 ns |

At room temperature and nominal supply the chip should run at the demo board's 60 MHz with
about 40% margin. A hot, low-voltage worst case is good to about 54 MHz, so 60 MHz is **not guaranteed**
there. Before the speed rewrite the two limits were 79 and 50 MHz, and before the decoder and frame repair they were 86 and
55 MHz. The demo board runs near room temperature. A host that needs the full range can run the chip at 48 MHz and assemble its
programs with `--clock 48000000`.

### Slew and capacitance warnings

The build has pins outside the cell library's limits for slew (how fast a signal changes) and load:

| Check | Limit | Typical | Slow | Fast |
|---|---:|---:|---:|---:|
| Pins over the slew limit | 2.51 ns | 4, worst 2.54 ns | 64, worst 3.84 ns | 0 |
| Outputs over the load limit | 0.30 pF | 26 | 24 | 29, worst 0.48 pF |
| Nets over the fanout limit | | 14 | 14 | 14 |

The delays of these nets are part of the timing numbers above, but
outside its limits the library is less accurate, so treat the slow-corner figure as an estimate. The flow and the
Tiny Tapeout precheck accept these warnings. They do not break the logic: they mean slow edges on some nets.

### What limits the slow corner

The 102 failing endpoints, grouped by the registers at both ends
([`scripts/timing_groups.py`](../scripts/timing_groups.py) prints this in every build). Each endpoint counts once, by its worst path:

| Path | Failing endpoints | Worst slack |
|---|---:|---:|
| Host address register into the host read register | 22 | -1.92 ns |
| Host address register into lane registers (host writes) | 48 | -1.42 ns |
| Lane 1 program counter into the lane's registers and a tap of lane 0 | 16 | -0.99 ns |
| Lane 0 program counter into the lane's registers and its receive FIFO | 15 | -0.89 ns |
| Lane 0 tap into lane 2's output enable | 1 | -0.10 ns |

The CRC, the decoders and frame repair, which failed before, now meet 60 MHz except for two CRC endpoints on host writes.

The 70 endpoints behind the host address register have more time in reality than the tool gives them. That register changes on a rising SCK
edge, and its value is used at the next falling edge at the earliest. With the documented SCK limit of clk/14 for reads that is several
clocks later. The report still counts these paths as one clock, and so does the 54 MHz above.

### The speed rewrite (build `08e6654`)

Two changes took the slow corner from -3.45 to -1.92 ns:

- **Hold settings** ([`src/tle.sdc`](../src/tle.sdc)). All paths from a program counter carried 5 to 7 delay cells, 3 to 5 ns in the slow corner.
  About 90% of the delay cells protected registers that only hold their own value, where the two ends share one clock pin. They were asked for
  by the generic 0.25 ns of hold uncertainty, now 0.05 ns for registers and still 0.25 ns for clock gates. The layout has 2,736 delay cells
  instead of 6,105, and the smallest hold slack is +0.17 ns instead of +0.10 ns.
- **Shifters and enables** (`src/tle_lane.v`). One rotator written as five rows of multiplexers does all `in` and `out` shifts, and
  instructions that never wait no longer use the stall signal. In Yosys and ABC the lane is 26% faster and 2.5% smaller.
  `formal/same_lane.sh` proves that it behaves exactly as before.

### Why it still misses 60 MHz

The layout tool repairs slow paths on estimated wires, and its estimate is too low. The process files for this slot give LibreLane no wire
values, so it falls back to the technology LEF: about 0.092 fF per um of wire. That leaves out most of the coupling to neighbouring wires,
which is about half of the load here. In the finished layout of run 53133799682 the extracted load is 632 pF on 3.34 m of wire, or 0.19 fF per um. OpenROAD's own settings for the sister process
SG13G2 use 0.17 to 0.18 fF per um. Net by net on the slowest paths, the wire load after routing is about 1.7 times the value the last repair step worked with.

So the tool ends its repair with +4.4 ns in the slow corner and sign-off finds -1.92 ns. On the worst path of build `08e6654` every logic gate has the
smallest drive strength, and some of them drive 0.2 to 0.34 pF. The setting `LAYERS_RC` in
`src/config.json` now gives the tool 0.17 fF per um. The numbers above are from before that change.

### Older study: why it was slow

This part is about the design before the rewrite. The cause was studied on the full path reports of an earlier build, run 49980222479 (`01cad75`, LibreLane 3.1.0rc1), with the same RTL and less timing repair:
typical +2.98 ns, slow -5.23 ns. Each of its 972 failing endpoints is counted once, by its worst path.

| Path starts at | Failing endpoints | Worst slack |
|---|---:|---:|
| Program counters, lanes 0 and 2 (instruction fetch) | 578 | -4.23 ns |
| Host address register (`hp_addr`) | 231 | -5.23 ns |
| Lane 1 output seen as a tap by another lane | 163 | -4.17 ns |

No worst path starts at the input pads or their filters, so registering the filtered pads would
not fix this corner. Two things limit it:

- **Shared shifters.** Yosys' SHARE pass merged the lanes' barrel shifters (15 merges). A merged
  shifter must first know which instruction owns it, so its operand and shift-amount selects
  wait for the stall logic and even for the host's restart write. In the RTL those run in
  parallel with the shifter. The path from `hp_addr` through some 40 cells into a lane's CRC exists
  only because of this.
- **Margin lost in detailed routing.** The resizer stopped at +0.3 ns in its worst corner on
  estimated wires. After routing, nets on critical paths carried about 12% more capacitance at
  the median and 50% more at the 90th percentile, and the slow corner ended at -5.23 ns
  (typical: +6.03 ns before routing, +2.98 ns after).

Raising the resizer's margins recovers most of the second loss. All three builds have the same
RTL and synthesised area:

| Run | Setup / hold margin asked for | Typical setup | Slow setup (failing endpoints) | Fast hold |
|---|---|---:|---:|---:|
| 49980222479 | 0.5 and 0.3 / 0.1 and 0.05 ns | +2.98 ns | -5.23 ns (972) | +0.08 ns |
| 51975822959 | 3.0 / 0.1 and 0.05 ns | +5.23 ns | -1.53 ns (588) | -0.09 ns (build failed) |
| 51996322806, and 52264480622 on `main` | 4.5 / 0.2 ns | +5.07 ns | -1.66 ns (377) | +0.03 ns |

(Two values are after clock tree synthesis and after global routing.) Going from 3 to 4.5 ns cut
the failing endpoints but not the worst slack, so more margin alone will not close the corner.

The shared shifters were still in that build. LibreLane 3.1.0 declares `SYNTH_SHARE_RESOURCES` but its
synthesis script never reads it and always runs SHARE. The speed rewrite above removed them in the RTL.

## 3. What it took to get here

| Build | Change | Result |
|---|---|---|
| 1 | 4 lanes, template defaults | Global placement failed: 102% density. Timing-driven synthesis added ~360,000 um2 of buffers, and synchronous reset added a tie cell per flop |
| 2 | `AREA 0` synthesis, asynchronous reset behind a 2-flop synchroniser | 61% placed; detailed routing failed (congestion) |
| 3 | Latch IMEM, target density 65 | 53% placed; Metal3 97%, detailed routing failed |
| 4 | 3 lanes (experiment) | Routed (Metal3 68%); hit the 6 h job limit: resizer 2 h 10 min on half-cycle latch paths |
| 5 | Each IMEM row behind a clock gate (`sg13cmos5l_lgcp_1`) | 6 h limit: resizer looped 5 h on 2,112 latch D pins at zero borrowed slack |
| 6 | `src/tle.sdc`: latch D inputs are false paths (section 2) | Resizer 1 min; whole flow 5 h 36 min, DRC/LVS clean; setup failed at typical (12 endpoints) |
| 7 | Target density 65 -> 50, resizer setup margin 0.5 ns | 4 h 34 min; typical setup -1.47 ns: weak gates on nets routed twice as long as estimated |
| 8 | Slew, capacitance and timing repair after global routing | Flow complete, typical setup +1.71 ns. GitHub stopped the job at 6 h while it rendered the preview image |
| 9 | Magic DRC step off (the precheck job runs IHP's KLayout DRC deck on the GDS) | Flow passed in 2 h 24 min on the public-repo runner; a CI summary step then failed the job (SIGPIPE) |
| 10 | Summary step made report-only (`1afa74f`) | **gds, precheck and gl_test pass.** gds 2 h 21 min, precheck 1 h 3 min, gl_test 3 min |
| 11 | Resizer setup margin 3 ns, hold repair always allowed (`a4cce71`) | Slow corner -5.23 -> -1.53 ns; failed on one hold endpoint (-0.09 ns) |
| 12 | Setup margin 4.5 ns, hold margin 0.2 ns (`86c782e`) | **gds, precheck and gl_test pass** with no hold violations. gds 1 h 42 min, precheck 50 min, gl_test 3 min |
| 13 | The same, on `main` (`4c06112`) | **All jobs pass**, same numbers. gds 2 h 52 min, precheck 58 min, gl_test 2 min |
| 14 | Trained decoder in every lane, frame repair in lane 0, target density 50 -> 55 (`baa7a44`) | **All jobs pass.** Typical +4.01 ns, slow -3.45 ns, Metal3 86%. gds 3 h 5 min, precheck 52 min, gl_test 5 min |
| 15 | The same, on `main` (`a1ac385`) | **All jobs pass**, same numbers. precheck 1 h 2 min, gl_test 6 min |
| 16 | Speed rewrite: one rotator, fewer hold delay cells, 1 ns edge limit during layout (`08e6654`) | **All jobs pass.** Typical +5.03 ns, slow -1.92 ns, hold +0.17 ns, Metal3 92%. gds 2 h 56 min, precheck 59 min, gl_test 6 min |

Run 8 step times on GitHub's 2-core runner: synthesis and placement 13 min, clock tree and
post-CTS resizer 5 min, global routing with the two post-routing repairs 53 min, detailed
routing 3 h 22 min, Magic DRC 1 h 19 min.

### Why the IMEM constraint is safe

A host write loads the word into `imem_wd_q` at edge k and
pulses the row's clock-gate enable for cycle k, so the row's latches are open only in the high
phase of cycle k+1. `imem_wd_q` is stable from edge k until the next write, at least one
32-bit SPI word (more than 190 cycles) later. A latch input therefore never changes while the
latch is open. The instruction leaves through the latch's GATE-to-Q arc, which stays fully
timed into the lane.

## 4. Four lanes

Four lanes synthesise to 50.6% of the core with latch IMEM, but they do not route on three
signal layers: Metal3 reached 97% in global routing and detailed routing failed. Three lanes
cut wiring by about a quarter and route with Metal3 at 68-92%. The register map and the
encodings keep a fourth lane slot, so a later chip with more routing could add it back without
changing programs or host code.

## 5. Pre-place-and-route synthesis (week 1)

Yosys `synth` and ABC mapped to the `sg13cmos5l` typical library; area is the sum of cell
areas. Reproduce with `python3 synth/area.py` (`--experiments` for the trims). Raw numbers are
in `synth/area.json` and `synth/area_experiments.json`.

| Block | Area (um2) | % of core | Cells | Flops | Latches |
|---|---:|---:|---:|---:|---:|
| Lane, latch IMEM | 142,529 | 11.8 | 8,283 | 905 | 704 |
| Lane, flip-flop IMEM | 166,680 | 13.8 | 9,238 | 1,560 | 0 |
| - IMEM 32 x 24, latches | 33,126 | 2.7 | 1,455 | 56 | 768 |
| - IMEM 32 x 24, flip-flops | 63,807 | 5.3 | 3,192 | 768 | 0 |
| - FIFO 4 x 32 (each lane has two) | 10,527 | 0.9 | 329 | 135 | 0 |
| Glue: host port, global registers, input sync and filters, pin fabric | 47,878 | 4.0 | 3,178 | 425 | 0 |
| PicoRV32, minimal RV32E-style configuration (not built) | 88,585 | 7.3 | 4,682 | 938 | 0 |

With the trained decoder and frame repair (1 January 2027, Yosys 0.33 on a development machine, clock gates included):

| Block | Area (um2) | % of core | Cells | Flops | Latches |
|---|---:|---:|---:|---:|---:|
| Trained decoder, one per lane | 17,257 | 1.4 | 768 | 51 | 256 |
| Frame repair, lane 0 only | 16,488 | 1.4 | 1,008 | 158 | 0 |
| Chip before (`621c20a`) | 460,815 | 38.1 | 27,381 | 3,127 | 2,112 |
| **Chip with both** | **532,066** | **44.0** | 30,458 | 3,483 | 2,880 |

The flow's synthesis of the earlier three-lane chip, with the clock gates, is 451,475 um2. Only
704 of each lane's 768 IMEM latch bits survive synthesis: two of the 24 bits in each word are
never read, so synthesis removes them.

Area trims that were measured and kept in reserve (each saves under 2% of a lane): read-only
configuration registers, dropping the second NCO bank, and one match register instead of two.
