# Verification

How the Timed-Lane Engine is checked, and what each check proves. Everything here runs
from the repository with free tools; the run scripts `R2` (simulation) and `R6` (deep
verification) in the project runbook run all of it.

| Layer | What | Where | Run |
|---|---|---|---|
| Golden model | Cycle-accurate Python model = the specification | `model/tle/model.py` | - |
| Protocol tests | Every example program against an independent bus model or reference decoder | `model/tests/test_examples.py`, `test_protocols.py`, `test_blind.py`, `test_hostlib.py` | `pytest` |
| Lockstep | RTL (Icarus) vs model, every pad, every cycle: 24 directed scenarios + 2 x 12 constrained-random seeds | `model/tests/test_lockstep.py` | `pytest` |
| Golden waveforms | Every directed scenario must reproduce its stored pad waveform exactly | `model/tests/test_golden.py`, `model/tests/golden/` | `pytest` |
| Formal proofs | FIFOs, bit stuffing, CRC, pad safety proved for every program and host behaviour | `formal/` | `python3 formal/run_formal.py` |
| Planted bugs | 9 bugs put into the RTL one at a time; the proofs must catch each | `formal/run_formal.py` | same |
| Coverage | Which behaviours the lockstep stimulus exercises | `model/tests/coverage.py`, [`coverage.md`](coverage.md) | `python tests/coverage_report.py` |
| Pin-level | Tiny Tapeout cocotb test, RTL and gate-level netlist | `test/` | `make` |
| FPGA | The RTL on a ZedBoard or ZCU104; a self-test loads a program through the real host port | `fpga/`, [`fpga.md`](fpga.md) | Vivado, `model/tests/test_fpga.py` (simulation) |

## Formal proofs (Phase E1)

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

**Finding.** The stuffer's run counter keeps counting while stuffing is off (`sync nostuff`)
and saturates at 7; only `sync chain`, `set sym` or a restart clears it. If a program turned
stuffing back on with `sync stuff` in the middle of a run already longer than N, no stuff bit
would be inserted until the run broke. That is why the `stuff` proof starts from a chain reset.
Every example program starts its frames with `sync chain`, so none is affected, and
`docs/isa.md` now says to do so. Comparing `tx_run >= stuff_n` instead of `==` in the RTL and
model would remove the restriction; it is a candidate for the next RTL change.

**Tools.** `formal/run_formal.py` uses a native SymbiYosys install if one is on `PATH`,
otherwise the pip packages `yowasp-yosys` (Yosys and SymbiYosys compiled to WebAssembly) and
`z3-solver`, which need no root and behave the same on Linux, WSL and macOS:

```sh
pip install yowasp-yosys z3-solver
python3 formal/run_formal.py              # proofs + planted bugs
python3 formal/run_formal.py lane:stuff   # one task
python3 formal/run_formal.py --keep work  # keep counterexample traces (VCD) in ./work
```

## Coverage (Phase E2)

`model/tests/coverage.py` wraps the model's lane step (without changing the model) and
records 176 behaviour bins: every opcode, every jump condition taken and not taken, every
`in`/`out`/`mov`/`set` source and destination, every stall reason, tick tags, side-set,
delays, wrap, every coding-chain event (NRZ/NRZI/Manchester bits, stuff bits of both kinds,
symbols, differential, inversion, CRC steps from both sources, readback mismatch, stuff
error), NCO ticks, hard and soft sync (pulled back, pushed on, clamped to SJW, outside the
window), and FIFO corners. Because the lockstep tests prove the RTL equals the model on the
same stimulus, this measures what the RTL was exercised on too.

The first report showed the fully random lockstep stimulus reached 151 of 176 bins: random
configuration words almost never form a working coding chain. A second generator,
`random_chain_scenario` (self-consistent chain and NCO settings, encoder pins looped back into
the RX chain, a weighted instruction mix), raised that to 168, and the 12 new seeds pass
lockstep. The current numbers and the remaining holes are in [`coverage.md`](coverage.md).

## Golden waveforms (Phase E3)

`model/tests/golden/<scenario>.txt.gz` holds, for each of the 24 directed lockstep scenarios
(between them every example program, including the blind-protocol ones), the pad inputs and
outputs on every cycle where a pad changes. `test_golden.py` reruns each scenario and fails on
the first differing cycle, saying whether the outputs changed (a behaviour change) or the
inputs changed first (the test, or the program it loads, changed). The lockstep tests compare
the RTL with the model on the same scenarios, so the RTL is held to the same waveforms.

The files are complete test vectors and can be replayed into the RTL or a gate-level netlist
without Python. To accept an intended change: `cd model && python tests/golden.py --update`,
then review and commit. `python tests/golden.py --vcd DIR` writes one VCD per scenario for
GTKWave.
