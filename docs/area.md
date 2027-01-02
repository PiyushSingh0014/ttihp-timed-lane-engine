# Area and timing report

**Verdict: the three-lane engine with a trained decoder in every lane and frame repair in lane 0 places, routes and
meets timing at 60 MHz in all three corners on the Tiny Tapeout IHP 8x4 slot, and passes the Tiny Tapeout precheck and
the gate-level test. In the worst case, hot and at low voltage, it is good to about 65 MHz.** The LibreLane flow
completes with zero routing, LVS and antenna errors and no setup, hold, slew or load violations in any corner. Cells cover 56% of the core
(43% after synthesis). Four lanes did not route (section 4).

The numbers in sections 1 and 2 are from the build of commit `287ae55`, GitHub Actions
[run 53236788268](https://github.com/PiyushSingh0014/ttihp-timed-lane-engine/actions/runs/53236788268)
(2 January 2027, LibreLane 3.1.0, `ttihp27a` action). Its gds, precheck, gl_test and viewer jobs all passed. The
column "before" is the same logic with the old wire load (section 2), commit `08e6654`,
[run 53164595396](https://github.com/PiyushSingh0014/ttihp-timed-lane-engine/actions/runs/53164595396)
(1 January 2027). Synthesis estimates from before place and route are in section 5 and come from
`python3 synth/area.py`.

## 1. Final design

| Item | Value | Before |
|---|---|---|
| Core area (8x4 tiles, template margins) | 1718.40 x 703.08 um = 1,208,173 um2 | the same |
| Synthesised cells (Yosys, `AREA 0`) | 517,109 um2 (42.8% of core) | the same |
| Utilisation at global placement | 46.9% (target density 55%) | the same |
| Standard cells after place and route | 41,288 cells, 679,582 um2 (56.2% of core) | 40,318 cells, 659,607 um2 (54.6%) |
| - sequential (6,363: flip-flops and 2,880 latches) | 259,470 um2 | 259,468 um2 |
| - logic, inverters and antenna cells | 256,626 um2 | 256,701 um2 |
| - timing repair buffers | 9,432 cells, 111,535 um2 | 8,445 cells, 91,633 um2 |
| - of these, delay cells against hold violations | 2,338 cells | 2,736 cells |
| - clock tree buffers and inverters, and 120 clock gates of the latch rows | 51,950 um2 | 51,805 um2 |
| Routed wire length | 3.48 m | 3.46 m |
| Global routing usage, Metal2 / Metal3 / Metal4 | 85% / 92% / 41% | 85% / 92% / 40% |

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
| Typical, 1.20 V, 25 C | +6.92 ns | 0 | 103 MHz | +0.30 ns |
| Slow, 1.08 V, 125 C | +1.35 ns | 0 | 65 MHz | +0.52 ns |
| Fast, 1.32 V, -40 C | +10.17 ns | 0 | 154 MHz | +0.04 ns |

60 MHz, the demo board's clock, is met in every corner, without timing exceptions for the logic. The only false paths are those of the
program and decoder latches (section 3).

The smallest hold slack, +0.04 ns, is at a clock gate of a latch row. It remains after 0.25 ns of uncertainty and the 5% derate, so that
path has 0.29 ns in hand before the uncertainty. Register-to-register paths are checked with 0.05 ns of uncertainty.
Timed again outside the flow with OpenSTA, which gives the same numbers, the smallest hold slack of all paths without uncertainty is +0.22 ns.
With twice the derate (10%) it is still +0.13 ns, and setup in the slow corner is still met (+0.55 ns).

No pin is over the cell library's limits for edge time or load in any corner. Two nets are over its fanout guideline.

### How the slow corner got there

| Build | Change | Slow setup | Clock limit (about) |
|---|---|---:|---:|
| `4c06112` | Chip without the decoder and frame repair | -1.66 ns | 55 MHz |
| `baa7a44` | With them | -3.45 ns | 50 MHz |
| `08e6654` | Speed rewrite: fewer hold delay cells, one rotator | -1.92 ns | 54 MHz |
| `287ae55` | Real wire load for the layout tool | +1.35 ns | 65 MHz |

### The speed rewrite (build `08e6654`)

Two changes took the slow corner from -3.45 to -1.92 ns:

- **Hold settings** ([`src/tle.sdc`](../src/tle.sdc)). All paths from a program counter carried 5 to 7 delay cells, 3 to 5 ns in the slow corner.
  About 90% of the delay cells protected registers that only hold their own value, where the two ends share one clock pin. They were asked for
  by the generic 0.25 ns of hold uncertainty, now 0.05 ns for registers and still 0.25 ns for clock gates. The layout has 2,736 delay cells
  instead of 6,105, and the smallest hold slack is +0.17 ns instead of +0.10 ns.
- **Shifters and enables** (`src/tle_lane.v`). One rotator written as five rows of multiplexers does all `in` and `out` shifts, and
  instructions that never wait no longer use the stall signal. In Yosys and ABC the lane is 26% faster and 2.5% smaller.
  `formal/same_lane.sh` proves that it behaves exactly as before.

### The wire load (build `287ae55`)

The layout tool repairs slow paths on estimated wires, and its estimate was too low. The process files for this slot give LibreLane no wire
values, so it falls back to the technology LEF: about 0.092 fF per um of wire. That leaves out most of the coupling to neighbouring wires,
which is about half of the load here. In the finished layout of run 53133799682 the extracted load is 632 pF on 3.34 m of wire, or 0.19 fF per um. OpenROAD's own settings for the sister process
SG13G2 use 0.17 to 0.18 fF per um. Net by net on the slowest paths, the wire load after routing was about 1.7 times the value the last repair step worked with.

So in build `08e6654` the tool ended its repair with +4.4 ns in the slow corner and sign-off found -1.92 ns. On the worst path every logic gate had the
smallest drive strength, and some of them drove 0.2 to 0.34 pF.

`LAYERS_RC` in `src/config.json` now gives the tool 0.17 fF per um. The repair ends at +2.0 ns and sign-off finds +1.35 ns. Pins over the edge-time
limit went from 64 to 0, and outputs over the load limit from 29 to 0. Sign-off itself never used these values. It works on wires extracted from the finished layout.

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
| 17 | Real wire load for the layout tool, setup margin 4.5 -> 2 ns (`287ae55`) | **All jobs pass, 60 MHz met in every corner.** Typical +6.92 ns, slow +1.35 ns, hold +0.04 ns, Metal3 92%. gds 2 h 34 min, precheck 1 h 5 min, gl_test 4 min |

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
