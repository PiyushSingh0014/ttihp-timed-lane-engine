"""Cycle-accurate golden model of the Timed-Lane Engine (TLE) v1.

The model is the executable specification: docs/isa.md describes it in prose, and the
RTL must match it pin-for-pin, cycle-for-cycle (see model/tests/test_lockstep.py).

Contract: `Engine.step(ui_in, uio_in)` advances one clock and returns the pad values
that were visible *during* that cycle: (uo_out, uio_out, uio_oe). Every register in the
model corresponds to a register in the RTL; combinational values are recomputed each
cycle from the registered state, exactly like the hardware.
"""

from . import isa
from .isa import FIELDS

M32 = 0xFFFFFFFF
M24 = 0xFFFFFF


def mask(n):
    return (1 << n) - 1


def bitrev32(v):
    return int(f'{v & M32:032b}'[::-1], 2)


def write_bits(word, base, count, val):
    for i in range(count):
        p = base + i
        if p < 8:
            word = (word & ~(1 << p)) | (((val >> i) & 1) << p)
    return word


# Implemented bits of each lane configuration register (writes are masked to these).
CFG_MASK = {}
for _name, (_reg, _lsb, _w) in FIELDS.items():
    CFG_MASK[_reg] = CFG_MASK.get(_reg, 0) | (mask(_w) << _lsb)


class Lane:
    STATE = ('pc', 'delay', 'armed', 'x', 'y', 'isr', 'isr_cnt', 'osr', 'osr_cnt',
             'lout', 'loe', 'tap_prev', 'phase', 'tick_b', 'tick_s', 'tick_m', 'hs_armed',
             'soft_en', 'mismatch', 'stuff_err', 'edge', 'match', 'crc', 'crc_run', 'bank',
             'tstamp', 'stuff_on', 'tx_run', 'tx_last', 'tx_level', 'man_pending',
             'rx_bit', 'rx_v', 'rx_run', 'rx_last', 'rx_prev', 'sub_tick',
             'acc0', 'acc1', 'acc2', 'nn_h', 'nn_hp', 'nn_v', 'doubt')

    def __init__(self, idx):
        self.idx = idx
        self.cfg = {r: 0 for r in isa.CONFIG_REGS}
        self.imem = [0] * isa.IMEM_DEPTH
        self.set_wmem([0] * isa.WMEM_WORDS)
        self.restart()

    def restart(self):
        for s in self.STATE:
            setattr(self, s, 0)
        self.osr_cnt = 32
        self.stuff_on = 1
        self.txf = []
        self.rxf = []
        self.fix = Repair(self.idx == isa.FIX_LANE)

    def set_wmem(self, words):
        self.wmem = list(words)
        self._decode_wmem()

    def _decode_wmem(self):
        w = self.wmem
        sx = lambda v: v - 16 if v & 8 else v
        self.weights = [[sx((w[2 * n + (s >> 3)] >> (4 * (s & 7))) & 0xF) for s in range(16)]
                        for n in range(isa.N_NEURONS)]
        self.table = w[6] | (w[7] << 32)

    def f(self, name):
        return isa.get_field(self.cfg, name)

    def snapshot(self):
        return {s: getattr(self, s) for s in self.STATE}

    # ------------------------------------------------------------------ one clock
    def cycle(self, S, evt, timebase):
        """Compute this lane's next state from the current registered state.

        S: 32-bit source vector, evt: current event flags, timebase: current 24-bit time.
        Returns a dict of side effects on shared state; lane state is updated in place
        (all reads below use the values captured at the top of the function).
        """
        f = self.f
        cur = self.snapshot()
        n = dict(cur)                      # next state, built from `cur` only
        eff = dict(evt_set=0, evt_clr=0, txf_pop=False, rxf_push=None)

        tapv = 0
        for i in range(isa.N_TAPS):
            tapv |= ((S >> f(f'tap{i}')) & 1) << i
        n['tap_prev'] = tapv
        sync_tap = f('sync_tap')
        sync_v = (tapv >> sync_tap) & 1
        sync_p = (cur['tap_prev'] >> sync_tap) & 1
        se = f('sync_edge')
        qual = bool((sync_v and not sync_p and se & 1) or (sync_p and not sync_v and se & 2))
        if qual:
            n['tstamp'] = timebase

        pull_thr = f('pull_thresh') or 32
        push_thr = f('push_thresh') or 32
        invert = f('invert')
        enc_pin = f('enc_pin')
        stuff_n = f('stuff_n')
        ident = f('stuff_identical')
        width = f('crc_width') or 32
        cmask = mask(width)

        def crc_step(c, b):
            fb = ((c >> (width - 1)) & 1) ^ b
            c = (c << 1) & cmask
            return c ^ (f('crc_poly') & cmask) if fb else c

        # ---------------- instruction (decide; most effects applied later) ----------
        pin_w_instr = []          # (is_dir, base, count, val)
        pin_w_side = []
        out_enc_bit = None        # bit offered to the TX chain this cycle
        in_dec = False            # consumes rx_bit this cycle
        hard_sync = False
        flag_clr = set()
        instr_fx = []             # closures applied after the chain (they override it)

        # TX chain: `out enc` and `set sym` complete at a @b tick with no stuff bit due
        stuff_needed = bool(stuff_n) and cur['stuff_on'] and cur['tx_run'] == stuff_n
        chain_ready = bool(cur['tick_b']) and not stuff_needed
        sym_val = None

        if cur['delay']:
            n['delay'] = cur['delay'] - 1
        else:
            word = self.imem[cur['pc']]
            op, tick, sd, a = isa.fields(word)
            tick_ok = (cur['armed'] or tick == 0 or (tick == 1 and cur['tick_b'])
                       or (tick == 2 and cur['tick_s']) or (tick == 3 and cur['tick_m']))
            if tick_ok:
                n['armed'] = 1
                # side-set / delay split
                sc = min(f('side_count'), 5)
                if sc == 0:
                    side_en, nb, sval, dly = False, 0, 0, sd
                elif f('side_opt'):
                    nb = sc - 1
                    side_en = bool((sd >> 4) & 1)
                    sval = (sd >> (4 - nb)) & mask(nb)
                    dly = sd & mask(5 - sc)
                else:
                    nb = sc
                    side_en = True
                    sval = (sd >> (5 - sc)) & mask(nb)
                    dly = sd & mask(5 - sc)
                if side_en and nb:
                    pin_w_side.append((False, f('side_base'), nb, sval))

                done = True
                jump = None
                if op == isa.OP['JMP']:
                    cond = (a >> 5) & 0xF
                    target = a & 0x1F
                    x, y = cur['x'], cur['y']
                    c = {0: True, 1: x == 0, 2: x != 0, 3: y == 0, 4: y != 0, 5: x != y,
                         6: bool((tapv >> f('jmp_tap')) & 1),
                         7: cur['osr_cnt'] < pull_thr, 8: bool(cur['match']),
                         15: bool(self.fix.found),
                         9: bool(cur['mismatch']), 10: self.crc_ok(cur),
                         11: bool(cur['stuff_err']), 12: bool(cur['edge']),
                         13: len(self.txf) > 0,
                         14: not ((tapv >> f('jmp_tap')) & 1)}.get(cond, False)
                    if cond == 2:
                        n['x'] = (x - 1) & 0xFFFF
                    if cond == 4:
                        n['y'] = (y - 1) & 0xFFFF
                    if cond == 9:
                        flag_clr.add('mismatch')
                    if cond == 11:
                        flag_clr.add('stuff_err')
                    if cond == 12:
                        flag_clr.add('edge')
                    if c:
                        jump = target

                elif op == isa.OP['WAIT']:
                    pol, src, idx = (a >> 7) & 1, (a >> 5) & 3, a & 0x1F
                    if src == 0:
                        v = (tapv >> (idx & 7)) & 1
                        done = v == pol
                    elif src == 1:
                        done = ((S >> idx) & 1) == pol
                    elif src == 2:
                        done = ((evt >> (idx & 7)) & 1) == pol
                    else:
                        now = (tapv >> (idx & 7)) & 1
                        was = (cur['tap_prev'] >> (idx & 7)) & 1
                        done = (now == pol) and (was != pol)

                elif op == isa.OP['IN']:
                    src, cnt = (a >> 5) & 7, (a & 0x1F) or 32
                    if src == isa.IN_SRC['dec']:
                        cnt = 1
                    v = {0: tapv, 1: cur['x'], 2: cur['y'], 3: 0, 4: cur['rx_bit'],
                         5: cur['tstamp'], 6: cur['isr'], 7: cur['osr']}[src]
                    if src == isa.IN_SRC['dec'] and not cur['rx_v']:
                        done = False
                    elif f('autopush') and cur['isr_cnt'] + cnt >= push_thr and len(self.rxf) >= isa.FIFO_DEPTH:
                        done = False
                    else:
                        isr = self._shift_in(cur['isr'], v, cnt, f('in_right'))
                        ic = min(32, cur['isr_cnt'] + cnt)
                        if f('autopush') and ic >= push_thr:
                            eff['rxf_push'] = isr
                            isr, ic = 0, 0
                        n['isr'], n['isr_cnt'] = isr, ic
                        if src == isa.IN_SRC['dec']:
                            in_dec = True

                elif op == isa.OP['OUT']:
                    dst, cnt = (a >> 5) & 7, (a & 0x1F) or 32
                    if dst == isa.OUT_DST['enc']:
                        cnt = 1
                    osr, oc = cur['osr'], cur['osr_cnt']
                    refill = f('autopull') and oc >= pull_thr
                    if refill and not self.txf:
                        done = False
                    elif dst == isa.OUT_DST['enc'] and not chain_ready:
                        done = False
                    else:
                        if refill:
                            osr, oc = self.txf[0], 0
                            eff['txf_pop'] = True
                        if f('out_right'):
                            v = osr & mask(cnt)
                            osr = (osr >> cnt) if cnt < 32 else 0
                        else:
                            v = (osr >> (32 - cnt)) & mask(cnt)
                            osr = (osr << cnt) & M32 if cnt < 32 else 0
                        n['osr'], n['osr_cnt'] = osr, min(32, oc + cnt)
                        if dst == 0:
                            pin_w_instr.append((False, f('out_base'), min(cnt, f('out_count')), v))
                        elif dst == 1:
                            pin_w_instr.append((True, f('out_base'), min(cnt, f('out_count')), v))
                        elif dst == 2:
                            n['x'] = v & 0xFFFF
                        elif dst == 3:
                            n['y'] = v & 0xFFFF
                        elif dst == 5:
                            out_enc_bit = v & 1
                        elif dst == 6:
                            jump = v & 0x1F
                        elif dst == 7:
                            n['isr'], n['isr_cnt'] = v, cnt

                elif op == isa.OP['PUSHPULL']:
                    is_pull, cond, block = (a >> 7) & 1, (a >> 6) & 1, (a >> 5) & 1
                    if not is_pull:
                        if cond and cur['isr_cnt'] < push_thr:
                            pass
                        elif len(self.rxf) >= isa.FIFO_DEPTH:
                            if block:
                                done = False
                            else:
                                n['isr'], n['isr_cnt'] = 0, 0
                        else:
                            eff['rxf_push'] = cur['isr']
                            n['isr'], n['isr_cnt'] = 0, 0
                    else:
                        if cond and cur['osr_cnt'] < pull_thr:
                            pass
                        elif not self.txf:
                            if block:
                                done = False
                            else:
                                n['osr'], n['osr_cnt'] = cur['x'], 0
                        else:
                            eff['txf_pop'] = True
                            n['osr'], n['osr_cnt'] = self.txf[0], 0

                elif op == isa.OP['MOV']:
                    dst, mop, src = (a >> 5) & 7, (a >> 3) & 3, a & 7
                    v = {0: tapv, 1: cur['x'], 2: cur['y'], 3: 0, 4: cur['tstamp'],
                         5: (cur['crc'] ^ (cmask if f('crc_xor_ones') else 0)) & cmask,
                         6: cur['isr'], 7: cur['osr']}[src]
                    if mop == isa.MOV_OP_FIX:
                        v = self.fix.word()
                    elif mop == 1:
                        v = ~v & M32
                    elif mop == 2:
                        v = bitrev32(v)
                    if dst == 0:
                        pin_w_instr.append((False, f('out_base'), f('out_count'), v))
                    elif dst == 1:
                        pin_w_instr.append((True, f('out_base'), f('out_count'), v))
                    elif dst == 2:
                        n['x'] = v & 0xFFFF
                    elif dst == 3:
                        n['y'] = v & 0xFFFF
                    elif dst == 4:
                        n['osr'], n['osr_cnt'] = v, 0
                    elif dst == 5:
                        n['isr'], n['isr_cnt'] = v, 0
                    elif dst == 6:
                        jump = v & 0x1F
                    elif dst == 7:
                        instr_fx.append(('crc', v & cmask))

                elif op == isa.OP['SET']:
                    dst, imm = (a >> 8) & 7, a & 0xFF
                    if dst == 0:
                        pin_w_instr.append((False, f('set_base'), f('set_count'), imm))
                    elif dst == 1:
                        pin_w_instr.append((True, f('set_base'), f('set_count'), imm))
                    elif dst == 2:
                        n['x'] = imm
                    elif dst == 3:
                        n['y'] = imm
                    elif dst == 4:
                        if chain_ready:
                            sym_val = imm
                        else:
                            done = False

                elif op == isa.OP['EVT']:
                    eop, k = (a >> 3) & 3, a & 7
                    if eop == 0:
                        eff['evt_set'] |= 1 << k
                    elif eop == 1:
                        eff['evt_clr'] |= 1 << k
                    elif eop == 2:
                        if (evt >> k) & 1:
                            eff['evt_clr'] |= 1 << k
                        else:
                            done = False
                    else:
                        done = not ((evt >> k) & 1)

                elif op == isa.OP['SYNC']:
                    mode = a & 7
                    if mode == 0:
                        hard_sync = True
                    elif mode == 1:
                        n['hs_armed'] = 1
                    elif mode == 2:
                        n['soft_en'] = 1
                    elif mode == 3:
                        n['soft_en'] = 0
                        n['hs_armed'] = 0
                    elif mode == 4:
                        flag_clr.update(('mismatch', 'stuff_err', 'edge'))
                    elif mode == 5:
                        instr_fx.append(('chain', None))
                    elif mode == 6:
                        n['stuff_on'] = 0
                    elif mode == 7:
                        n['stuff_on'] = 1

                elif op == isa.OP['CRC']:
                    instr_fx.append(('crcop', a & 3))

                elif op == isa.OP['CMP']:
                    m = a & 1
                    val, msk = f(f'match{m}'), f(f'mask{m}')
                    win = (cur['isr'] >> 16) if f('in_right') else (cur['isr'] & 0xFFFF)
                    n['match'] = int(((win ^ val) & msk) == 0)

                elif op == isa.OP['ADD']:
                    imm = a & 0xFF
                    imm = imm - 256 if imm & 0x80 else imm
                    if (a >> 8) & 1:
                        n['y'] = (cur['y'] + imm) & 0xFFFF
                    else:
                        n['x'] = (cur['x'] + imm) & 0xFFFF

                elif op == isa.OP['CFG']:
                    n['bank'] = a & 1
                # ops 13..15: reserved, execute as NOP

                if done:
                    n['armed'] = 0
                    n['delay'] = dly
                    if jump is not None:
                        n['pc'] = jump
                    elif cur['pc'] == f('wrap_top'):
                        n['pc'] = f('wrap_bottom')
                    else:
                        n['pc'] = (cur['pc'] + 1) & 0x1F
                else:
                    # a stalled instruction offers nothing to the chains
                    out_enc_bit = None
                    sym_val = None
                    in_dec = False
                    eff['txf_pop'] = False
                    eff['rxf_push'] = None
                    pin_w_instr.clear()
                    instr_fx.clear()
                    flag_clr.clear()
                    hard_sync = False
                    for k in ('x', 'y', 'isr', 'isr_cnt', 'osr', 'osr_cnt', 'match', 'bank',
                              'hs_armed', 'soft_en', 'pc', 'stuff_on'):
                        n[k] = cur[k]
                    eff['evt_set'] = 0
                    eff['evt_clr'] = 0

        # ---------------- TX chain ----------------
        enc_w = []

        def emit(b):
            code = f('tx_code')
            if code == 1:
                lvl = cur['tx_level'] ^ (b if f('nrzi_one_toggles') else 1 - b)
            elif code == 2:
                lvl = b ^ f('man_pol')
                n['man_pending'] = 1
            else:
                lvl = b
            n['tx_level'] = lvl
            enc_w.append(lvl ^ invert)

        if cur['tick_b']:
            if stuff_needed:
                s = (1 - cur['tx_last']) if ident else 0
                n['tx_run'] = 1 if ident else 0
                n['tx_last'] = s
                emit(s)
            elif out_enc_bit is not None:
                b = out_enc_bit
                if cur['crc_run'] and not f('crc_src_rx'):
                    n['crc'] = crc_step(cur['crc'], b)
                if ident:
                    n['tx_run'] = min(7, cur['tx_run'] + 1) if b == cur['tx_last'] else 1
                else:
                    n['tx_run'] = min(7, cur['tx_run'] + 1) if b else 0
                n['tx_last'] = b
                emit(b)
            elif sym_val is not None:
                enc_w.append(('sym', sym_val))
                n['tx_level'] = (sym_val & 1) ^ invert
                n['tx_run'] = 0
                n['tx_last'] = 0
                n['man_pending'] = 0
        elif cur['tick_m'] and cur['man_pending']:
            lvl = 1 - cur['tx_level']
            n['tx_level'] = lvl
            n['man_pending'] = 0
            enc_w.append(lvl ^ invert)

        # ---------------- RX chain ----------------
        set_mismatch = set_stuff_err = False
        rx_v_next = 0 if in_dec else cur['rx_v']
        fix_bit = fix_stuff = False
        nn_en = f('nn_en')
        rx_go = cur['nn_v'] if nn_en else cur['tick_s']
        d = 0
        if cur['tick_s'] and f('rx_en'):
            r = sync_v
            if f('rbk_en') and r != ((cur['lout'] >> enc_pin) & 1):
                set_mismatch = True
            rl = r ^ invert
            if f('rx_nrzi'):
                same = int(rl == cur['rx_prev'])
                d = (1 - same) if f('nrzi_one_toggles') else same
            else:
                d = rl
            n['rx_prev'] = rl
        if nn_en:
            d = (self.table >> (cur['nn_h'] | (cur['nn_hp'] << isa.N_NEURONS))) & 1
        if rx_go and f('rx_en'):
            if stuff_n and cur['stuff_on'] and cur['rx_run'] == stuff_n:
                expected = (1 - cur['rx_last']) if ident else 0
                if d != expected:
                    set_stuff_err = True
                n['rx_run'] = 1 if ident else 0
                n['rx_last'] = d
                fix_stuff = True
            else:
                if cur['crc_run'] and f('crc_src_rx'):
                    fix_bit = True
                    n['crc'] = crc_step(cur['crc'], d)
                if ident:
                    n['rx_run'] = min(7, cur['rx_run'] + 1) if d == cur['rx_last'] else 1
                else:
                    n['rx_run'] = min(7, cur['rx_run'] + 1) if d else 0
                n['rx_last'] = d
                n['rx_bit'] = d
                rx_v_next = 1
        n['rx_v'] = rx_v_next

        # ---------------- instruction effects that override the chain ----------------
        for kind, val in instr_fx:
            if kind == 'crc':
                n['crc'] = val
            elif kind == 'crcop':
                if val == 0:
                    n['crc'] = cmask if f('crc_init_ones') else 0
                    n['crc_run'] = 1
                elif val == 1:
                    n['crc_run'] = 0
                elif val == 2:
                    n['crc_run'] = 1
            elif kind == 'chain':
                n['stuff_on'] = 1
                n['rx_v'] = 0
                n['tx_run'] = n['rx_run'] = 0
                n['tx_last'] = n['rx_last'] = 0
                n['man_pending'] = 0

        # ---------------- frame repair (built in lane FIX_LANE only) ----------------
        crcops = [val for kind, val in instr_fx if kind == 'crcop']
        self.fix.cycle(init=0 in crcops, go=3 in crcops, bit=fix_bit, stuff=fix_stuff,
                       doubt=cur['doubt'], thr=f('fix_thr'), pair=f('fix_pair'), width=width,
                       poly=f('crc_poly') & cmask, syndrome=(cur['crc'] ^ f('crc_res')) & cmask)

        # ---------------- flags ----------------
        for fl in ('mismatch', 'stuff_err', 'edge'):
            if fl in flag_clr:
                n[fl] = 0
        if set_mismatch:
            n['mismatch'] = 1
        if set_stuff_err:
            n['stuff_err'] = 1
        if qual:
            n['edge'] = 1

        # ---------------- NCO / DPLL ----------------
        inc = f('inc1') if cur['bank'] else f('inc0')
        sp = (f('sp1') if cur['bank'] else f('sp0')) << 16
        if qual and cur['hs_armed']:
            hard_sync = True
            n['hs_armed'] = 0
        if hard_sync:
            n['phase'] = f('hs_preset') << 16
            n['tick_b'] = n['tick_s'] = n['tick_m'] = 0
            n['sub_tick'] = 1
        else:
            old = cur['phase']
            adj = 0
            if qual and cur['soft_en']:
                e = old >> 16
                e = e - 256 if e >= 128 else e
                if abs(e) <= f('window'):
                    sj = f('sjw')
                    c = max(-sj, min(sj, e))
                    adj = -(c << 16)
            total = old + inc + adj
            carry = total >> 24
            new = total & M24

            def crossed(P):
                return (old < P or new >= P) if carry else (old < P <= new)
            n['phase'] = new
            n['tick_b'] = int(bool(carry))
            n['tick_s'] = int(crossed(sp))
            n['tick_m'] = int(crossed(0x800000))
            n['sub_tick'] = int((new >> 18) != (old >> 18))

        # ---------------- trained decoder ----------------
        # Once in each 1/64 of a bit (or on every clock, if a bit has fewer than 64) each
        # neuron adds its weight for this 1/16 of the bit, with a minus sign if the line is
        # low. At the end of the bit the signs of the sums address the table.
        if not nn_en:
            for k in ('acc0', 'acc1', 'acc2', 'nn_h', 'nn_hp', 'nn_v', 'doubt'):
                n[k] = 0
        else:
            slot = cur['phase'] >> 20
            n['nn_v'] = int(bool(cur['tick_b']) and not hard_sync)
            if cur['tick_b']:
                n['nn_hp'] = cur['nn_h']
                n['nn_h'] = sum(int(cur[f'acc{i}'] >= 0) << i for i in range(isa.N_NEURONS))
                n['doubt'] = abs(cur['acc0']) >> 3
            for i in range(isa.N_NEURONS):
                w = self.weights[i][slot]
                step = w if sync_v else -w
                if hard_sync:
                    n[f'acc{i}'] = 0
                elif cur['tick_b']:
                    n[f'acc{i}'] = step
                elif cur['sub_tick']:
                    n[f'acc{i}'] = max(-isa.ACC_MAX, min(isa.ACC_MAX, cur[f'acc{i}'] + step))

        # ---------------- pins ----------------
        lout, loe = cur['lout'], cur['loe']
        if enc_w:
            lv = enc_w[-1]
            if isinstance(lv, tuple):       # raw symbol from `set sym`
                lout = write_bits(lout, enc_pin, 1, lv[1] & 1)
                if f('diff'):
                    lout = write_bits(lout, enc_pin + 1, 1, (lv[1] >> 1) & 1)
            else:
                lout = write_bits(lout, enc_pin, 1, lv)
                if f('diff'):
                    lout = write_bits(lout, enc_pin + 1, 1, 1 - lv)
        for is_dir, base, cnt, val in pin_w_instr + pin_w_side:
            if is_dir:
                loe = write_bits(loe, base, cnt, val)
            else:
                lout = write_bits(lout, base, cnt, val)
        n['lout'], n['loe'] = lout, loe

        for k, v in n.items():
            setattr(self, k, v)
        return eff

    def crc_ok(self, st):
        width = self.f('crc_width') or 32
        m = mask(width)
        return (st['crc'] & m) == (self.f('crc_res') & m)

    @staticmethod
    def _shift_in(isr, v, cnt, right):
        v &= mask(cnt)
        if cnt == 32:
            return v
        if right:
            return ((isr >> cnt) | (v << (32 - cnt))) & M32
        return ((isr << cnt) | v) & M32


class Repair:
    """Frame repair from the CRC and the least certain bits.

    While the lane's CRC runs over received bits, the FIX_K bits with the smallest neuron-0 sum
    (the `doubt`, below fix_thr) are kept with their position and their syndrome: what the CRC
    would differ by if that bit were wrong. `crc fix` then tries every subset of them, one per
    clock in Gray-code order, until the syndromes cancel the CRC error. `jmp fixed` is then true
    if the CRC was right or a repair was found.
    """
    def __init__(self, built):
        self.built = built
        self.pos = [0] * isa.FIX_K
        self.clear()

    def clear(self):
        k = isa.FIX_K
        self.e, self.d = [0] * k, [63] * k          # syndromes, doubts (63 = free entry)
        self.pend, self.two = [0] * k, [0] * k      # error also hits the next bit / it did
        self.n = 0                                  # bits since `crc init`, stops at 127
        self.x = self.gc = self.sel = self.busy = self.found = 0
        self.run = 0                                # from `crc init` until `crc fix`

    def cycle(self, init, go, bit, stuff, doubt, thr, pair, width, poly, syndrome):
        if not self.built or width > 16:
            return
        if init:
            self.clear()
            self.run = 1
            return
        if self.busy:
            gc = self.gc + 1
            t = (gc & -gc).bit_length() - 1
            self.x ^= self.e[t]
            self.sel ^= 1 << t
            self.gc = gc
            if self.x & mask(width) == 0:
                self.found, self.busy = 1, 0
            elif gc == (1 << isa.FIX_K) - 1:
                self.busy = 0
        elif go:
            self.x, self.gc, self.sel, self.run = syndrome, 0, 0, 0
            self.found = int(syndrome == 0)          # nothing to repair
            self.busy = 1 - self.found
        elif bit and self.run:
            worst = 0
            for i in range(1, isa.FIX_K):
                if self.d[i] > self.d[worst]:
                    worst = i
            take = doubt < thr and doubt < self.d[worst] and self.n <= isa.FIX_MAX_POS
            for i in range(isa.FIX_K):
                if take and i == worst:
                    self.e[i], self.d[i], self.pos[i] = poly, doubt, self.n
                    self.pend[i], self.two[i] = pair, 0
                else:
                    fb = ((self.e[i] >> (width - 1)) & 1) ^ self.pend[i]
                    self.e[i] = ((self.e[i] << 1) & 0xFFFF) ^ (poly if fb else 0)
                    self.two[i] |= self.pend[i]
                    self.pend[i] = 0
            self.n = min(127, self.n + 1)
        elif stuff:
            self.pend = [0] * isa.FIX_K

    def word(self):
        """One byte per candidate: [6:0] position of a wrong bit, [7] the next bit is wrong
        too; 0xFF = nothing to change."""
        v = 0
        for i in range(isa.FIX_K):
            b = (self.two[i] << 7) | self.pos[i] if self.found and (self.sel >> i) & 1 else 0xFF
            v |= b << (8 * i)
        return v


class HostPort:
    """SPI mode-0 slave: CMD(0x02 write / 0x03 read), ADDR[15:0], data words MSB first."""
    CMD, ADDR, WDATA, RDUMMY, RDATA, IGNORE = range(6)

    def __init__(self):
        self.reset()

    def reset(self):
        self.state = self.CMD
        self.cnt = 0
        self.sh_in = 0
        self.addr = 0
        self.is_read = 0
        self.shout = 0
        self.miso = 0
        self.sck_prev = 0
        self.rd_pop = 0       # word being shifted out is an RX FIFO head: pop after its last bit


class Engine:
    def __init__(self):
        self.lanes = [Lane(i) for i in range(isa.N_LANES)]
        self.reset()

    def reset(self):
        for ln in self.lanes:
            ln.cfg = {r: 0 for r in isa.CONFIG_REGS}
            ln.imem = [0] * isa.IMEM_DEPTH
            ln.set_wmem([0] * isa.WMEM_WORDS)
            ln.restart()
        self.hp = HostPort()
        self.lane_en = 0
        self.step_q = 0
        self.evt = 0
        self.irq_mask = 0
        self.filt_en = 0
        self.filt_n = 0
        self.hgpio_out = 0
        self.hgpio_oe = 0
        self.padcfg = [0] * 16
        self.timebase = 0
        self.sync1 = 0
        self.sync2 = 0
        self.filt_out = 0
        self.filt_cnt = [0] * 16
        self.uo_q = 0
        self.uio_q = 0
        self.oe_q = 0
        self.cycles = 0

    # ------------------------------------------------------------- registers
    def _is_port(self, addr):
        if isa.LANE_BASE <= addr < isa.LANE_BASE + isa.LANE_SLOTS * isa.LANE_STRIDE:
            return (addr - isa.LANE_BASE) % isa.LANE_STRIDE in (isa.L_TXF, isa.L_RXF)
        return False

    @staticmethod
    def _lane_index(addr, base, stride):
        """Lane built at `addr` in a per-lane block, or None (outside, or a slot not built)."""
        if base <= addr < base + isa.LANE_SLOTS * stride:
            k = (addr - base) // stride
            return k if k < isa.N_LANES else None
        return None

    def read_reg(self, addr, pop=True):
        """Value returned for a host read of `addr`. With pop=True an RXF read pops."""
        if addr == isa.G_ID:
            return isa.ID_VALUE
        if addr == isa.G_CTRL:
            return self.lane_en
        if addr == isa.G_EVT:
            return self.evt | (self.irq_mask << 8)
        if addr == isa.G_FILT:
            return self.filt_en | (self.filt_n << 16)
        if addr == isa.G_TIME:
            return self.timebase
        if addr == isa.G_HGPIO:
            return self.hgpio_out | (self.hgpio_oe << 16)
        if isa.G_PADCFG <= addr < isa.G_PADCFG + 4:
            k = 4 * (addr - isa.G_PADCFG)
            return sum(self.padcfg[k + i] << (8 * i) for i in range(4))
        if self._lane_index(addr, isa.LANE_BASE, isa.LANE_STRIDE) is not None:
            ln = self.lanes[(addr - isa.LANE_BASE) // isa.LANE_STRIDE]
            off = (addr - isa.LANE_BASE) % isa.LANE_STRIDE
            if off in ln.cfg:
                return ln.cfg[off]
            if off == isa.L_RXF:
                if not ln.rxf:
                    return 0
                v = ln.rxf[0]
                if pop:
                    self._host_pop = ln
                return v
            if off == isa.L_FSTAT:
                return len(ln.txf) | (len(ln.rxf) << 4)
            if off == isa.L_PCFLAGS:
                return (ln.pc | (ln.mismatch << 8) | (ln.stuff_err << 9) | (ln.edge << 10)
                        | (ln.match << 11) | (int(ln.crc_ok(ln.snapshot())) << 12)
                        | (ln.armed << 13) | (ln.bank << 14) | (ln.crc_run << 15)
                        | (ln.soft_en << 16) | (ln.hs_armed << 17) | (ln.fix.found << 18))
            if off == isa.L_XY:
                return ln.x | (ln.y << 16)
            if off == isa.L_ISR:
                return ln.isr
            if off == isa.L_OSR:
                return ln.osr
            if off == isa.L_CRC:
                return ln.crc
            if off == isa.L_TSTAMP:
                return ln.tstamp
        return 0

    def _apply_write(self, addr, data, lane_fx):
        """Commit a host register write at the clock edge (after lane updates)."""
        data &= M32
        if addr == isa.G_CTRL:
            self.lane_en = data & 0xF
            for k in range(isa.N_LANES):
                if (data >> (4 + k)) & 1:
                    self.lanes[k].restart()
        elif addr == isa.G_EVT:
            self.evt = data & 0xFF
            self.irq_mask = (data >> 8) & 0xFF
        elif addr == isa.G_FILT:
            self.filt_en = data & 0xFFFF
            self.filt_n = (data >> 16) & 3
        elif addr == isa.G_STEP:
            self.step_q = data & 0xF
        elif addr == isa.G_HGPIO:
            self.hgpio_out = data & 0xFFFF
            self.hgpio_oe = (data >> 16) & 0xFFFF
        elif isa.G_PADCFG <= addr < isa.G_PADCFG + 4:
            k = 4 * (addr - isa.G_PADCFG)
            for i in range(4):
                self.padcfg[k + i] = (data >> (8 * i)) & 0xFF
        elif self._lane_index(addr, isa.LANE_BASE, isa.LANE_STRIDE) is not None:
            ln = self.lanes[(addr - isa.LANE_BASE) // isa.LANE_STRIDE]
            off = (addr - isa.LANE_BASE) % isa.LANE_STRIDE
            if off in ln.cfg:
                ln.cfg[off] = data & CFG_MASK[off]
            elif off == isa.L_TXF:
                if len(ln.txf) < isa.FIFO_DEPTH:
                    ln.txf.append(data)
        elif self._lane_index(addr, isa.IMEM_BASE, isa.IMEM_STRIDE) is not None:
            ln = self.lanes[(addr - isa.IMEM_BASE) // isa.IMEM_STRIDE]
            ln.imem[(addr - isa.IMEM_BASE) % isa.IMEM_STRIDE] = data & M24
        elif self._lane_index(addr, isa.WMEM_BASE, isa.WMEM_STRIDE) is not None:
            ln = self.lanes[(addr - isa.WMEM_BASE) // isa.WMEM_STRIDE]
            if (addr - isa.WMEM_BASE) % isa.WMEM_STRIDE < isa.WMEM_WORDS:
                ln.wmem[(addr - isa.WMEM_BASE) % isa.WMEM_STRIDE] = data
                ln._decode_wmem()

    # Direct (zero-time) register access for fast program simulation.
    def write_reg(self, addr, data):
        self._apply_write(addr, data, None)

    def poke_reg(self, addr):
        self._host_pop = None
        v = self.read_reg(addr)
        if self._host_pop is not None:
            self._host_pop.rxf.pop(0)
        return v

    # ------------------------------------------------------------- one clock
    def source_vector(self):
        pads = 0
        for p in range(16):
            if (self.filt_en >> p) & 1:
                pads |= ((self.filt_out >> p) & 1) << p
            else:
                pads |= ((self.sync2 >> p) & 1) << p
        lp = 0
        for k, ln in enumerate(self.lanes):
            lp |= (ln.lout & 3) << (2 * k)
        return pads | (lp << 16) | (self.evt << 24)

    def step(self, ui_in=0, uio_in=0):
        outs = (self.uo_q, self.uio_q, self.oe_q)
        S = self.source_vector()

        # ---- pad outputs for the next cycle (from current lane registers) ----
        irq = int(bool(self.evt & self.irq_mask))
        uo, uio, oe = 0, 0, 0
        for p in range(16):
            cfg = self.padcfg[p]
            src, bit, mode = cfg & 7, (cfg >> 3) & 7, (cfg >> 6) & 3
            if src in (1, 2, 3, 4):
                if src - 1 < isa.N_LANES:
                    ln = self.lanes[src - 1]
                    v, e = (ln.lout >> bit) & 1, (ln.loe >> bit) & 1
                else:
                    v, e = 0, 0                 # lane slot not built
            elif src == 5:
                v, e = (self.hgpio_out >> p) & 1, (self.hgpio_oe >> p) & 1
            elif src == 6:
                v, e = irq, 1
            else:
                v, e = 0, 0
            if p < 8:
                po = (1 - v) if mode == 3 else v
                uo |= po << p
            else:
                if mode == 1:
                    po, pe = 0, e & (1 - v)
                elif mode == 2:
                    po, pe = 1, e & v
                elif mode == 3:
                    po, pe = 1 - v, e
                else:
                    po, pe = v, e
                uio |= po << (p - 8)
                oe |= pe << (p - 8)
        uo = (uo & 0x7F) | (self.hp.miso << 7)

        # ---- host port ----
        hp = self.hp
        wr = None
        self._host_pop = None
        sck, csn, mosi = (self.sync2 >> 5) & 1, (self.sync2 >> 6) & 1, (self.sync2 >> 7) & 1
        nhp = dict(state=hp.state, cnt=hp.cnt, sh_in=hp.sh_in, addr=hp.addr,
                   is_read=hp.is_read, shout=hp.shout, miso=hp.miso, sck_prev=sck,
                   rd_pop=hp.rd_pop)
        if csn:
            nhp.update(state=HostPort.CMD, cnt=0, shout=0, miso=0, rd_pop=0)
        elif sck and not hp.sck_prev:
            sh = ((hp.sh_in << 1) | mosi) & M32
            cnt = hp.cnt + 1
            nhp['sh_in'] = sh
            nhp['cnt'] = cnt
            st = hp.state
            if st == HostPort.CMD and cnt == 8:
                cmd = sh & 0xFF
                nhp['is_read'] = int(cmd == 3)
                nhp['state'] = HostPort.ADDR if cmd in (2, 3) else HostPort.IGNORE
                nhp['cnt'] = 0
            elif st == HostPort.ADDR and cnt == 16:
                nhp['addr'] = sh & 0xFFFF
                nhp['state'] = HostPort.RDUMMY if hp.is_read else HostPort.WDATA
                nhp['cnt'] = 0
            elif st == HostPort.WDATA and cnt == 32:
                wr = (hp.addr, sh)
                nhp['addr'] = hp.addr if self._is_port(hp.addr) else (hp.addr + 1) & 0xFFFF
                nhp['cnt'] = 0
            elif st == HostPort.RDUMMY and cnt == 8:
                nhp['state'] = HostPort.RDATA
                nhp['cnt'] = 0
            elif st == HostPort.RDATA and cnt == 32:
                # the whole word has been clocked out: now an RX FIFO entry may be popped
                if hp.rd_pop:
                    self._host_pop = self.lanes[(hp.addr - isa.LANE_BASE) // isa.LANE_STRIDE]
                nhp['rd_pop'] = 0
                nhp['addr'] = hp.addr if self._is_port(hp.addr) else (hp.addr + 1) & 0xFFFF
                nhp['cnt'] = 0
            elif st == HostPort.IGNORE:
                nhp['cnt'] = 0
        elif hp.sck_prev and not sck and hp.state == HostPort.RDATA and hp.cnt == 0:
            # fetch at the first falling edge of each read word
            v = self.read_reg(hp.addr, pop=False)
            nhp['miso'] = (v >> 31) & 1
            nhp['shout'] = (v << 1) & M32
            a = hp.addr
            nhp['rd_pop'] = int(isa.LANE_BASE <= a < isa.LANE_BASE + isa.N_LANES * isa.LANE_STRIDE
                                and (a - isa.LANE_BASE) % isa.LANE_STRIDE == isa.L_RXF
                                and bool(self.lanes[(a - isa.LANE_BASE) // isa.LANE_STRIDE].rxf))
        elif hp.sck_prev and not sck:
            nhp['miso'] = (hp.shout >> 31) & 1
            nhp['shout'] = (hp.shout << 1) & M32
        host_pop = self._host_pop

        # ---- lanes ----
        effs = []
        for k, ln in enumerate(self.lanes):
            running = ((self.lane_en | self.step_q) >> k) & 1
            if running:
                effs.append(ln.cycle(S, self.evt, self.timebase))
            else:
                effs.append(None)

        # ---- shared state commit ----
        evt_set = evt_clr = 0
        for k, ln in enumerate(self.lanes):
            e = effs[k]
            pop_tx = bool(e and e['txf_pop'])
            push_rx = e['rxf_push'] if e else None
            if pop_tx:
                ln.txf.pop(0)
            if host_pop is ln and ln.rxf:
                ln.rxf.pop(0)
            if push_rx is not None:
                ln.rxf.append(push_rx)
            if e:
                evt_set |= e['evt_set']
                evt_clr |= e['evt_clr']
        self.evt = ((self.evt & ~evt_clr) | evt_set) & 0xFF
        self.step_q = 0
        if wr is not None:
            self._apply_write(*wr, effs)
        for k, v in nhp.items():
            setattr(hp, k, v)

        # input filter (operates on the current sync2 value)
        fo = self.filt_out
        for p in range(16):
            inp = (self.sync2 >> p) & 1
            o = (self.filt_out >> p) & 1
            if inp != o:
                if self.filt_cnt[p] >= self.filt_n:
                    fo = (fo & ~(1 << p)) | (inp << p)
                    self.filt_cnt[p] = 0
                else:
                    self.filt_cnt[p] += 1
            else:
                self.filt_cnt[p] = 0
        self.filt_out = fo
        self.sync2 = self.sync1
        self.sync1 = (ui_in & 0xFF) | ((uio_in & 0xFF) << 8)
        self.timebase = (self.timebase + 1) & M24
        self.uo_q, self.uio_q, self.oe_q = uo, uio, oe
        self.cycles += 1
        return outs

    # ------------------------------------------------------------- helpers
    def load(self, image):
        """Apply a program image from the assembler (list of (addr, data) writes)."""
        for addr, data in image['writes']:
            self.write_reg(addr, data)

    def run(self, cycles, ui_in=0, uio_in=0, trace=None):
        for _ in range(cycles):
            o = self.step(ui_in, uio_in)
            if trace is not None:
                trace.append(o)
        return trace
