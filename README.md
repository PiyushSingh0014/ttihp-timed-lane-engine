![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# Timed-Lane Engine

A reprogrammable protocol-emulator ASIC for Tiny Tapeout (IHP 130 nm, 8x4 tiles), built for
the Jane Street protocol-emulator competition. Three timed lanes run small programs with an
NCO/DPLL timebase and a hardware coding chain (CRC, bit stuffing, NRZI, Manchester,
differential, readback), so one chip can speak UART, SPI, I2C, CAN, low-speed USB, PS/2,
WS2812, 1-Wire, JTAG, SWD and protocols it was never designed for.

**Lanes that learn the wire.** Each lane has a small trained decoder: three neurons and a table that learn on a PC to turn
a noisy signal into bits, with an exact proof of the noise they survive. If a CRC is still wrong, lane 0 finds the few
uncertain bits that would make it right and repairs the frame.

A CAN transmitter with stuffing, CRC, arbitration and acknowledge check is 30 instructions. A USB low-speed packet
transmitter is 10.

![Block diagram of the chip](docs/img/chip.svg)

**Status (1 January 2027).** The RTL with the trained decoder and frame repair passes all simulation tests and formal proofs. It has
not been laid out yet. The version before it (28 December) passed the gate-level tests and the Tiny Tapeout precheck, with
timing met at 60 MHz in typical conditions and at about 55 MHz in the hot, low-voltage worst case. Nothing has run on hardware yet.

## Documentation

| Read this | For |
|---|---|
| [Architecture](docs/architecture.md) | what is on the chip, how a lane works and why it was designed this way |
| [Instruction set manual](docs/isa.md) | exact behaviour of instructions, registers and the host port |
| [Assembler guide](docs/assembler.md) | writing, building and loading programs, with worked examples |
| [Protocol programs](docs/protocols.md) | what each example does and its host interface |
| [Blind protocols](docs/blind.md) | three protocols added after the design was frozen, and the limits they showed |
| [Verification](docs/verification.md) | strategy, results, bugs found and what has not been checked |
| [Area and timing](docs/area.md) | results after place and route |
| [Wiring notes](docs/wiring.md) | connecting real parts |
| [FPGA prototype](docs/fpga.md) | running the RTL on a ZedBoard or ZCU104 |
| [How AI was used](docs/ai-use.md) | disclosure |
| [Datasheet page](docs/info.md) | the page for the Tiny Tapeout datasheet |

## Repository map

| Path | What |
|---|---|
| `src/` | RTL: `tt_um_piyushsingh0014_tle.v` (top), `tle_lane.v`, generated `.vh` headers; build settings and timing constraints |
| `model/tle/` | `isa.py` (encodings, single source of truth), `model.py` (cycle-accurate golden model), `asm.py` (assembler), `hostlib.py` (host library) |
| `examples/` | assembly programs, one per protocol |
| `model/tests/` | pytest: protocol tests, RTL against model, golden waveforms, coverage |
| `formal/` | SymbiYosys proofs and the planted-bug check |
| `test/` | cocotb pin-level tests for the Tiny Tapeout flow |
| `host/micropython/` | SPI port for the host library on the RP2350 |
| `fpga/` | FPGA top levels with a built-in self-test |
| `synth/`, `scripts/` | area report, header generator, timing report helper |

## Quick start

```sh
pip install -r test/requirements.txt             # pytest and cocotb; also install iverilog
cd model
python -m pytest -q                              # model, lockstep RTL vs model
PYTHONPATH=. python -m tle.asm ../examples/can_tx.tla -l   # assemble and list a program
python tests/coverage_report.py                  # coverage of the lockstep stimulus
python3 ../synth/area.py                         # area report (needs yosys)
python3 ../formal/run_formal.py                  # formal proofs (pip install yowasp-yosys z3-solver)
python3 ../scripts/gen_vh.py                     # regenerate src/*.vh after editing isa.py
cd ../test && make                               # cocotb tests
```

## What is Tiny Tapeout?

Tiny Tapeout is an educational project that makes it easier and cheaper than ever to get
digital and analog designs manufactured on a real chip. See https://tinytapeout.com.
