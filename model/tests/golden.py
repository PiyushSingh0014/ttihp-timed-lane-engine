"""Golden waveforms (Phase E3): the pad outputs of every directed lockstep scenario, stored in
model/tests/golden/<scenario>.txt.gz (gzip text) and compared on every R2 run by test_golden.py.

The lockstep tests prove RTL == model for today's code. The golden files pin down what that
behaviour *is*, so any later change to the model, the assembler, an example program or the
RTL that alters a single pad on a single cycle of any example is caught and has to be
accepted on purpose (regenerate, review the diff, commit).

    cd model && python tests/golden.py --check            # compare (what the test does)
    cd model && python tests/golden.py --update           # rewrite the golden files
    cd model && python tests/golden.py --vcd OUTDIR       # VCD files to view in GTKWave

File format: '#' header lines (scenario, cycle count), then one line per cycle on which any
pad changed: cycle, the inputs ui_in uio_in, '|', the outputs uo_out uio_out uio_oe (hex).
The files are complete test vectors: they can be replayed into the RTL or a gate-level
netlist without Python.
"""

import argparse
import gzip
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from host import SpiHost                                      # noqa: E402
import test_lockstep as L                                     # noqa: E402

GOLDEN = os.path.join(HERE, 'golden')

# which example programs each scenario runs (for the docs and the report)
PROGRAMS = {
    'uart_loopback': 'uart_tx, uart_rx', 'rxf_single_and_aborted_reads': 'uart_tx, uart_rx',
    'uart_rx_offset': 'uart_rx', 'spi': 'spi_master', 'ws2812_joybus': 'ws2812, joybus',
    'can': 'can_tx', 'usb': 'usb_ls_tx', 'manchester_ps2': 'manchester_tx, ps2_rx',
    'dpll_soft': '(inline DPLL program)', 'crc_rx': '(inline CRC program)',
    'registers': '(register map)', 'stuff_identical5': '(inline stuffing program)',
    'stuff_ones6_nrzi': '(inline stuffing program)', 'i2c': 'i2c_controller', 'jtag': 'jtag',
    'swd': 'swd', 'spi_target': 'spi_target', 'ps2_host_tx': 'ps2_host_tx',
    'onewire': 'onewire', 'usb_tx_rx': 'usb_ls_tx, usb_ls_rx', 'can_tx_rx': 'can_tx, can_rx',
    'blind_dshot_wiegand': 'blind/dshot600, blind/wiegand_rx', 'nec_ir_tx': 'nec_ir_tx',
    'blind_sent_tx': 'blind/sent_tx',
}


def record(name):
    """Run one directed scenario on the model: (inputs, outputs) per cycle."""
    rec = L.Recorder()
    L.SCENARIOS[name](rec, SpiHost(rec, half_period=6, ui_extra=0))
    return rec.ins, rec.outs


def changes(ins, outs):
    """(cycle, ui_in, uio_in, uo_out, uio_out, uio_oe) on every cycle where any pad changed."""
    rows = []
    for i, (v, o) in enumerate(zip(ins, outs)):
        row = (v & 0xFF, v >> 8) + tuple(o)
        if not rows or row != rows[-1][1:]:
            rows.append((i,) + row)
    return rows


def render(name, ins, outs):
    lines = [f'# golden waveform: lockstep scenario {name} ({PROGRAMS.get(name, "")})',
             f'# cycles {len(outs)}',
             '# cycle ui_in uio_in | uo_out uio_out uio_oe (hex), one line per change']
    lines += [f'{c} {a:02x} {b:02x} | {u:02x} {v:02x} {e:02x}'
              for c, a, b, u, v, e in changes(ins, outs)]
    return '\n'.join(lines) + '\n'


def parse(text):
    head, rows = {}, []
    for line in text.splitlines():
        if line.startswith('# cycles '):
            head['cycles'] = int(line.split()[2])
        elif line and not line.startswith('#'):
            c, a, b, _, u, v, e = line.split()
            rows.append((int(c),) + tuple(int(x, 16) for x in (a, b, u, v, e)))
    return head, rows


def expand(rows, n):
    out, k, cur = [], 0, None
    for i in range(n):
        while k < len(rows) and rows[k][0] == i:
            cur = rows[k][1:]
            k += 1
        out.append(cur)
    return out


def compare(name, ins, outs):
    """None if the run matches its golden file, else a readable reason. Inputs are compared
    too: many scenarios are closed loops (a bus model answers the chip), so an input that
    differs *after* an output differed is a consequence; one that differs first means the test
    stimulus itself changed."""
    path = os.path.join(GOLDEN, f'{name}.txt.gz')
    if not os.path.exists(path):
        return f'no golden file {path}: run `python tests/golden.py --update`'
    with gzip.open(path, 'rt') as fh:
        head, rows = parse(fh.read())
    gold = expand(rows, head['cycles'])
    now = [(v & 0xFF, v >> 8) + tuple(o) for v, o in zip(ins, outs)]
    for i in range(min(len(gold), len(now))):
        if gold[i] != now[i]:
            what = ('the pad OUTPUTS changed (behaviour change)' if gold[i][:2] == now[i][:2]
                    else 'the pad INPUTS changed first (the test, or the program or settings it loads, changed)')
            ctx = '\n'.join(f'  cycle {c}: golden {fmt(gold[c])}  now {fmt(now[c])}'
                            for c in range(max(0, i - 2), min(len(gold), len(now), i + 3)))
            return f'{name}: differs from the golden waveform at cycle {i}: {what}\n{ctx}'
    if len(gold) != len(now):
        return f'{name}: {len(now)} cycles now, golden has {len(gold)}'
    return None


def fmt(r):
    return 'in {:02x}/{:02x} out {:02x}/{:02x}/{:02x}'.format(*r)


def write_vcd(path, name, outs):
    """Pads as a VCD: uo_out, uio_out, uio_oe as 8-bit buses plus each bit, 10 ns clock."""
    sigs = [('uo_out', 0), ('uio_out', 1), ('uio_oe', 2)]   # outputs only (inputs: see .txt)
    with open(path, 'w') as fh:
        fh.write(f'$comment golden waveform of lockstep scenario {name} $end\n$timescale 1ns $end\n')
        fh.write('$scope module tle $end\n')
        for k, (s, _) in enumerate(sigs):
            fh.write(f'$var wire 8 {chr(33 + k)} {s} [7:0] $end\n')
        fh.write('$upscope $end\n$enddefinitions $end\n')
        prev = None
        for i, o in enumerate(outs):
            if o != prev:
                fh.write(f'#{10 * i}\n')
                for k, (_, j) in enumerate(sigs):
                    if prev is None or o[j] != prev[j]:
                        fh.write(f'b{o[j]:08b} {chr(33 + k)}\n')
                prev = o
        fh.write(f'#{10 * len(outs)}\n')


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--check', action='store_true')
    g.add_argument('--update', action='store_true')
    g.add_argument('--vcd', metavar='OUTDIR')
    ap.add_argument('names', nargs='*', help='scenarios (default: all)')
    args = ap.parse_args()
    names = args.names or list(L.SCENARIOS)
    bad = 0
    for name in names:
        ins, outs = record(name)
        if args.update:
            os.makedirs(GOLDEN, exist_ok=True)
            # mtime=0: the same waveform always gives the same bytes (no spurious git diffs)
            with open(os.path.join(GOLDEN, f'{name}.txt.gz'), 'wb') as raw:
                with gzip.GzipFile(fileobj=raw, mode='wb', mtime=0, filename='') as fh:
                    fh.write(render(name, ins, outs).encode())
            print(f'wrote golden/{name}.txt.gz ({len(changes(ins, outs))} changes, {len(outs)} cycles)')
        elif args.vcd:
            os.makedirs(args.vcd, exist_ok=True)
            write_vcd(os.path.join(args.vcd, f'{name}.vcd'), name, outs)
            print(f'wrote {args.vcd}/{name}.vcd')
        else:
            why = compare(name, ins, outs)
            bad += why is not None
            print(f'{name}: {"OK" if why is None else why}')
    if args.check:
        print(f'=== GOLDEN: {"PASS" if not bad else f"FAIL ({bad})"}')
        return 1 if bad else 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
