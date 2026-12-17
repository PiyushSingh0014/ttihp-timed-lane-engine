#!/usr/bin/env python3
"""Run every formal proof of the Timed-Lane Engine, then check that each proof catches a
deliberately planted bug (mutation check). Prints one summary table and exits non-zero if
any proof fails or any planted bug goes unnoticed.

    python3 formal/run_formal.py              # all proofs + all planted bugs
    python3 formal/run_formal.py --no-mutants # proofs only
    python3 formal/run_formal.py lane:fifo    # one task

Tools: a native SymbiYosys install (sby, yosys, yosys-smtbmc on PATH) or the pip packages
`yowasp-yosys` (Yosys + SymbiYosys as WebAssembly) and `z3-solver` (the z3 solver). The pip
route needs no root and works the same on Linux, WSL and macOS.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# (sby file, task, what it proves)
PROOFS = [
    ('lane', 'fifo', 'TX/RX FIFOs are exact 4-entry queues (no overflow, loss, reorder)'),
    ('lane', 'stuff', 'bit stuffing: no TX run longer than N; RX drops exactly the stuff bits'),
    ('lane', 'crc', 'CRC register = textbook bit-serial CRC, every width 1-32 and polynomial'),
    ('top', 'pads', 'pad safety: open-drain never drives high, unrouted pads never driven'),
    ('lane', 'cover', 'reachability: FIFOs fill, stuff bits sent/dropped/flagged, CRC steps'),
]

# Planted bugs: (name, file in src/, exact text, replacement, task that must FAIL)
MUTANTS = [
    ('TX FIFO accepts a 5th word', 'tle_lane.v',
     "wire txf_push_ok = host_txf_push && (txf_after_pop < 3'd4);",
     "wire txf_push_ok = host_txf_push && (txf_after_pop <= 3'd4);", 'lane:fifo'),
    ('RX FIFO writes one slot too far', 'tle_lane.v',
     "if (lane_rxf_push) rxf_mem[rxf_rd + rxf_cnt[1:0]] <= rxf_push_v;",
     "if (lane_rxf_push) rxf_mem[rxf_rd + rxf_cnt[1:0] + 2'd1] <= rxf_push_v;", 'lane:fifo'),
    ('stuff bit one bit late', 'tle_lane.v',
     "wire stuff_needed = (f_stuff_n != 3'd0) & stuff_on & (tx_run == f_stuff_n);",
     "wire stuff_needed = (f_stuff_n != 3'd0) & stuff_on & (tx_run == f_stuff_n + 3'd1);",
     'lane:stuff'),
    ('stuff bit has the wrong value', 'tle_lane.v',
     "tx_emit = 1'b1; tx_b = f_stuff_identical ? ~tx_last : 1'b0;",
     "tx_emit = 1'b1; tx_b = f_stuff_identical ? tx_last : 1'b0;", 'lane:stuff'),
    ('destuffer drops the wrong bit', 'tle_lane.v',
     "wire rx_isstuff = (f_stuff_n != 3'd0) & stuff_on & (rx_run == f_stuff_n);",
     "wire rx_isstuff = (f_stuff_n != 3'd0) & stuff_on & (rx_run == f_stuff_n - 3'd1);",
     'lane:stuff'),
    ('CRC feedback from the wrong bit', 'tle_lane.v',
     "wire [4:0]  crc_msb  = crc_w[4:0] - 5'd1;",
     "wire [4:0]  crc_msb  = crc_w[4:0] - 5'd2;", 'lane:crc'),
    ('CRC polynomial not cut to the width', 'tle_lane.v',
     "crc_step = ((c << 1) & cmask) ^ (fb ? cpoly : 32'd0);",
     "crc_step = ((c << 1) & cmask) ^ (fb ? f_crc_poly : 32'd0);", 'lane:crc'),
    ('open-drain pad drives high', 'tt_um_piyushsingh0014_tle.v',
     "2'd1:    begin uio_n[q - 8] = 1'b0;  oe_n[q - 8] = p_e & ~p_v; end",
     "2'd1:    begin uio_n[q - 8] = p_v;   oe_n[q - 8] = p_e; end", 'top:pads'),
    ('lane can take over the MISO pin', 'tt_um_piyushsingh0014_tle.v',
     "uo_n[7] = hp_miso;", "uo_n[7] = hp_miso | lout[0][7];", 'top:pads'),
]


def find_tools():
    """Return (sby command, environment) for a native or a YoWASP install."""
    env = dict(os.environ)
    if shutil.which('sby') and shutil.which('yosys') and shutil.which('yosys-smtbmc'):
        return ['sby'], env
    if shutil.which('yowasp-sby'):
        env.setdefault('YOSYS', 'yowasp-yosys')
        env.setdefault('SMTBMC', 'yowasp-yosys-smtbmc')
        env.setdefault('WITNESS', 'yowasp-yosys-witness')
        return ['yowasp-sby'], env
    sys.exit('SymbiYosys not found: pip install yowasp-yosys z3-solver (or install sby natively)')


def run_task(sby, env, workroot, name, task, timeout):
    """Run one SymbiYosys task in workroot (a copy of formal/ next to a copy of src/)."""
    t0 = time.time()
    p = subprocess.run(sby + ['-f', f'{name}.sby', task], cwd=os.path.join(workroot, 'formal'),
                       env=env, capture_output=True, text=True, timeout=timeout)
    out = p.stdout + p.stderr
    status = 'ERROR'
    for line in out.splitlines():
        if 'DONE (' in line:
            status = line.split('DONE (')[1].split(',')[0]
    return status, time.time() - t0, out


# Lane bugs must be caught by bounded model checking: a real trace from reset (12 cycles is
# enough to load a program and configuration) that breaks a property. Pad bugs need a PADCFG
# write over SPI first (~115 cycles, too deep for BMC), so for them the k-induction proof must
# fail instead, on a pad property. Any PADCFG value is reachable, since the host can write any
# word there, so such a failure is a real bug.
MUTANT_BMC_DEPTH = {'lane': 12}


def make_tree(dst, mutant=None):
    """Copy src/ and formal/ to dst; for a planted bug, edit the copy of the RTL and switch
    lane tasks to bounded model checking."""
    shutil.copytree(os.path.join(ROOT, 'src'), os.path.join(dst, 'src'))
    shutil.copytree(HERE, os.path.join(dst, 'formal'),
                    ignore=shutil.ignore_patterns('lane', 'top', 'lane_*', 'top_*', '__pycache__'))
    if not mutant:
        return
    _, fname, old, new, target = mutant
    path = os.path.join(dst, 'src', fname)
    text = open(path).read()
    if text.count(old) != 1:
        raise SystemExit(f'mutant text not found exactly once in {fname}: {old}')
    open(path, 'w').write(text.replace(old, new))
    name = target.split(':')[0]
    if name in MUTANT_BMC_DEPTH:
        sby = os.path.join(dst, 'formal', f'{name}.sby')
        lines = []
        for line in open(sby).read().splitlines():
            key = line.split(':')[-1].split()
            if key and key[0] == 'mode' and key[-1] == 'prove':
                line = line.replace('prove', 'bmc')
            elif key and key[0] == 'depth':
                line = line.split('depth')[0] + f'depth {MUTANT_BMC_DEPTH[name]}'
            lines.append(line)
        open(sby, 'w').write('\n'.join(lines) + '\n')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('only', nargs='*', help='tasks to run, e.g. lane:fifo top:pads')
    ap.add_argument('--no-mutants', action='store_true')
    ap.add_argument('--timeout', type=int, default=3600, help='seconds per task')
    ap.add_argument('--keep', help='keep work directories (traces) under this folder')
    args = ap.parse_args()

    sby, env = find_tools()
    print(f'Using {sby[0]}')
    work = args.keep or tempfile.mkdtemp(prefix='tle_formal_')
    os.makedirs(work, exist_ok=True)
    rows, bad = [], 0

    proofs = [p for p in PROOFS if not args.only or f'{p[0]}:{p[1]}' in args.only]
    base = os.path.join(work, 'design')
    if os.path.exists(base):
        shutil.rmtree(base)
    make_tree(base)
    for name, task, what in proofs:
        print(f'--- proof {name}:{task}: {what}', flush=True)
        status, secs, out = run_task(sby, env, base, name, task, args.timeout)
        ok = status == 'PASS'
        bad += not ok
        rows.append((f'{name}:{task}', 'PASS expected', status, secs, what))
        print(f'    {status} in {secs:.0f} s', flush=True)
        if not ok:
            print('\n'.join(l for l in out.splitlines() if 'summary' in l or 'ERROR' in l
                            or 'failed' in l.lower()))

    if not args.no_mutants:
        mutants = [m for m in MUTANTS if not args.only or m[4] in args.only]
        for i, m in enumerate(mutants):
            label, _, _, _, target = m
            name, task = target.split(':')
            d = os.path.join(work, f'mutant{i}')
            if os.path.exists(d):
                shutil.rmtree(d)
            make_tree(d, m)
            print(f'--- planted bug "{label}" -> {target} must fail', flush=True)
            status, secs, out = run_task(sby, env, d, name, task, args.timeout)
            failed = [l.split('failed assertion')[1].strip() for l in out.splitlines()
                      if 'failed assertion' in l]
            if name in MUTANT_BMC_DEPTH:
                ok = status == 'FAIL'
            else:
                ok = status in ('FAIL', 'UNKNOWN') and any('props' in f for f in failed)
            if failed:
                print(f'    failed: {failed[0]}')
            bad += not ok
            rows.append((target, f'bug: {label}', 'caught' if ok else f'MISSED ({status})', secs, ''))
            print(f'    {"caught" if ok else "NOT CAUGHT"} ({status}) in {secs:.0f} s', flush=True)

    print('\n=== Formal summary')
    print(f'{"task":<11} {"check":<42} {"result":<14} {"time":>6}')
    for task, check, res, secs, _ in rows:
        print(f'{task:<11} {check[:42]:<42} {res:<14} {secs:>5.0f}s')
    print(f'Work directories (counterexample traces): {work}')
    if bad:
        print(f'=== FORMAL: FAIL ({bad} problem(s))')
        return 1
    print('=== FORMAL: PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main())
