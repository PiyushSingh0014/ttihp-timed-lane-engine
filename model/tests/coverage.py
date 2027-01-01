"""Functional coverage of the lane engine, measured on the golden model.

The lockstep tests prove that the RTL matches the model on every pad on every cycle, so what
the model does under a stimulus is what the RTL does. This module records which behaviours a
stimulus actually exercised: every instruction form, every stall reason, every coding-chain
and NCO/DPLL event, FIFO corner cases. It wraps Lane.cycle without changing the model.

    with Coverage() as cov:
        ... run any scenario on an Engine ...
    cov.report()      # markdown table: bins hit / total, and the holes

Used by test_coverage.py (minimum coverage of the random lockstep stimulus) and by
coverage_report.py (writes docs/coverage.md).
"""

from collections import Counter

from tle import isa
from tle.model import Lane

OPS = {v: k for k, v in isa.OP.items()}
JMP_CONDS = ['always', '!x', 'x--', '!y', 'y--', 'x!=y', 'pin', '!osre', 'match', 'mismatch',
             'crc_ok', 'stuff_err', 'edge', '!txe', '!pin', 'fixed']
WAIT_SRC = ['pin', 'gpio', 'evt', 'edge']
IN_SRC = ['pins', 'x', 'y', 'null', 'dec', 'time', 'isr', 'osr']
OUT_DST = ['pins', 'pindirs', 'x', 'y', 'null', 'enc', 'pc', 'isr']
MOV_SRC = ['pins', 'x', 'y', 'null', 'time', 'crc', 'isr', 'osr']
MOV_OP = ['none', 'invert', 'reverse', 'fix']
MOV_DST = ['pins', 'pindirs', 'x', 'y', 'osr', 'isr', 'pc', 'crc']
SET_DST = ['pins', 'pindirs', 'x', 'y', 'sym']
EVT_OP = ['set', 'clr', 'wait-clr', 'wait-low']
SYNC_MODE = ['hard', 'arm', 'soft', 'off', 'clrf', 'chain', 'nostuff', 'stuff']
CRC_OP = ['init', 'stop', 'run', 'fix']


def all_bins():
    """Every bin, grouped: {group: [bin, ...]}. A bin is a short string."""
    g = {}
    g['opcode'] = [OPS[o] for o in sorted(OPS)] + ['reserved (nop)']
    g['jmp'] = [f'{c} taken' for c in JMP_CONDS] + [f'{c} not taken' for c in JMP_CONDS[1:]]
    g['wait'] = [f'{s} done' for s in WAIT_SRC] + [f'{s} stall' for s in WAIT_SRC]
    g['in'] = [f'in {s}' for s in IN_SRC] + ['stall: no decoded bit', 'stall: RX FIFO full',
                                            'autopush']
    g['out'] = [f'out {d}' for d in OUT_DST] + ['stall: TX FIFO empty', 'stall: chain busy',
                                               'autopull refill']
    g['push/pull'] = ['push', 'push iffull skip', 'push full block', 'push full drop',
                      'pull', 'pull ifempty skip', 'pull empty block', 'pull empty x']
    g['mov'] = ([f'mov src {s}' for s in MOV_SRC] + [f'mov op {o}' for o in MOV_OP]
                + [f'mov dst {d}' for d in MOV_DST])
    g['set'] = [f'set {d}' for d in SET_DST] + ['set sym stall']
    g['evt'] = [f'evt {o} done' for o in EVT_OP] + ['evt wait-clr stall', 'evt wait-low stall']
    g['sync/crc/cmp/add/cfg'] = ([f'sync {m}' for m in SYNC_MODE] + [f'crc {o}' for o in CRC_OP]
                                 + ['cmp 0 match', 'cmp 0 no match', 'cmp 1 match',
                                    'cmp 1 no match', 'add x +', 'add x -', 'add y +',
                                    'add y -', 'cfg bank 0', 'cfg bank 1'])
    g['issue'] = ['tick none', 'tick @b', 'tick @s', 'tick @m', 'waited for tick',
                  'delay > 0', 'side-set', 'side-set optional off', 'wrap']
    g['tx chain'] = ['nrz bit', 'nrzi bit', 'manchester bit', 'manchester 2nd half',
                     'raw symbol', 'stuff bit (ones)', 'stuff bit (identical)',
                     'differential pair', 'inverted output', 'crc step (tx)']
    g['rx chain'] = ['nrz bit', 'nrzi bit', 'inverted input', 'stuff bit dropped',
                     'stuff error flagged', 'readback mismatch', 'crc step (rx)',
                     'crc_ok seen']
    g['nco/dpll'] = ['tick_b', 'tick_s', 'tick_m', 'bank 1 in use', 'hard sync (instr)',
                     'hard sync (armed edge)', 'soft: phase pulled back', 'soft: phase pushed on',
                     'soft: clamped to sjw', 'soft: edge outside window', 'edge timestamp']
    g['trained decoder'] = ['decoded 0', 'decoded 1', 'sum at its limit', 'bit dropped by a hard sync',
                            'one step per clock', 'one step per 1/64 bit']
    g['frame repair'] = ['bit stored', 'less certain bit replaces one', 'bit not uncertain enough',
                         'error also hits the next bit', 'stuff bit ends the pair',
                         'bit after number 126', 'CRC already right', 'repaired: 1 bit',
                         'repaired: 2 bits', 'repaired: 3 or 4 bits', 'no repair exists',
                         'CRC wider than 16 bits', 'search while the program goes on']
    g['fifo'] = ['tx fifo full', 'tx fifo empty pop attempt', 'rx fifo full', 'rx push']
    return g


class Coverage:
    def __init__(self):
        self.hits = Counter()
        self._orig = None

    def __enter__(self):
        self._orig = Lane.cycle
        orig, cov = self._orig, self

        def cycle(lane, S, evt, timebase):
            cur = lane.snapshot()
            x = lane.fix
            cur['fix'] = (x.busy, x.found, x.run, x.n, max(x.d), any(x.pend), any(x.two))
            txl, rxl = len(lane.txf), len(lane.rxf)
            eff = orig(lane, S, evt, timebase)
            cov.sample(lane, cur, lane.snapshot(), S, evt, eff, txl, rxl)
            return eff

        Lane.cycle = cycle
        return self

    def __exit__(self, *exc):
        Lane.cycle = self._orig

    def hit(self, group, name):
        self.hits[(group, name)] += 1

    # ------------------------------------------------------------------ sampling
    def sample(self, ln, cur, nxt, S, evt, eff, txl, rxl):
        f = ln.f
        h = self.hit
        self._tx_bit = self._sym = self._crc_write = self._hard = False
        tapv = 0
        for i in range(isa.N_TAPS):
            tapv |= ((S >> f(f'tap{i}')) & 1) << i
        st, sp = f('sync_tap'), cur['tap_prev']
        sv, sw = (tapv >> st) & 1, (sp >> st) & 1
        se = f('sync_edge')
        qual = bool((sv and not sw and se & 1) or (sw and not sv and se & 2))

        # ---------------- instruction issue ----------------
        if cur['delay'] == 0:
            word = ln.imem[cur['pc']]
            op, tick, sd, a = isa.fields(word)
            tick_ok = (cur['armed'] or tick == 0 or (tick == 1 and cur['tick_b'])
                       or (tick == 2 and cur['tick_s']) or (tick == 3 and cur['tick_m']))
            if tick_ok:
                done = nxt['armed'] == 0
                self._instr(ln, cur, nxt, eff, op, tick, sd, a, done, txl, rxl, evt)
            elif tick:
                h('issue', 'waited for tick')

        # ---------------- TX chain ----------------
        stuff_n, ident = f('stuff_n'), f('stuff_identical')
        if cur['tick_b']:
            stuffed = bool(stuff_n) and cur['stuff_on'] and cur['tx_run'] == stuff_n
            if stuffed:
                h('tx chain', 'stuff bit (identical)' if ident else 'stuff bit (ones)')
            if self._tx_bit and not stuffed:
                code = f('tx_code')
                h('tx chain', ['nrz bit', 'nrzi bit', 'manchester bit', 'nrz bit'][code])
                if f('diff'):
                    h('tx chain', 'differential pair')
                if f('invert'):
                    h('tx chain', 'inverted output')
                if cur['crc_run'] and not f('crc_src_rx') and not self._crc_write:
                    h('tx chain', 'crc step (tx)')
            if self._sym and not stuffed:
                h('tx chain', 'raw symbol')
        elif cur['tick_m'] and cur['man_pending']:
            h('tx chain', 'manchester 2nd half')

        # ---------------- RX chain ----------------
        nn = f('nn_en')
        rx_stuffed = False
        if cur['tick_s'] and f('rx_en') and f('rbk_en') and sv != ((cur['lout'] >> f('enc_pin')) & 1):
            h('rx chain', 'readback mismatch')
        if (cur['nn_v'] if nn else cur['tick_s']) and f('rx_en'):
            if nn:
                h('trained decoder', f"decoded {(ln.table >> (cur['nn_h'] | (cur['nn_hp'] << 3))) & 1}")
            elif f('invert'):
                h('rx chain', 'inverted input')
            if stuff_n and cur['stuff_on'] and cur['rx_run'] == stuff_n:
                h('rx chain', 'stuff bit dropped')
                rx_stuffed = True
                if nxt['stuff_err'] and not cur['stuff_err']:
                    h('rx chain', 'stuff error flagged')
            else:
                if not nn:
                    h('rx chain', 'nrzi bit' if f('rx_nrzi') else 'nrz bit')
                if cur['crc_run'] and f('crc_src_rx') and not self._crc_write:
                    h('rx chain', 'crc step (rx)')
                    self._repair_bit(ln, cur)

        # ---------------- trained decoder, frame repair ----------------
        if nn and cur['acc0'] != nxt['acc0']:
            if abs(nxt['acc0']) == isa.ACC_MAX:
                h('trained decoder', 'sum at its limit')
            slow = max(f('inc0'), 1) < 1 << 18
            h('trained decoder', 'one step per 1/64 bit' if slow else 'one step per clock')
        if nn and cur['tick_b'] and not nxt['nn_v']:
            h('trained decoder', 'bit dropped by a hard sync')
        x = ln.fix
        busy, found, _, _, _, pend, two = cur['fix']
        if rx_stuffed and pend and not any(x.pend):
            h('frame repair', 'stuff bit ends the pair')
        if any(x.two) and not two:
            h('frame repair', 'error also hits the next bit')
        if busy and cur['delay'] == 0:
            h('frame repair', 'search while the program goes on')
        if busy and not x.busy:
            k = bin(x.sel).count('1')
            h('frame repair', 'no repair exists' if not x.found else
              ['', 'repaired: 1 bit', 'repaired: 2 bits'][k] if k < 3 else 'repaired: 3 or 4 bits')

        # ---------------- NCO / DPLL ----------------
        for t in ('tick_b', 'tick_s', 'tick_m'):
            if cur[t]:
                h('nco/dpll', t)
        if cur['bank']:
            h('nco/dpll', 'bank 1 in use')
        if qual:
            h('nco/dpll', 'edge timestamp')
            if cur['hs_armed']:
                h('nco/dpll', 'hard sync (armed edge)')
            elif cur['soft_en'] and not self._hard:
                e = cur['phase'] >> 16
                e = e - 256 if e >= 128 else e
                if abs(e) > f('window'):
                    h('nco/dpll', 'soft: edge outside window')
                elif e:
                    h('nco/dpll', 'soft: phase pulled back' if e > 0 else 'soft: phase pushed on')
                    if abs(e) > f('sjw'):
                        h('nco/dpll', 'soft: clamped to sjw')

        # ---------------- FIFOs ----------------
        if txl == isa.FIFO_DEPTH:
            h('fifo', 'tx fifo full')
        if rxl == isa.FIFO_DEPTH:
            h('fifo', 'rx fifo full')
        if eff['rxf_push'] is not None:
            h('fifo', 'rx push')

    def _repair_bit(self, ln, cur):
        busy, _, run, n, worst, _, _ = cur['fix']
        if not ln.fix.built or not run or busy:
            return
        h = self.hit
        if (ln.f('crc_width') or 32) > 16:
            return
        if n > isa.FIX_MAX_POS:
            h('frame repair', 'bit after number 126')
        elif cur['doubt'] < ln.f('fix_thr') and cur['doubt'] < worst:
            h('frame repair', 'bit stored' if worst == 63 else 'less certain bit replaces one')
        else:
            h('frame repair', 'bit not uncertain enough')

    def _instr(self, ln, cur, nxt, eff, op, tick, sd, a, done, txl, rxl, evt):
        f, h = ln.f, self.hit
        name = OPS.get(op, 'reserved (nop)')
        sc = min(f('side_count'), 5)
        if done:
            h('opcode', name)
            h('issue', ['tick none', 'tick @b', 'tick @s', 'tick @m'][tick])
            if sc:
                dly = sd & ((1 << (5 - sc)) - 1)
                if f('side_opt') and not (sd >> 4) & 1:
                    h('issue', 'side-set optional off')
                else:
                    h('issue', 'side-set')
            else:
                dly = sd
            if dly:
                h('issue', 'delay > 0')
            if cur['pc'] == f('wrap_top') and nxt['pc'] == f('wrap_bottom') != (cur['pc'] + 1) & 31:
                h('issue', 'wrap')
        pull_thr = f('pull_thresh') or 32
        push_thr = f('push_thresh') or 32

        if name == 'JMP':
            cond, target = (a >> 5) & 0xF, a & 0x1F
            fall = f('wrap_bottom') if cur['pc'] == f('wrap_top') else (cur['pc'] + 1) & 31
            if done and target != fall:
                if nxt['pc'] == target:
                    h('jmp', f'{JMP_CONDS[cond]} taken')
                elif cond:
                    h('jmp', f'{JMP_CONDS[cond]} not taken')
            if done and cond == 10 and nxt['pc'] == target and target != fall:
                h('rx chain', 'crc_ok seen')
        elif name == 'WAIT':
            src = (a >> 5) & 3
            h('wait', f'{WAIT_SRC[src]} {"done" if done else "stall"}')
        elif name == 'IN':
            src = (a >> 5) & 7
            if done:
                h('in', f'in {IN_SRC[src]}')
                if eff['rxf_push'] is not None:
                    h('in', 'autopush')
            elif src == isa.IN_SRC['dec'] and not cur['rx_v']:
                h('in', 'stall: no decoded bit')
            else:
                h('in', 'stall: RX FIFO full')
        elif name == 'OUT':
            dst = (a >> 5) & 7
            refill = f('autopull') and cur['osr_cnt'] >= pull_thr
            if done:
                h('out', f'out {OUT_DST[dst]}')
                if refill:
                    h('out', 'autopull refill')
                if dst == isa.OUT_DST['enc']:
                    self._tx_bit = True
            elif refill and txl == 0:
                h('out', 'stall: TX FIFO empty')
                h('fifo', 'tx fifo empty pop attempt')
            else:
                h('out', 'stall: chain busy')
        elif name == 'PUSHPULL':
            is_pull, cond, block = (a >> 7) & 1, (a >> 6) & 1, (a >> 5) & 1
            if not is_pull:
                if cond and cur['isr_cnt'] < push_thr:
                    h('push/pull', 'push iffull skip')
                elif rxl >= isa.FIFO_DEPTH:
                    h('push/pull', 'push full block' if block else 'push full drop')
                elif done:
                    h('push/pull', 'push')
            else:
                if cond and cur['osr_cnt'] < pull_thr:
                    h('push/pull', 'pull ifempty skip')
                elif txl == 0:
                    h('push/pull', 'pull empty block' if block else 'pull empty x')
                    if block:
                        h('fifo', 'tx fifo empty pop attempt')
                elif done:
                    h('push/pull', 'pull')
        elif name == 'MOV' and done:
            dst, mop, src = (a >> 5) & 7, (a >> 3) & 3, a & 7
            h('mov', f'mov src {MOV_SRC[src]}')
            h('mov', f'mov op {MOV_OP[mop]}')
            h('mov', f'mov dst {MOV_DST[dst]}')
            if dst == 7:
                self._crc_write = True
        elif name == 'SET':
            dst = (a >> 8) & 7
            if dst < 5 and done:
                h('set', f'set {SET_DST[dst]}')
                if dst == 4:
                    self._sym = True
            elif dst == 4:
                h('set', 'set sym stall')
        elif name == 'EVT':
            eop = (a >> 3) & 3
            if done:
                h('evt', f'evt {EVT_OP[eop]} done')
            else:
                h('evt', f'evt {EVT_OP[eop]} stall')
        elif done and name == 'SYNC':
            mode = a & 7
            h('sync/crc/cmp/add/cfg', f'sync {SYNC_MODE[mode]}')
            if mode == 0:
                self._hard = True
                h('nco/dpll', 'hard sync (instr)')
        elif done and name == 'CRC':
            h('sync/crc/cmp/add/cfg', f'crc {CRC_OP[a & 3]}')
            if a & 3 == 3 and ln.fix.built:
                if (ln.f('crc_width') or 32) > 16:
                    h('frame repair', 'CRC wider than 16 bits')
                elif ln.fix.found and not ln.fix.sel:
                    h('frame repair', 'CRC already right')
            self._crc_write = (a & 3) == 0
        elif done and name == 'CMP':
            h('sync/crc/cmp/add/cfg', f'cmp {a & 1} {"match" if nxt["match"] else "no match"}')
        elif done and name == 'ADD':
            neg = (a >> 7) & 1
            h('sync/crc/cmp/add/cfg', f'add {"y" if (a >> 8) & 1 else "x"} {"-" if neg else "+"}')
        elif done and name == 'CFG':
            h('sync/crc/cmp/add/cfg', f'cfg bank {a & 1}')

    _tx_bit = _sym = _crc_write = _hard = False

    # ------------------------------------------------------------------ results
    def summary(self):
        """{group: (hit, total, [missing bins])}"""
        out = {}
        for grp, bins in all_bins().items():
            miss = [b for b in bins if not self.hits[(grp, b)]]
            out[grp] = (len(bins) - len(miss), len(bins), miss)
        return out

    def total(self):
        s = self.summary()
        return sum(v[0] for v in s.values()), sum(v[1] for v in s.values())
