#!/usr/bin/env python3
"""Make fpga/selftest_rom.mem: the SPI host-port waveform that loads fpga/selftest.tla.

The FPGA core (fpga/tle_fpga_core.v) replays this ROM into ui_in[7:5] (SCK, CS_n, MOSI) right
after reset, one entry every HP clock cycles, exactly as an external host would. The bit
sequence comes from the same SpiHost driver the lockstep tests use, run with one step per
SPI half-period.

ROM format: one hex digit per line: bit 0 = SCK, bit 1 = CS_n, bit 2 = MOSI, bit 3 = end.

    python3 fpga/gen_selftest.py                       # rewrite fpga/selftest_rom.mem (60 MHz)
    python3 fpga/gen_selftest.py --clock 40e6          # for a 40 MHz FPGA build
    python3 fpga/gen_selftest.py --check               # fail if the file is out of date
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'model'))
sys.path.insert(0, os.path.join(ROOT, 'model', 'tests'))

from tle.asm import assemble_file                       # noqa: E402
from host import SpiHost                                # noqa: E402

PROGRAM = os.path.join(HERE, 'selftest.tla')
ROM = os.path.join(HERE, 'selftest_rom.mem')


class _Recorder:
    """Stands in for the chip: records the host-port pins of each SpiHost step."""

    def __init__(self):
        self.steps = []

    def step(self, ui, uio):
        self.steps.append((ui >> 5) & 7)               # SCK | CS_n << 1 | MOSI << 2
        return (0, 0, 0)


def rom_entries(clock_hz=60e6, program=PROGRAM):
    img = assemble_file(program, clock_hz)
    rec = _Recorder()
    host = SpiHost(rec, half_period=1)
    host.load(img, start=True)
    host.idle(4)
    return rec.steps + [0b1010]                         # end marker (CS_n high)


def render(entries):
    return ''.join(f'{e:x}\n' for e in entries)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--clock', type=float, default=60e6, help='FPGA clock in Hz')
    ap.add_argument('--out', default=ROM)
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    text = render(rom_entries(args.clock))
    if args.check:
        ok = os.path.exists(args.out) and open(args.out).read() == text
        print(f'{args.out}: {"up to date" if ok else "OUT OF DATE (run gen_selftest.py)"}')
        return 0 if ok else 1
    with open(args.out, 'w') as fh:
        fh.write(text)
    print(f'wrote {args.out}: {text.count(chr(10))} entries')
    return 0


if __name__ == '__main__':
    sys.exit(main())
