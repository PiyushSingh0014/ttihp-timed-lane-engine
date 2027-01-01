"""Assembler for the Timed-Lane Engine (TLE) v1.

Source files (.tla) hold one or more lane programs plus pin and clock settings.
The output is a load image: an ordered list of host register writes
(lane configuration, instruction memory, pad routing, then lane start).

    python -m tle.asm examples/uart_tx.tla -o uart_tx.json --c uart_tx.h

See docs/assembler.md for the language reference.
"""

import argparse
import json
import re
import sys

from . import isa

CLOCK_HZ_DEFAULT = 60_000_000


class AsmError(Exception):
    pass


def _int(tok, defs):
    tok = tok.strip()
    if tok in defs:
        return defs[tok]
    try:
        return int(tok, 0)
    except ValueError:
        raise AsmError(f'expected a number, got {tok!r}')


def _frac256(tok):
    """'50%' or '0.5' -> units of 1/256 of a bit."""
    tok = tok.strip()
    v = float(tok[:-1]) / 100 if tok.endswith('%') else float(tok)
    if not 0 <= v < 1:
        raise AsmError(f'fraction {tok} out of range [0, 1)')
    return min(255, round(v * 256))


class LaneProg:
    def __init__(self, index, name):
        self.index = index
        self.name = name
        self.fields = {}
        self.instrs = []        # (lineno, text, mnemonic, args, mods)
        self.labels = {}
        self.wrap_target = None
        self.wrap = None
        self.side_count = 0
        self.side_opt = False
        self.notes = []
        self.pads = {}
        self.weights = {}       # neuron -> 16 weights
        self.table = None       # 64-bit decision table

    def set(self, name, value):
        self.fields[name] = value


class Assembler:
    def __init__(self, clock_hz=CLOCK_HZ_DEFAULT):
        self.clock_hz = clock_hz
        self.lanes = []
        self.defs = {}
        self.pads = {}           # pad index -> cfg byte
        self.filt_en = 0
        self.filt_n = 0
        self.cur = None

    # ------------------------------------------------------------------ parse
    def parse(self, text, fname='<src>'):
        for lineno, raw in enumerate(text.splitlines(), 1):
            line = raw.split(';', 1)[0].split('//', 1)[0].strip()
            if not line:
                continue
            try:
                self._line(line, lineno)
            except AsmError as e:
                raise AsmError(f'{fname}:{lineno}: {e}\n    {raw.strip()}') from None
        return self

    def _need_lane(self):
        if self.cur is None:
            self.cur = LaneProg(0, 'lane0')
            self.lanes.append(self.cur)
        return self.cur

    def _line(self, line, lineno):
        while True:
            m = re.match(r'^([A-Za-z_]\w*)\s*:\s*(.*)$', line)
            if not m:
                break
            ln = self._need_lane()
            if m.group(1) in ln.labels:
                raise AsmError(f'duplicate label {m.group(1)}')
            ln.labels[m.group(1)] = len(ln.instrs)
            line = m.group(2).strip()
            if not line:
                return
        if line.startswith('.'):
            self._directive(line, lineno)
        else:
            self._need_lane().instrs.append((lineno, line))

    def _directive(self, line, lineno):
        parts = line.split()
        d, args = parts[0].lower(), parts[1:]
        if d == '.clock':
            self.clock_hz = float(args[0])
            return
        if d == '.define':
            self.defs[args[0]] = _int(args[1], self.defs)
            return
        if d == '.filter':
            # .filter N pad pad ...
            self.filt_n = _int(args[0], self.defs)
            for p in args[1:]:
                idx = p
                if p.startswith('ui') and not p.startswith('uio'):
                    bit = int(p[2:])
                elif p.startswith('uio'):
                    bit = 8 + int(p[3:])
                else:
                    raise AsmError(f'bad pad {idx}')
                self.filt_en |= 1 << bit
            return
        if d == '.lane':
            idx = _int(args[0], self.defs)
            if not 0 <= idx < isa.N_LANES:
                raise AsmError('lane index must be 0..3')
            if any(l.index == idx for l in self.lanes):
                raise AsmError(f'lane {idx} defined twice')
            self.cur = LaneProg(idx, args[1] if len(args) > 1 else f'lane{idx}')
            self.lanes.append(self.cur)
            return
        ln = self._need_lane()
        if d == '.side_set':
            n = _int(args[0], self.defs)
            opt = 'opt' in args[1:]
            total = n + (1 if opt else 0)
            if total > 5:
                raise AsmError('side-set uses at most 5 bits')
            ln.side_count, ln.side_opt = total, opt
            ln.set('side_count', total)
            ln.set('side_opt', int(opt))
        elif d == '.side_pins':
            ln.set('side_base', _int(args[0], self.defs))
        elif d == '.out_pins':
            ln.set('out_base', _int(args[0], self.defs))
            ln.set('out_count', _int(args[1], self.defs))
        elif d == '.set_pins':
            ln.set('set_base', _int(args[0], self.defs))
            ln.set('set_count', _int(args[1], self.defs))
        elif d == '.jmp_pin':
            ln.set('jmp_tap', _int(args[0], self.defs))
        elif d == '.sync_pin':
            ln.set('sync_tap', _int(args[0], self.defs))
            ln.set('sync_edge', isa.SYNC_EDGE[args[1] if len(args) > 1 else 'both'])
        elif d == '.tap':
            ln.set(f'tap{_int(args[0], self.defs)}', isa.src_index(args[1]))
        elif d == '.pad':
            # .pad uio3 <lane pin> [pp|od|os|inv]
            pad = isa.pad_index(args[0])
            if pad == 7:
                raise AsmError('uo7 is the host-port MISO and cannot be routed')
            pin = _int(args[1], self.defs)
            mode = isa.PAD_MODE[args[2]] if len(args) > 2 else 0
            if pad in self.pads:
                raise AsmError(f'pad {args[0]} routed twice')
            self.pads[pad] = (1 + ln.index) | (pin << 3) | (mode << 6)
        elif d in ('.out_shift', '.in_shift'):
            kind = 'out' if d == '.out_shift' else 'in'
            direction = args[0].lower()
            if direction not in ('left', 'right'):
                raise AsmError('shift direction is left or right')
            ln.set(f'{kind}_right', int(direction == 'right'))
            auto = 'auto' in args[1:]
            nums = [a for a in args[1:] if a != 'auto']
            ln.set('autopull' if kind == 'out' else 'autopush', int(auto))
            if nums:
                t = _int(nums[0], self.defs)
                if not 1 <= t <= 32:
                    raise AsmError('threshold is 1..32')
                ln.set('pull_thresh' if kind == 'out' else 'push_thresh', t % 32)
        elif d == '.tick':
            hz = float(args[0])
            bank = int(args[2]) if len(args) > 2 and args[1] == 'bank' else 0
            inc = round(hz / self.clock_hz * (1 << 24))
            if not 0 < inc < (1 << 24):
                raise AsmError(f'tick rate {hz} Hz is not reachable from a {self.clock_hz} Hz clock')
            actual = inc * self.clock_hz / (1 << 24)
            ln.set(f'inc{bank}', inc)
            ln.notes.append(f'tick bank {bank}: {hz:g} Hz requested, {actual:.3f} Hz actual '
                            f'({(actual - hz) / hz * 1e6:+.1f} ppm)')
        elif d == '.sample':
            bank = int(args[2]) if len(args) > 2 and args[1] == 'bank' else 0
            ln.set(f'sp{bank}', _frac256(args[0]))
        elif d == '.preset':
            ln.set('hs_preset', _frac256(args[0]))
        elif d == '.sjw':
            ln.set('sjw', _frac256(args[0]))
        elif d == '.window':
            ln.set('window', _frac256(args[0]))
        elif d == '.encoder':
            ln.set('tx_code', isa.TX_CODE[args[0]])
            self._chain_opts(ln, args[1:])
        elif d == '.decoder':
            ln.set('rx_en', 1)
            if args[0] not in ('nrz', 'nrzi', 'neural'):
                raise AsmError('decoder is nrz, nrzi or neural (Manchester RX = nrz sampled at 3/4 bit)')
            ln.set('rx_nrzi', int(args[0] == 'nrzi'))
            ln.set('nn_en', int(args[0] == 'neural'))
            self._chain_opts(ln, args[1:])
        elif d == '.neuron':
            # .neuron N w0 .. w15: one weight for each 1/16 of a bit (written by tle.train)
            k = _int(args[0], self.defs)
            w = [_int(a, self.defs) for a in args[1:]]
            if not 0 <= k < isa.N_NEURONS or len(w) != 16 or any(not -7 <= v <= 7 for v in w):
                raise AsmError(f'.neuron takes an index 0..{isa.N_NEURONS - 1} and 16 weights of -7..7')
            ln.weights[k] = w
        elif d == '.table':
            ln.table = _int(args[0], self.defs)
            if not 0 <= ln.table < (1 << 64):
                raise AsmError('.table takes one 64-bit number')
        elif d == '.repair':
            # .repair <doubt threshold> [pair]
            if ln.index != isa.FIX_LANE:
                raise AsmError(f'only lane {isa.FIX_LANE} can repair frames')
            t = _int(args[0], self.defs)
            if not 1 <= t <= 63:
                raise AsmError('the doubt threshold is 1..63')
            ln.set('fix_thr', t)
            ln.set('fix_pair', int('pair' in args[1:]))
        elif d == '.stuff':
            n = _int(args[0], self.defs)
            if not 1 <= n <= 7:
                raise AsmError('stuff run length is 1..7')
            ln.set('stuff_n', n)
            ln.set('stuff_identical', int(len(args) > 1 and args[1] == 'identical'))
        elif d == '.readback':
            ln.set('rbk_en', 1)
        elif d == '.crc':
            kv = dict(a.split('=', 1) for a in args)
            w = _int(kv.get('width', '16'), self.defs)
            ln.set('crc_width', w % 32)
            ln.set('crc_poly', _int(kv['poly'], self.defs))
            ln.set('crc_init_ones', int(kv.get('init', 'zeros') == 'ones'))
            ln.set('crc_xor_ones', int(kv.get('xorout', 'zeros') == 'ones'))
            ln.set('crc_res', _int(kv.get('residue', '0'), self.defs))
            ln.set('crc_src_rx', int(kv.get('src', 'tx') == 'rx'))
        elif d == '.match':
            m = _int(args[0], self.defs)
            ln.set(f'match{m}', _int(args[1], self.defs))
            ln.set(f'mask{m}', _int(args[2], self.defs) if len(args) > 2 else 0xFFFF)
        elif d == '.wrap_target':
            ln.wrap_target = len(ln.instrs)
        elif d == '.wrap':
            ln.wrap = len(ln.instrs) - 1
        else:
            raise AsmError(f'unknown directive {d}')

    def _chain_opts(self, ln, opts):
        i = 0
        while i < len(opts):
            o = opts[i]
            if o == 'pin':
                ln.set('enc_pin', _int(opts[i + 1], self.defs))
                i += 1
            elif o == 'diff':
                ln.set('diff', 1)
            elif o == 'invert':
                ln.set('invert', 1)
            elif o == 'toggle_on_1':
                ln.set('nrzi_one_toggles', 1)
            elif o == 'toggle_on_0':
                ln.set('nrzi_one_toggles', 0)
            elif o == 'man_pol':
                ln.set('man_pol', 1)
            else:
                raise AsmError(f'unknown chain option {o}')
            i += 1

    # ------------------------------------------------------------------ encode
    def _encode(self, ln, lineno, text):
        # modifiers: side N, [N] delay, @b/@s/@m
        tick = 0
        m = re.search(r'@([bsm])\b', text)
        if m:
            tick = isa.TICK[m.group(1)]
            text = text[:m.start()] + text[m.end():]
        delay = 0
        m = re.search(r'\[\s*([^\]]+)\]', text)
        if m:
            delay = _int(m.group(1), self.defs)
            text = text[:m.start()] + text[m.end():]
        side = None
        m = re.search(r'\bside\s+(\S+)', text)
        if m:
            side = _int(m.group(1), self.defs)
            text = text[:m.start()] + text[m.end():]
        text = text.strip()
        mn, _, rest = text.partition(' ')
        mn = mn.lower()
        args = [a.strip() for a in rest.split(',')] if rest.strip() else []

        # side-set / delay field
        sc, opt = ln.side_count, ln.side_opt
        nb = sc - (1 if opt else 0)
        dbits = 5 - sc
        if delay >= (1 << dbits):
            raise AsmError(f'delay {delay} does not fit in {dbits} bits')
        sd = delay
        if side is not None:
            if nb == 0:
                raise AsmError('side value given but .side_set is 0')
            if side >= (1 << nb):
                raise AsmError(f'side value {side} does not fit in {nb} bits')
            if opt:
                sd |= (1 << 4) | (side << (4 - nb))
            else:
                sd |= side << (5 - sc)
        elif sc and not opt:
            raise AsmError('side value required (side-set is not optional)')

        def label(tok):
            if tok in ln.labels:
                return ln.labels[tok]
            return _int(tok, self.defs)

        def cnt(tok):
            v = _int(tok, self.defs)
            if not 1 <= v <= 32:
                raise AsmError('bit count is 1..32')
            return v % 32

        OP = isa.OP
        if mn == 'nop':
            op, a = OP['MOV'], (isa.MOV_DST['y'] << 5) | isa.MOV_SRC['y']
        elif mn == 'jmp':
            if len(args) == 1:
                cond, tgt = '', args[0]
            else:
                cond, tgt = args[0], args[1]
            if cond not in isa.JMP_COND:
                raise AsmError(f'unknown jmp condition {cond}')
            op, a = OP['JMP'], (isa.JMP_COND[cond] << 5) | label(tgt)
        elif mn == 'wait':
            toks = rest.split()
            if len(toks) != 3:
                raise AsmError('wait <pol> <pin|gpio|evt|edge> <index>')
            pol = _int(toks[0], self.defs)
            src = isa.WAIT_SRC[toks[1]]
            idx = isa.src_index(toks[2]) if toks[1] == 'gpio' else _int(toks[2], self.defs)
            op, a = OP['WAIT'], (pol << 7) | (src << 5) | idx
        elif mn == 'in':
            src = isa.IN_SRC[args[0]]
            n = cnt(args[1]) if len(args) > 1 else 1
            if args[0] == 'dec' and n != 1:
                raise AsmError('in dec takes exactly 1 bit')
            op, a = OP['IN'], (src << 5) | n
        elif mn == 'out':
            dst = isa.OUT_DST[args[0]]
            n = cnt(args[1]) if len(args) > 1 else 1
            if args[0] == 'enc' and n != 1:
                raise AsmError('out enc takes exactly 1 bit')
            op, a = OP['OUT'], (dst << 5) | n
        elif mn in ('push', 'pull'):
            toks = rest.split()
            cond = int(('iffull' if mn == 'push' else 'ifempty') in toks)
            block = int('noblock' not in toks)
            op, a = OP['PUSHPULL'], (int(mn == 'pull') << 7) | (cond << 6) | (block << 5)
        elif mn == 'mov':
            dst = isa.MOV_DST[args[0]]
            src = args[1]
            mop = 0
            if src.startswith('::'):
                mop, src = 2, src[2:]
            elif src.startswith('!') or src.startswith('~'):
                mop, src = 1, src[1:]
            if src.strip() == 'fix':
                op, a = OP['MOV'], (dst << 5) | (isa.MOV_OP_FIX << 3)
            else:
                op, a = OP['MOV'], (dst << 5) | (mop << 3) | isa.MOV_SRC[src.strip()]
        elif mn == 'set':
            dst = isa.SET_DST[args[0]]
            imm = _int(args[1], self.defs)
            if not 0 <= imm < 256:
                raise AsmError('set immediate is 0..255')
            op, a = OP['SET'], (dst << 8) | imm
        elif mn == 'evt':
            toks = rest.split()
            op, a = OP['EVT'], (isa.EVT_OP[toks[0]] << 3) | _int(toks[1], self.defs)
        elif mn == 'sync':
            op, a = OP['SYNC'], isa.SYNC_MODE[rest.strip()]
        elif mn == 'crc':
            op, a = OP['CRC'], isa.CRC_OP[rest.strip()]
        elif mn == 'cmp':
            op, a = OP['CMP'], _int(rest, self.defs)
        elif mn == 'add':
            dst = {'x': 0, 'y': 1}[args[0]]
            imm = _int(args[1], self.defs)
            if not -128 <= imm <= 127:
                raise AsmError('add immediate is -128..127')
            op, a = OP['ADD'], (dst << 8) | (imm & 0xFF)
        elif mn == 'cfg':
            op, a = OP['CFG'], _int(rest, self.defs) & 1
        else:
            raise AsmError(f'unknown instruction {mn}')
        return isa.encode(op, tick, sd, a)

    # ------------------------------------------------------------------ output
    def assemble(self):
        image = dict(lanes={}, writes=[], start_mask=0, clock_hz=self.clock_hz)
        writes = [(isa.G_CTRL, 0)]
        for ln in self.lanes:
            if len(ln.instrs) > isa.IMEM_DEPTH:
                raise AsmError(f'lane {ln.index}: {len(ln.instrs)} instructions, max {isa.IMEM_DEPTH}')
            words = []
            for lineno, text in ln.instrs:
                try:
                    words.append(self._encode(ln, lineno, text))
                except (AsmError, KeyError, IndexError, ValueError) as e:
                    raise AsmError(f'line {lineno}: {e}\n    {text}') from None
            ln.set('wrap_bottom', ln.wrap_target or 0)
            ln.set('wrap_top', ln.wrap if ln.wrap is not None else isa.IMEM_DEPTH - 1)
            regs = isa.pack_fields(ln.fields)
            for off in isa.CONFIG_REGS:
                writes.append((isa.lane_addr(ln.index, off), regs.get(off, 0)))
            for i, w in enumerate(words):
                writes.append((isa.imem_addr(ln.index, i), w))
            if ln.fields.get('nn_en'):
                if ln.table is None or not ln.weights:
                    raise AsmError(f'lane {ln.index}: .decoder neural needs .neuron and .table lines')
                neurons = [ln.weights.get(k, [0] * 16) for k in range(isa.N_NEURONS)]
                wm = isa.pack_weights(neurons, [(ln.table >> i) & 1 for i in range(64)])
                for i, w in enumerate(wm):
                    writes.append((isa.wmem_addr(ln.index, i), w))
            elif ln.weights or ln.table is not None:
                raise AsmError(f'lane {ln.index}: .neuron and .table need .decoder neural')
            image['lanes'][ln.index] = dict(name=ln.name, words=words, fields=ln.fields,
                                            labels=ln.labels, notes=ln.notes)
            image['start_mask'] |= 1 << ln.index
        pad_words = [0, 0, 0, 0]
        for p, c in self.pads.items():
            pad_words[p // 4] |= c << (8 * (p % 4))
        for i, w in enumerate(pad_words):
            writes.append((isa.G_PADCFG + i, w))
        writes.append((isa.G_FILT, self.filt_en | (self.filt_n << 16)))
        image['writes'] = writes
        image['start'] = (isa.G_CTRL, image['start_mask'] | (image['start_mask'] << 4))
        return image


def assemble_text(text, fname='<src>', clock_hz=CLOCK_HZ_DEFAULT):
    return Assembler(clock_hz).parse(text, fname).assemble()


def assemble_file(path, clock_hz=CLOCK_HZ_DEFAULT):
    with open(path) as fh:
        return assemble_text(fh.read(), path, clock_hz)


def disassemble(word):
    op, tick, sd, a = isa.fields(word)
    name = isa.OP_NAMES.get(op, f'op{op}')
    t = {0: '', 1: ' @b', 2: ' @s', 3: ' @m'}[tick]
    return f'{name.lower()} 0x{a:04x} sd={sd}{t}'


def c_header(image, name):
    lines = [f'// Generated by tle.asm. Load with tle_load(&{name}_image).',
             '#include <stdint.h>', '',
             f'static const uint32_t {name}_writes[][2] = {{']
    for addr, data in image['writes']:
        lines.append(f'    {{0x{addr:04x}, 0x{data:08x}}},')
    lines.append('};')
    s_addr, s_data = image['start']
    lines.append(f'#define {name.upper()}_START_ADDR 0x{s_addr:04x}')
    lines.append(f'#define {name.upper()}_START_DATA 0x{s_data:08x}')
    return '\n'.join(lines) + '\n'


def main(argv=None):
    ap = argparse.ArgumentParser(description='TLE assembler')
    ap.add_argument('src')
    ap.add_argument('-o', '--out', help='JSON load image')
    ap.add_argument('--c', help='C header with the register writes')
    ap.add_argument('--clock', type=float, default=CLOCK_HZ_DEFAULT)
    ap.add_argument('-l', '--listing', action='store_true')
    args = ap.parse_args(argv)
    try:
        image = assemble_file(args.src, args.clock)
    except AsmError as e:
        print(f'error: {e}', file=sys.stderr)
        return 1
    if args.listing or not (args.out or args.c):
        for idx, ln in sorted(image['lanes'].items()):
            print(f'lane {idx} ({ln["name"]}): {len(ln["words"])} instructions')
            for n in ln['notes']:
                print(f'  {n}')
            inv = {v: k for k, v in ln['labels'].items()}
            for i, w in enumerate(ln['words']):
                lbl = f'{inv[i]}:' if i in inv else ''
                print(f'  {i:2d} {w:06x}  {lbl:10s} {disassemble(w)}')
    if args.out:
        with open(args.out, 'w') as fh:
            json.dump(image, fh, indent=1)
    if args.c:
        name = re.sub(r'\W', '_', args.c.rsplit('/', 1)[-1].rsplit('.', 1)[0])
        with open(args.c, 'w') as fh:
            fh.write(c_header(image, name))
    return 0


if __name__ == '__main__':
    sys.exit(main())
