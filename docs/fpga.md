# FPGA prototype

The chip's own RTL (`src/`), unchanged, runs on an FPGA board so its programs can be tried on
real wires before the silicon exists. Two boards are supported:

| | ZedBoard (Zynq-7020) | ZCU104 (Zynq UltraScale+ ZU7EV) |
|---|---|---|
| Top level | `fpga/zedboard/tle_zedboard.v` | `fpga/zcu104/tle_zcu104.v` |
| Pins | `fpga/zedboard/zedboard.xdc` | `fpga/zcu104/zcu104.xdc` |
| Chip pins brought out | all 24: ui_in, uo_out, uio | 16: ui_in, uo_out (only two Pmods) |
| Reset | BTNC | CPU_RESET |
| LEDs | LD0-LD6 = uo_out[0..6], LD7 = heartbeat | LED0-2 = uo_out[0..2], LED3 = heartbeat |

Both use `fpga/tle_fpga_core.v`, which holds the chip top level plus two FPGA-only helpers,
and an MMCM that makes the chip clock (60 MHz by default, as on the Tiny Tapeout demo board;
50, 40 or 30 MHz if timing needs it). The IMEM is built from flip-flops (`TLE_FLOP_IMEM`): the
chip's latch array only makes sense in silicon.

## Pin map

ZedBoard (Pmod pins 1-4 = bits 0-3, pins 7-10 = bits 4-7; pins 5/11 GND, 6/12 3.3 V):

| Pmod | Chip pins | Notes |
|---|---|---|
| JA | ui_in[7:0] | host port: SCK = ui_in[5] (JA8), CS_n = ui_in[6] (JA9), MOSI = ui_in[7] (JA10); CS_n has a pull-up, the rest pull-downs |
| JB | uo_out[7:0] | host MISO = uo_out[7] (JB10) |
| JC | uio[7:0] | bidirectional, weak pull-ups so open-drain programs (I2C, 1-Wire) work without resistors |

ZCU104: PMOD0 (J55) nets `PMOD0_0`..`PMOD0_7` = ui_in[0..7], PMOD1 (J87) nets
`PMOD1_0`..`PMOD1_7` = uo_out[0..7]. The header pin number of each net is in the ZCU104 user
guide (UG1267), Pmod table. Programs that use uio pins (I2C, PS/2, 1-Wire, SPI target, JTAG
TDO...) need the ZedBoard.

All I/O is 3.3 V.

## Self-test (no other hardware needed)

Right after reset, `tle_fpga_core` replays `fpga/selftest_rom.mem` into the chip's SPI host
port (ui_in[7:5]), exactly as an external host would, then hands ui_in back to the Pmod
pins. The ROM loads `fpga/selftest.tla`: a light that runs back and forth over uo_out[6:0]
about 7 steps a second. On the ZedBoard that is LD0-LD6; LD7 blinks once a second to show the
clock. A running light means the host port, the register map, IMEM, the NCO, a lane and the
pad fabric all work on the FPGA. Pressing reset runs the self-test again.

The ROM is generated from the program by `fpga/gen_selftest.py` (with the same SPI driver
the lockstep tests use); `model/tests/test_fpga.py` checks that the committed ROM is current
and simulates the ZedBoard top level in Icarus to check the light really runs.

## Driving it from a host

Any SPI master at 3.3 V can be the host: wire SCK, CS_n and MOSI to JA8, JA9, JA10 and MISO
from JB10 (plus GND), and use the same register protocol as the chip (`docs/isa.md`). The
RP2350 MicroPython library (`host/micropython/`) works unchanged; give `SpiPort` the GPIOs
wired to those pins. Keep SCK at or below ~4 MHz, as on the chip.

## Build

Run Vivado in batch mode from the root of the repository. The build has not been tried yet, so expect
the timing at 60 MHz to need checking (use a lower `mhz` if it fails):

```
vivado -mode batch -source fpga/build.tcl -tclargs <zedboard|zcu104> <out_dir> [mhz] [rom|-] [program 0|1]
```

It writes the bitstream, `timing.txt`, `utilization.txt` and a one-line `summary.txt`
(`FPGA_RESULT PASS/FAIL ... wns=...`). A free Vivado licence covers both boards' devices.
Yosys `synth_xilinx` puts the ZedBoard design at about 10,400 cells (roughly 10k LUTs and 5k
flip-flops), about a fifth of the Zynq-7020.
