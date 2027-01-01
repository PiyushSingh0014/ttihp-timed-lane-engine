#!/usr/bin/env python3
"""Synthesise TLE blocks with Yosys against the IHP CMOS5L typical library and report area.

Mirrors LibreLane with SYNTH_STRATEGY "AREA 0" (src/config.json): no synthesis buffering, one
tie cell per constant connection (hilomap). Place-and-route buffering is not included.

    python3 synth/area.py            # writes synth/area_report.md and synth/area.json
"""
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LIB = os.path.join(HERE, 'lib', 'sg13cmos5l_stdcell_typ_1p20V_25C.lib')
SRC = os.path.join(ROOT, 'src')
PICORV32 = os.environ.get('PICORV32', '/tmp/ext/picorv32/picorv32.v')
CLOCK_PS = 16667                     # 60 MHz

# Tiny Tapeout IHP CMOS5L 8x4 slot (tt-support-tools tech/ihp-sg13cmos5l/tile_sizes.yaml)
DIE_W, DIE_H = 1724.16, 710.64
SITE_W, SITE_H = 0.48, 3.78
CORE_W = DIE_W - 2 * 6 * SITE_W      # LEFT/RIGHT_MARGIN_MULT = 6 (template src/config.json)
CORE_H = DIE_H - 2 * 1 * SITE_H      # TOP/BOTTOM_MARGIN_MULT = 1
CORE_AREA = CORE_W * CORE_H

# IHP SRAM macros (LEF SIZE; sg13cmos5l_sram links to sg13g2_sram)
SRAM = {'RM_IHPSG13_1P_256x32': (416.64, 118.78), 'RM_IHPSG13_1P_512x32': (416.64, 191.34),
        'RM_IHPSG13_1P_1024x32': (416.64, 336.46)}

TOP_SRC = [os.path.join(SRC, f) for f in ('tt_um_piyushsingh0014_tle.v', 'tle_lane.v', 'tle_neural.v',
                                           'tle_repair.v')]

LANE_SRC = TOP_SRC[1:]

TARGETS = [
    # name, top, files, defines, chparams, blackboxes
    ('lane (flop IMEM)', 'tle_lane', LANE_SRC, ['TLE_FLOP_IMEM'], {}, []),
    ('lane (latch IMEM)', 'tle_lane', LANE_SRC, [], {}, []),
    ('  IMEM 32x24, flops', 'blk_imem_flop', [os.path.join(HERE, 'blocks.v')], [], {}, []),
    ('  IMEM 32x24, latches', 'blk_imem_latch', [os.path.join(HERE, 'blocks.v')], [], {}, []),
    ('  FIFO 4x32 (one of two)', 'blk_fifo4x32', [os.path.join(HERE, 'blocks.v')], [], {}, []),
    ('  trained decoder (one per lane)', 'tle_neural', LANE_SRC, [], {}, []),
    ('  frame repair (lane 0 only)', 'tle_repair', LANE_SRC, [], {}, []),
    ('glue: host port, regs, sync/filter, pad fabric', 'tt_um_piyushsingh0014_tle', TOP_SRC, [], {},
     ['tle_lane']),
    ('chip Tier 1, flop IMEM', 'tt_um_piyushsingh0014_tle', TOP_SRC, ['TLE_FLOP_IMEM'], {}, []),
    ('chip Tier 1, latch IMEM', 'tt_um_piyushsingh0014_tle', TOP_SRC, [], {}, []),
    ('RV32E core candidate: PicoRV32, minimal', 'picorv32', [PICORV32], [],
     dict(ENABLE_COUNTERS=0, ENABLE_COUNTERS64=0, ENABLE_REGS_16_31=0, ENABLE_REGS_DUALPORT=0,
          LATCHED_MEM_RDATA=0, TWO_STAGE_SHIFT=0, BARREL_SHIFTER=0, TWO_CYCLE_COMPARE=0,
          TWO_CYCLE_ALU=0, COMPRESSED_ISA=0, CATCH_MISALIGN=0, CATCH_ILLINSN=0, ENABLE_PCPI=0,
          ENABLE_MUL=0, ENABLE_FAST_MUL=0, ENABLE_DIV=0, ENABLE_IRQ=0, ENABLE_TRACE=0), []),
]


def run(name, top, files, defines, params, blackboxes):
    defs = ' '.join(f'-D{d}' for d in defines)
    reads = '\n'.join(f'read_verilog -sv {defs} -I{SRC} {f}' for f in files)
    bb = '\n'.join(f'blackbox {b}' for b in blackboxes)
    chp = ''
    if params:
        chp = 'chparam ' + ' '.join(f'-set {k} {v}' for k, v in params.items()) + f' {top}'
    script = f"""
read_liberty -lib {LIB}
{reads}
{chp}
hierarchy -check -top {top}
{bb}
synth -flatten -top {top}
dfflibmap -liberty {LIB}
techmap -map {os.path.join(HERE, 'latch_map.v')}
abc -liberty {LIB} -D {CLOCK_PS}
hilomap -hicell sg13cmos5l_tiehi L_HI -locell sg13cmos5l_tielo L_LO
opt_clean -purge
tee -o {{stat}} stat -liberty {LIB}
"""
    with tempfile.TemporaryDirectory() as d:
        stat = os.path.join(d, 'stat.txt')
        ys = os.path.join(d, 'run.ys')
        with open(ys, 'w') as fh:
            fh.write(script.replace('{stat}', stat))
        log = subprocess.run(['yosys', '-q', '-l', os.path.join(d, 'log'), ys],
                             capture_output=True, text=True)
        if log.returncode:
            print(log.stdout[-3000:], log.stderr[-3000:])
            raise SystemExit(f'yosys failed for {name}')
        text = open(stat).read()
        full = open(os.path.join(d, 'log')).read()
    area = float(re.findall(r'Chip area for (?:top )?module.*?:\s*([\d.]+)', text)[-1])
    cells = int(re.findall(r'Number of cells:\s+(\d+)', text)[-1]) if 'Number of cells' in text else 0
    flops = sum(int(n) for c, n in re.findall(r'sg13cmos5l_(df\w+|sdf\w+)\s+(\d+)', text))
    latches = sum(int(n) for c, n in re.findall(r'sg13cmos5l_(dl\w+)\s+(\d+)', text))
    delays = [float(x) for x in re.findall(r'Delay\s*=\s*([\d.]+)\s*ps', full)]
    return dict(name=name, area=area, cells=cells, flops=flops, latches=latches,
                abc_delay_ps=max(delays) if delays else None)


EXPERIMENTS = [
    ('lane latch: baseline', []),
    ('lane latch: config registers write-only', ['TLE_EXP_NO_CFG_READBACK']),
    ('lane latch: no second NCO bank', ['TLE_EXP_NO_BANK1']),
    ('lane latch: one match register', ['TLE_EXP_ONE_MATCH']),
    ('lane latch: IN/OUT shift 1 bit only (shifter cost)', ['TLE_EXP_SHIFT1']),
    ('lane latch: all three trims', ['TLE_EXP_NO_CFG_READBACK',
                                     'TLE_EXP_NO_BANK1', 'TLE_EXP_ONE_MATCH']),
]


def experiments():
    out = []
    for name, defs in EXPERIMENTS:
        r = run(name, 'tle_lane', LANE_SRC, defs, {}, [])
        print(f"{name:48s} {r['area']:12.0f} um2  flops {r['flops']:5d}")
        out.append(r)
    return out


def main():
    results = []
    if '--experiments' in sys.argv:
        exp = experiments()
        with open(os.path.join(HERE, 'area_experiments.json'), 'w') as fh:
            json.dump(exp, fh, indent=1)
        return
    for t in TARGETS:
        if t[0].startswith('RV32E') and not os.path.exists(PICORV32):
            print('skipping', t[0], '(set PICORV32=path/to/picorv32.v)')
            continue
        r = run(*t)
        print(f"{r['name']:48s} {r['area']:12.0f} um2  cells {r['cells']:6d}  flops {r['flops']:5d}"
              f"  latches {r['latches']:5d}  {100 * r['area'] / CORE_AREA:5.1f}% of core")
        results.append(r)
    with open(os.path.join(HERE, 'area.json'), 'w') as fh:
        json.dump(dict(core_area=CORE_AREA, results=results, sram=SRAM), fh, indent=1)


if __name__ == '__main__':
    main()
