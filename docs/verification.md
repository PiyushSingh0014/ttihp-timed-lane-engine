# Verification

This page describes how the Timed-Lane Engine was checked, what each check proves, which bugs were
found and what has not been checked. Everything runs from the repository with free tools.

## 1. Strategy and results

The specification is a program: a cycle-accurate model in Python
([`model/tle/model.py`](../model/tle/model.py)). That turns verification into two separate questions.

- **Does the design do the right thing?** The protocol programs run on the model against device models and
  decoders that were written from the protocol specifications and share no code with the model.
- **Is the RTL the same design?** The Verilog must match the model on every pad on every clock, under the
  same programs and under constrained-random ones.

Properties that simulation cannot settle, such as "never" and "for every polynomial", are proved
formally. The final layout is then checked by the Tiny Tapeout flow.

| Layer | What is checked | Result | Where |
|---|---|---|---|
| Protocol tests | 18 programs for known protocols, and 3 for protocols picked after the freeze, against independent references | pass | `model/tests/test_examples.py`, `test_protocols.py`, `test_blind.py` |
| Host library | Every driver class against the same device models, one of them through the real SPI pins | pass | `model/tests/test_hostlib.py` |
| Trained decoder | The proven noise limit of 15 line codes, tried on the model at the limit and beyond it | no wrong bit at the limit | `model/tests/test_neural.py` |
| Frame repair | Damaged CAN and USB frames are repaired to what was sent | pass | `model/tests/test_neural.py` |
| Lockstep | RTL against model, every pad, every clock: 28 directed scenarios and 48 random seeds | pass | `model/tests/test_lockstep.py` |
| Golden waveforms | 28 scenarios reproduce their stored pad waveforms exactly | 28 of 28 | `model/tests/test_golden.py` |
| Formal proofs | FIFOs, bit stuffing, CRC and pad safety for all inputs; one reachability task | 5 of 5 | `formal/` |
| Planted bugs | 9 deliberate RTL bugs that the proofs must notice | 9 of 9 caught | `formal/run_formal.py` |
| Functional coverage | 198 behaviours, measured on the lockstep stimulus | 198 (100%) | [`coverage.md`](coverage.md) |
| Pin-level, RTL | Host port, UART and the repair of a damaged CAN frame through the chip's pins, cocotb | 4 of 4 | `test/` |
| Pin-level, gates | The same tests on the netlist after place and route | 3 of 3 before the trained decoder; not yet run with it | `gl_test` job |
| Layout | Precheck with IHP's KLayout DRC deck, LVS, antenna, hold timing | pass | `gds` and `precheck` jobs, [`area.md`](area.md) |

The simulation suite is 187 pytest tests and 4 cocotb tests. The trained decoder and frame repair were added on
1 January 2027. Simulation, proofs, coverage and golden waveforms were run again with them. **The gate-level and layout
results are from before that**, from the build of `main` at `4c06112`
([run 52264480622](https://github.com/PiyushSingh0014/ttihp-timed-lane-engine/actions/runs/52264480622),
28 December 2026).

## 2. Bugs found

| Found by | Bug | What was done |
|---|---|---|
| Pin-level cocotb test, week 1 | **Host port:** it removed a word from the RX FIFO when a read started, so a read that ended early lost data | A word is now removed only after its 32nd bit has been clocked out. The lockstep scenario `rxf_single_and_aborted_reads` covers it |
| Work on the model, before the freeze | **Instruction set:** a one-bit buffer in front of the encoder let a pending stuff bit collide with an end-of-frame symbol | `out enc` and `set sym` now complete at the bit boundary and wait for stuff bits |
| Formal proof `stuff` | **Bit stuffer:** if a program turns stuffing back on in the middle of a run that is already longer than N, no stuff bit is sent until the run ends | Not fixed in this version. It is documented as a rule, "start stuffed frames with `sync chain`", which every example follows (section 5) |
| USB transmitter to receiver loopback | **Program:** `usb_ls_tx` showed an end-of-packet level for up to one bit when its drivers turned on | It now sets the idle level first |
| I2C driver test | **Host library:** the driver returned before the STOP condition was on the bus | The driver waits for the lane to take a do-nothing word after the STOP |
| CAN transmitter to receiver loopback | **System:** pads are low after reset, which is a dominant level in CAN, so a receiver saw a start of frame | Documented: keep the transceiver in standby until the lanes run |
| Post-route timing, 26 December | **Layout:** one hold violation of 0.09 ns in the fast corner | More hold margin in the build settings; the final build has none |

## 3. Protocol tests

Each program in `examples/` runs on the model with a bus partner from
[`buses.py`](../model/tests/buses.py) or a decoder from [`refs.py`](../model/tests/refs.py). These know the
protocol, not the chip. They include an I2C target that stretches the clock, a JTAG TAP, an ARM SWD port that
checks parity, a 1-Wire thermometer and a CAN decoder that removes stuff bits itself. The tests cover
error paths as well: a missing acknowledge, lost arbitration, a corrupted CRC that must not be acknowledged,
deselecting in the middle of a byte, and senders whose clock is off by up to the limit of their standard.
[`protocols.md`](protocols.md) lists what each program is checked against.

Three programs were written for protocols chosen after the design was frozen, from public documents only.
All three worked on their first run. [`blind.md`](blind.md) describes this and the limits it showed.

## 4. Lockstep: RTL against model

`test_lockstep.py` records the pad inputs of a scenario, applies them to the RTL in Icarus Verilog and
compares all 24 output values (`uo_out`, `uio_out`, `uio_oe`) with the model on every clock. The scenarios load their
programs through the SPI pins, so the host port is tested all the time. There are five kinds:

- 28 directed scenarios, which between them run almost every example program;
- 12 seeds of random instructions, settings, routes and inputs;
- 12 seeds of `random_chain_scenario`, where the coding-chain and clock settings fit together and the encoder is
  looped back into the receiver, so that the deep states are reached;
- 12 more of these with trained decoders of random weights and tables;
- 12 seeds of `repair_fuzz`: short frames from a noisy line through frame repair, with random CRCs, weights and limits.

The simulated RTL is the one that is built, including the latch-based program memory.

To check the tests themselves, seven errors were put into the RTL of the two newest blocks, one at a time. At first the random tests missed
four. They were made sharper and two directed scenarios were added, and now six of the seven are caught. The seventh stops a sum at
510 instead of 511, which no pin can show.

## 5. Formal proofs

SymbiYosys with the z3 solver, k-induction (`mode prove`): a PASS is a proof for all time,
not a bounded search. Properties live in two include files that the RTL pulls in only when
`FORMAL` is defined (`read_verilog -formal`), so synthesis and simulation never see them:
`formal/tle_lane_props.vh` (end of `tle_lane`) and `formal/tle_top_props.vh` (end of the
top module).

**Lane proofs** (`formal/lane.sby`). The lane itself is the top module, so every input is a
free variable on every cycle: host register writes, IMEM writes (any program), pads, events,
`run` and `restart`. IMEM is built from flip-flops for the proof (`TLE_FLOP_IMEM`); the chip
uses a latch array with the same read behaviour, covered by the lockstep simulations.

| Task | Property |
|---|---|
| `fifo` | The TX and RX FIFOs equal a reference 4-entry shift-register queue at all times: counts match and never exceed 4; the lane never pops an empty TX FIFO or pushes a full RX FIFO; every stored word, the word the lane pulls and the word the host reads equal the reference's; `FSTAT` and `rxf_ne` report the true counts. So no word is ever lost, duplicated, reordered or corrupted. |
| `stuff` | From a chain reset (`sync chain`, restart or chip reset), while stuffing stays enabled: the emitted TX bit stream (data and stuff bits) never has a run longer than N identical bits (identical mode, CAN) or N ones (ones mode, USB/HDLC), for every N in 1-7; a stuff bit is sent exactly when the run reaches N and always breaks it; on RX the destuffer drops exactly the bit after every run of N and flags `stuff_err` exactly when that bit fails to break the run. |
| `crc` | Every data bit into the CRC (TX or RX source) is one step of a textbook bit-serial CRC written independently in the property file, for every width 1-32 and every polynomial; with no data bit and no instruction write the register holds; `mov crc` reads the register with the optional xor-out, cut to the width; `jmp crc_ok` compares exactly the low W bits with the residue. |
| `cover` | Reachability, so the proofs are not vacuous: both FIFOs fill, a host push to a full FIFO is dropped, host and lane use the RX FIFO in the same cycle, a stuff bit is sent, dropped and flagged when wrong, and the CRC steps from both sources. |

**Top-level proof** (`formal/top.sby`, task `pads`). Every lane is replaced by
`formal/tle_lane_stub.v`, whose outputs are free variables, so the result holds whatever the
lane programs do, for any pad inputs and any host SPI traffic:

- while `rst_n` is low no pad is driven and all outputs are low;
- a pad whose `PADCFG` entry is 0 (its reset value) is never driven: nothing reaches a pin
  until the host routes it;
- a bidirectional pad in open-drain mode never drives high, and in open-source mode never
  drives low: a program bug cannot short an I2C, 1-Wire or CAN-transceiver line against
  another device;
- `uo_out[7]` is always the host-port MISO: no lane or `PADCFG` setting can take over the
  host link.

**Planted bugs.** `run_formal.py` then edits a copy of the RTL once per bug and reruns the
proof that should notice. Lane bugs must be caught by bounded model checking from reset (a
real 12-cycle-or-shorter trace); pad bugs need a `PADCFG` write over SPI (~115 cycles), so for
those the k-induction proof must fail on a pad property (any `PADCFG` value is reachable).

| Planted bug | Caught by |
|---|---|
| TX FIFO accepts a 5th word | `fifo` |
| RX FIFO writes one slot too far | `fifo` |
| Stuff bit sent one bit late | `stuff` |
| Stuff bit has the wrong value | `stuff` |
| Destuffer drops the wrong bit | `stuff` |
| CRC feedback taken from the wrong bit | `crc` |
| CRC polynomial not cut to the width | `crc` |
| Open-drain pad drives high | `pads` |
| A lane can take over the MISO pin | `pads` |

All five proofs pass and all nine bugs are caught (about 2.5 minutes on a 4-core machine).

**A finding from the proofs.** The stuffer's run counter keeps counting while stuffing is off (`sync nostuff`)
and saturates at 7; only `sync chain`, `set sym` or a restart clears it. If a program turned
stuffing back on with `sync stuff` in the middle of a run already longer than N, no stuff bit
would be inserted until the run broke. That is why the `stuff` proof starts from a chain reset.
Every example program starts its frames with `sync chain`, so none is affected, and
[`isa.md`](isa.md) says to do so. Comparing `tx_run >= stuff_n` instead of `==` in the RTL and
model would remove the restriction in a later version.

**Tools.** `formal/run_formal.py` uses a native SymbiYosys install if one is on `PATH`,
otherwise the pip packages `yowasp-yosys` (Yosys and SymbiYosys compiled to WebAssembly) and
`z3-solver`, which need no root and behave the same on Linux, WSL and macOS:

```sh
pip install yowasp-yosys z3-solver
python3 formal/run_formal.py              # proofs + planted bugs
python3 formal/run_formal.py lane:stuff   # one task
python3 formal/run_formal.py --keep work  # keep counterexample traces (VCD) in ./work
```

## 6. Coverage

`model/tests/coverage.py` wraps the model's lane step (without changing the model) and
records 198 behaviour bins: every opcode, every jump condition taken and not taken, every
`in`/`out`/`mov`/`set` source and destination, every stall reason, tick tags, side-set,
delays, wrap, every coding-chain event (NRZ/NRZI/Manchester bits, stuff bits of both kinds,
symbols, differential, inversion, CRC steps from both sources, readback mismatch, stuff
error), NCO ticks, hard and soft sync (pulled back, pushed on, clamped to SJW, outside the
window), FIFO corners, and every outcome of the trained decoder and frame repair. Because the lockstep tests prove the RTL equals the model on the
same stimulus, this measures what the RTL was exercised on too.

The first report showed the fully random lockstep stimulus reached 151 of the 176 bins it had then: random
configuration words almost never form a working coding chain. A second generator,
`random_chain_scenario` (self-consistent chain and NCO settings, encoder pins looped back into
the RX chain, a weighted instruction mix), raised that to 168, and the 12 new seeds pass
lockstep. Two more generators for the trained decoder and frame repair
were added with those blocks. The current numbers are in [`coverage.md`](coverage.md).

## 7. Golden waveforms

`model/tests/golden/<scenario>.txt.gz` holds, for each of the 28 directed lockstep scenarios
(between them almost every example program, including the blind-protocol ones), the pad inputs and
outputs on every cycle where a pad changes. `test_golden.py` reruns each scenario and fails on
the first differing cycle, saying whether the outputs changed (a behaviour change) or the
inputs changed first (the test, or the program it loads, changed). The lockstep tests compare
the RTL with the model on the same scenarios, so the RTL is held to the same waveforms.

The files are complete test vectors and can be replayed into the RTL or a gate-level netlist
without Python. To accept an intended change: `cd model && python tests/golden.py --update`,
then review and commit. `python tests/golden.py --vcd DIR` writes one VCD per scenario for
GTKWave.

## 8. Gate-level simulation and layout checks

On every build the `gl_test` job runs the pin-level tests on the netlist that comes out of place and route,
with the foundry's cell models. They read the ID register over SPI, load a program into the latch memory, send four
bytes by UART, receive four bytes back on a second lane, and repair a damaged CAN frame. This checks that synthesis, the clock gates and the
latches kept the behaviour. It is a functional simulation without wire delays. Timing is covered by static timing
analysis in three corners, reported in [`area.md`](area.md#2-timing).

The `precheck` job runs Tiny Tapeout's checks on the final GDS, including IHP's KLayout design-rule deck. LVS and antenna
checks run inside the flow and report no errors.

## 9. What has not been checked

- **No hardware.** Nothing has run on silicon or on an FPGA yet. The [FPGA prototype](fpga.md) is simulated, but it has not been built or tried
  on a board, and the host library has not run on an RP2350.
- **Real devices.** The bus partners are models written from specifications. A real USB hub or CAN network may do things
  they do not. USB is checked at packet level; there is no enumeration.
- **Timing at the slow corner.** 60 MHz is not met at 1.08 V and 125 °C. The limit there is about 55 MHz.
- **The layout with the trained decoder.** The first build with it has not been run yet.
- **Gate-level depth.** The gate-level tests cover the host port, UART and one CAN frame, not every protocol.
- **Training.** The proof covers a line code as it was described or recorded, with a correct bit clock. It says nothing about a signal
  that looks different. `test_neural.py` runs the limit together with the real clock recovery for four codes only.
- **Lane control flow is not proved formally.** The proofs cover the FIFOs, stuffing, CRC and pads. The rest of the lane rests on lockstep.

## 10. Running it

```sh
pip install -r test/requirements.txt yowasp-yosys z3-solver   # and Icarus Verilog
cd model && python -m pytest -q                         # models, lockstep, golden waveforms (about 5 minutes)
python tests/coverage_report.py                         # coverage
cd ../test && make                                      # cocotb, RTL
python3 ../formal/run_formal.py                         # proofs and planted bugs (about 3 minutes)
```
