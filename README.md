![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# Timed-Lane Engine

A reprogrammable protocol-emulator ASIC for Tiny Tapeout (IHP 130 nm, 8x4 tiles), built for
the Jane Street protocol-emulator competition. Three timed lanes run small programs with an
NCO/DPLL timebase and a hardware coding chain (CRC, bit stuffing, NRZI, Manchester,
differential, readback), so one chip can speak UART, SPI, I2C, CAN, low-speed USB, PS/2,
WS2812, Joybus, JTAG, SWD and protocols it was never designed for.

| Path | What |
|---|---|
| [`docs/isa.md`](docs/isa.md) | Instruction set and register map (v1) |
| [`docs/protocols.md`](docs/protocols.md) | Each protocol program, its host interface and what it is tested against |
| [`docs/area.md`](docs/area.md) | Area and timing after place and route |
| [`docs/verification.md`](docs/verification.md) | How it is verified: lockstep, golden waveforms, formal proofs, planted bugs, coverage |
| [`docs/info.md`](docs/info.md) | Tiny Tapeout datasheet page |
| `model/tle/` | `isa.py` (encodings, single source of truth), `model.py` (cycle-accurate golden model), `asm.py` (assembler) |
| `examples/` | Assembly programs for each protocol |
| `src/` | RTL: `tt_um_piyushsingh0014_tle.v` (top), `tle_lane.v`, generated `.vh` headers |
| `model/tests/` | pytest: protocol tests on the model, lockstep RTL vs model on every pad, every cycle, golden waveforms; coverage report |
| [`docs/fpga.md`](docs/fpga.md), `fpga/` | FPGA prototype on ZedBoard or ZCU104, with a built-in self-test |
| `formal/` | SymbiYosys proofs (FIFOs, bit stuffing, CRC, pad safety) and the planted-bug check |
| `model/tle/hostlib.py`, `host/micropython/` | Host library (PC and RP2350 MicroPython) with one driver class per protocol program |
| `test/` | cocotb pin-level tests for the Tiny Tapeout flow |
| `synth/area.py` | Yosys block synthesis and area report |

## Quick start

```sh
cd model
python -m pytest -q                              # model, lockstep RTL vs model (needs iverilog)
PYTHONPATH=. python -m tle.asm ../examples/can_tx.tla -l   # assemble and list a program
cd ../test && make                               # cocotb tests
python3 ../synth/area.py                         # area report (needs yosys)
python3 ../formal/run_formal.py                  # formal proofs (pip install yowasp-yosys z3-solver)
python tests/coverage_report.py                  # coverage of the lockstep stimulus (from model/)
python3 ../scripts/gen_vh.py                     # regenerate src/*.vh after editing isa.py
```

## What is Tiny Tapeout?

Tiny Tapeout is an educational project that makes it easier and cheaper than ever to get
digital and analog designs manufactured on a real chip. See https://tinytapeout.com.
