"""FPGA prototype (Phase E4): the self-test ROM is current, and the ZedBoard top level, simulated
with Icarus, loads the self-test program through the chip's SPI host port and runs it."""

import os
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
FPGA = os.path.join(ROOT, 'fpga')
sys.path.insert(0, FPGA)

import gen_selftest                                    # noqa: E402


def test_selftest_rom_is_current():
    want = gen_selftest.render(gen_selftest.rom_entries(60e6))
    with open(gen_selftest.ROM) as fh:
        assert fh.read() == want, 'run: python3 fpga/gen_selftest.py'


def test_zedboard_top_runs_selftest():
    if not shutil.which('iverilog'):
        pytest.skip('iverilog not installed')
    d = tempfile.mkdtemp(prefix='tle_fpga_')
    rom = os.path.join(d, 'rom.mem')
    # same program, assembled for a 2.4 kHz clock so one 8 Hz step is only 300 cycles
    with open(rom, 'w') as fh:
        fh.write(gen_selftest.render(gen_selftest.rom_entries(2400)))
    vvp = os.path.join(d, 'tb.vvp')
    src = [os.path.join(ROOT, 'src', f) for f in ('tt_um_piyushsingh0014_tle.v', 'tle_lane.v', 'tle_neural.v',
                                               'tle_repair.v')]
    subprocess.run(['iverilog', '-g2012', '-DTLE_FLOP_IMEM', '-o', vvp, '-I',
                    os.path.join(ROOT, 'src'), f'-Ptb_fpga.ROM_FILE="{rom}"',
                    os.path.join(FPGA, 'sim', 'tb_fpga.v'),
                    os.path.join(FPGA, 'zedboard', 'tle_zedboard.v'),
                    os.path.join(FPGA, 'tle_fpga_core.v')] + src, check=True)
    out = subprocess.run(['vvp', '-n', vvp], check=True, capture_output=True, text=True).stdout
    leds = [int(l.split()[2], 16) for l in out.splitlines() if l.startswith('LED ')]
    assert 'DONE busy=0' in out, out[-500:]
    seq = [v for v in leds if v]
    want = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x20, 0x10, 0x08, 0x04, 0x02, 0x01]
    assert seq[:len(want)] == want, seq
