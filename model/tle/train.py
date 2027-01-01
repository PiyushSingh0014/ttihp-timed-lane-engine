"""Train a lane's decoder for any line code, and prove how much noise it survives.

A line code says what the wire does during a 0 and during a 1. It comes from a description
(CODES, or a text file) or from a recording of the wire whose bits are known (`learn`).
Training looks for 3 x 16 weights and a 64-entry table that turn the wire back into bits for
the widest false pulse. It does not test examples. It computes, for every pattern of
neighbouring bits, the lowest and highest value that each neuron can reach when

  * every edge is anywhere within +-`edge` of the place where the lane's bit clock expects it,
  * one false pulse of up to `pulse` clocks, of either polarity, starts anywhere, and
  * the edges of that pulse pull the bit clock by up to `sjw` each (the next real edge at the
    start of a bit must come before the next pulse, to put the clock right again),

and accepts the decoder only if no reachable set of signs stands for both a 0 and a 1. The
arithmetic is the chip's: one weight per 1/64 of a bit, or per clock if a bit is shorter than 64
clocks. model/tests/test_neural.py attacks the proven limits on the golden model.

    python -m tle.train manchester --rate 1e6          # prints .neuron and .table lines
    python -m tle.train my_code.txt --rate 2e6 --edge 5%

A code file has one line for each state and bit: `state bit wave next_state`, with the wave as 8
levels, for example `0 1 00001111 0`.
"""

import argparse
import math
import sys

import numpy as np

from . import isa

CHIPS = 8                  # a code description has 8 levels for each bit
SUB = 64                   # the neurons add at most once in each 1/64 of a bit
K = isa.N_NEURONS


# ------------------------------------------------------------------ line codes
def _codes():
    hi, lo = '1' * 8, '0' * 8

    def flip(s):
        return s.translate(str.maketrans('01', '10'))

    one = lambda a, b: [[(a, 0), (b, 0)]]                       # noqa: E731
    d = {
        'nrz': one(lo, hi),
        'nrzi': [[(flip(hi), 1), (hi, 0)], [(hi, 0), (lo, 1)]],   # a 0 toggles (USB)
        'manchester': one('11110000', '00001111'),
        'diff_manchester': [[('11110000', 0), ('00001111', 1)], [('00001111', 1), ('11110000', 0)]],
        'fm0': [[('11110000', 0), (hi, 1)], [('00001111', 1), (lo, 0)]],
        'fm1': [[(hi, 1), ('11110000', 0)], [(lo, 0), ('00001111', 1)]],
        'rz': one(lo, '11110000'),
        'pwm': one('11000000', '11111100'),
        'ws2812': one('11000000', '11111000'),
        'onewire': one('00001111', '01111111'),
        'joybus': one('00000011', '00111111'),
        'cmi': [[('00001111', 0), (hi, 1)], [('00001111', 1), (lo, 0)]],
        'pulse_position': one('11000000', '00001100'),
        'modified_miller': one('01111111', '11110111'),
    }
    miller = []                                      # state = (level, last bit)
    for st in range(4):
        level, last = st >> 1, st & 1
        zero = str(level if last else 1 - level) * 8
        miller.append([(zero, int(zero[-1]) << 1),
                       (str(level) * 4 + str(1 - level) * 4, ((1 - level) << 1) | 1)])
    d['miller'] = miller
    return d


CODES = _codes()


def read_code(path):
    rows = {}
    with open(path) as fh:
        for line in fh:
            t = line.split('#', 1)[0].split()
            if t:
                if len(t) != 4 or len(t[2]) != CHIPS or set(t[2]) - set('01'):
                    raise ValueError(f'{path}: expected `state bit wave next_state`, got {line.strip()!r}')
                rows[(int(t[0]), int(t[1]))] = (t[2], int(t[3]))
    n = max(s for s, _ in rows) + 1
    return [[rows[(s, b)] for b in (0, 1)] for s in range(n)]


def encode(code, bits, state=0):
    """Levels of the wire, CHIPS for each bit."""
    out = []
    for b in bits:
        wave, state = code[state][int(b)]
        out.append(wave)
    return np.array([int(c) for c in ''.join(out)], dtype=np.int8)


def contexts(code):
    """Every (levels of the bits before, at and after a bit, value of that bit) the code makes."""
    seen = set()
    for s in range(len(code)):
        for v in range(16):
            bits = [(v >> i) & 1 for i in range(4)]
            c = ''.join(str(x) for x in encode(code, bits, s))
            # the previous bit and this one, with two levels on each side
            seen.add((c[CHIPS - 2:3 * CHIPS + 2], bits[2]))
    return sorted(seen)


# ------------------------------------------------------------------ the proof
class Prover:
    """Bounds of the neuron sums over all contexts, for many candidate decoders at once."""

    POS = range(-1, CHIPS + 2)                       # edges that can touch a bit, in 1/8 bit

    def __init__(self, ctx, cycles_per_bit, edge, sjw=0.0, pulse_edges=2, late=0.0):
        self.cpb = float(cycles_per_bit)
        self.late = late                             # rising edges come this much after falling ones
        self.edge, self.sjw, self.pulse_edges = edge, sjw, pulse_edges
        self.bits = np.array([b for _, b in ctx])
        lo, hi = [], []                              # one column for each context and bit
        for part in (0, 1):                          # previous bit, this bit
            for c, _ in ctx:
                lv = [int(x) for x in c[part * CHIPS: part * CHIPS + CHIPS + 4]]
                a = np.zeros(1 + 4 * len(self.POS))
                b = a.copy()
                a[0] = b[0] = 2 * lv[0] - 1
                for i in range(len(self.POS)):
                    if lv[i] != lv[i + 1]:
                        up = 2 * (2 * lv[i + 1] - 1)     # level change, times two
                        a[0] += up
                        b[0] += up
                        # subtract up * cum(edge): cum is in [min, max] over where the edge can be
                        at = 1 + 4 * i + (2 if up > 0 else 0)
                        a[at + (up > 0)] -= up
                        b[at + (up < 0)] -= up
                lo.append(a)
                hi.append(b)
        self.lo, self.hi = np.array(lo).T, np.array(hi).T
        self.grids = self._grids()

    def _grids(self):
        """Event times in a bit. Above 64 clocks there is one event in each 1/64. Below, every
        clock is one, and each different way the clocks can fall on the slots is checked."""
        if self.cpb >= SUB:
            return [np.arange(SUB) / SUB]
        step = 1 / self.cpb
        marks = [s / 16 for s in range(17)]
        for e in sorted({self.edge, self._reach(1)}):
            marks += [p / CHIPS + o + d for p in self.POS for o in (0, self.late) for d in (-e, e)]
        cuts = sorted({round(m % step, 9) for m in marks} | {0.0, round(step, 9)})
        return [np.arange(mid, 1, step) for mid in
                ((a + b) / 2 for a, b in zip(cuts, cuts[1:]) if b - a > 1e-6)]

    def _reach(self, pulse):
        """How far an edge can be from its place, once a pulse has pulled the bit clock."""
        return self.edge + (self.pulse_edges * self.sjw if pulse else 0.0)

    def signs(self, W, pulse):
        """Which signs each neuron can have: (can be 0, can be 1), each [decoder, grid, neuron,
        column]. W is [decoder, neuron, slot]."""
        e = self._reach(pulse)
        can0, can1 = [], []
        for t in self.grids:
            w = W[:, :, np.minimum(15, (t * 16).astype(int))]
            cum = np.concatenate([np.zeros(w.shape[:2] + (1,)), np.cumsum(w, 2)], 2)
            n = len(t)
            feat = [cum[:, :, n]]
            for p in self.POS:
                for o in (0, self.late):                        # falling, rising
                    a = int(np.searchsorted(t, p / CHIPS + o - e - 1e-9))
                    b = int(np.searchsorted(t, p / CHIPS + o + e - 1e-9))
                    c = cum[:, :, a:b + 1]
                    feat += [c.min(2), c.max(2)]
            F = np.stack(feat, 2)                               # [decoder, neuron, feature]
            lo, hi = F @ self.lo, F @ self.hi
            if pulse:
                m = pulse if self.cpb < SUB else math.ceil(pulse * SUB / self.cpb)
                hit = 2 * self._run(np.abs(w), min(n, m))
                if self.sjw:                                    # clocks repeated or skipped
                    r = math.ceil(self.pulse_edges * self.sjw * min(SUB, self.cpb) - 1e-9)
                    hit = hit + self._run(np.abs(w), min(n, r))
                lo, hi = lo - hit[:, :, None], hi + hit[:, :, None]
            can0.append(lo < 0)
            can1.append(hi >= 0)
        return np.stack(can0, 1), np.stack(can1, 1)

    @staticmethod
    def _run(w, m):
        """Largest sum of m neighbouring values."""
        c = np.concatenate([np.zeros(w.shape[:2] + (1,)), np.cumsum(w, 2)], 2)
        return (c[:, :, m:] - c[:, :, :c.shape[2] - m]).max(2)

    def reachable(self, W, pulse):
        """[decoder, bit value, signs of the previous bit, signs of this bit]: can it happen?"""
        can0, can1 = self.signs(W, pulse)
        n = len(self.bits)
        adr = []
        for cols in (slice(0, n), slice(n, 2 * n)):
            p = np.ones(can0.shape[:2] + (n, 1), dtype=bool)
            for j in range(K):
                z, o = can0[:, :, j, cols, None], can1[:, :, j, cols, None]
                p = np.concatenate([p & z, p & o], 3)           # neuron j = bit j of the address
            adr.append(p.astype(np.float32))
        out = []
        for b in (0, 1):
            s = self.bits == b
            r = np.swapaxes(adr[0][:, :, s], 2, 3) @ adr[1][:, :, s]
            out.append((r > 0).any(1))
        return np.stack(out, 1)

    def holds(self, W, pulse):
        r = self.reachable(W, pulse)
        return ~(r[:, 0] & r[:, 1]).any((1, 2))

    def best_pulse(self, W):
        """Widest false pulse (clocks) for which decoder W is proven; -1 = not even without."""
        g = -1
        while g < self.cpb and self.holds(W[None], g + 1)[0]:
            g += 1
        return g


class Decoder:
    def __init__(self, weights, table, pulse, prover):
        self.weights = [[int(v) for v in w] for w in weights]
        self.table = [int(b) for b in table]
        self.pulse = pulse                            # widest proven false pulse, in clocks
        self.edge, self.sjw, self.cpb = prover.edge, prover.sjw, prover.cpb

    @property
    def table_word(self):
        return sum(b << i for i, b in enumerate(self.table))

    def words(self):
        return isa.pack_weights(self.weights, self.table)

    def proof(self):
        return (f'proven for all data: edges within +-{100 * self.edge:.1f}% of a bit, and a false '
                f'pulse of up to {self.pulse} clocks ({100 * self.pulse / self.cpb:.1f}% of a bit)')

    def tla(self):
        out = [f'; {self.proof()}', f'; at {self.cpb:g} clocks per bit, .sjw up to {100 * self.sjw:.1f}%']
        out += [f'.neuron {k} ' + ' '.join(f'{v:2d}' for v in w) for k, w in enumerate(self.weights)]
        return '\n'.join(out + [f'.table 0x{self.table_word:016x}']) + '\n'


def _table(reach):
    """Entries that cannot happen inside the proven limits copy the nearest one that can."""
    r0, r1 = reach[0].reshape(-1), reach[1].reshape(-1)       # index = previous * 8 + this
    a0, a1 = np.flatnonzero(r0), np.flatnonzero(r1)
    out = []
    for m in range(64):
        if r0[m] or r1[m]:
            out.append(int(r1[m]))
        else:
            d0 = min((bin(m ^ a).count('1') for a in a0), default=9)
            d1 = min((bin(m ^ a).count('1') for a in a1), default=9)
            out.append(int(d1 < d0))
    return out


def train(code, cycles_per_bit, edge=3 / 64, sjw=0.0, pulse_edges=2, neurons=K, seed=0,
          late=0.0, rounds=160, tries=4, batch=48):
    """Find a decoder for `code` (a name, a table, or the contexts from `learn`).

    edge, sjw: fractions of a bit. pulse_edges: 1 if .sync_pin uses only one edge direction, 2
    for both. neurons=1 keeps the decision in neuron 0 (for frame repair, whose doubt comes from it).
    late: how much later than falling edges the rising ones come (from `measure`); the bit clock
    must then follow falling edges only (.sync_pin N fall).
    Returns a Decoder, or None if no decoder was found that is right even without false pulses.
    """
    if isinstance(code, str):
        code = CODES[code]
    ctx = contexts(code) if isinstance(code[0][0], tuple) else code
    pr = Prover(ctx, cycles_per_bit, edge, sjw, pulse_edges, late)
    rng = np.random.default_rng(seed)
    means = [np.mean([[int(x) for x in c[CHIPS + 2:2 * CHIPS + 2]] for c, b in ctx if b == v], 0)
             for v in (0, 1)]
    match = np.repeat(means[1] - means[0], 2)
    best = (-2, None)
    for t in range(tries):
        W = np.zeros((K, 16))
        for k in range(neurons):
            if t % 2 == 0 and k == 0 and np.abs(match).max() > 0:
                W[k] = np.round(7 * match / np.abs(match).max())
            elif t % 2 == 0 and k == 1:
                W[k] = 3
            else:
                a = rng.integers(13)
                W[k, a:a + 4] = 3
        g = pr.best_pulse(W)
        for _ in range(rounds):
            V = np.repeat(W[None], batch, 0)
            for v in V:
                for _ in range(rng.integers(1, 5)):
                    k, i = rng.integers(neurons), rng.integers(16)
                    n = rng.integers(1, 5)
                    v[k, i:i + n] = np.clip(v[k, i:i + n] + rng.integers(-3, 4), -7, 7)
            ok = np.flatnonzero(pr.holds(V, max(g + 1, 0)))
            if len(ok):
                W = V[rng.choice(ok)]
                g = pr.best_pulse(W)
            elif g >= 0:
                ok = np.flatnonzero(pr.holds(V, g))             # drift among equals
                if len(ok):
                    W = V[rng.choice(ok)]
            else:
                W = V[0] if rng.random() < .5 else W            # nothing works yet: wander
        if g > best[0]:
            best = (g, W)
    g, W = best
    if g < 0:
        return None
    return Decoder(W, _table(pr.reachable(W[None], g)[0]), g, pr)


# ------------------------------------------------------------------ learning from a recording
def learn(samples, samples_per_bit, bits):
    """Find out what the wire does for each bit, from a recording and the bits it carries.

    samples: 0/1 levels of the wire at a fixed rate, starting within half a bit of the first bit.
    Returns the contexts for `train`, the share of the bits that they explain, and how much later
    than the first sample the first bit starts (in bits).
    """
    bits = np.asarray(bits, dtype=int)
    n = len(bits)
    found = []
    for shift in sorted(range(-CHIPS // 2, CHIPS // 2 + 1), key=abs):
        c = _chips(samples, samples_per_bit, n, shift)
        groups = {}
        for i in range(2, n - 1):
            s = ''.join(map(str, c[(i - 1) * CHIPS - 2:(i + 1) * CHIPS + 2]))
            g = groups.setdefault(tuple(bits[i - 2:i + 2]), {})
            g[s] = g.get(s, 0) + 1
        keep, hits = {}, 0
        for key, g in groups.items():
            top = max(g.values())
            for s, k in g.items():
                if k >= .5 * top:                     # rarer shapes are noise
                    keep.setdefault(s, set()).add(key[2])
                    hits += k
        clash = any(len(v) > 1 for v in keep.values())
        score = hits / max(1, n - 3) - clash
        found.append((score, sorted((s, int(min(v))) for s, v in keep.items()), shift))
    top = max(f[0] for f in found)
    score, ctx, shift = next(f for f in found if f[0] > top - .15)      # the smallest shift that fits
    return ctx, score, shift / CHIPS


def _chips(samples, samples_per_bit, n, shift):
    x = np.asarray(samples, dtype=np.int8)
    at = ((np.arange((n + 1) * CHIPS) + .5 + shift) * samples_per_bit / CHIPS).astype(int)
    return x[np.clip(at, 0, len(x) - 1)]


def measure(code, samples, samples_per_bit, bits):
    """Compare a recording with a code (or contexts): is the description right, how late are the
    rising edges, and how far do edges move?

    Returns (share of the bits whose shape fits, late, edge). A right description fits most bits
    of a clean recording. `edge` holds 99.9% of the edges.
    """
    if isinstance(code, str):
        code = CODES[code]
    ctx = contexts(code) if isinstance(code[0][0], tuple) else code
    bits = np.asarray(bits, dtype=int)
    shapes = np.array([[int(x) for x in c] for c, _ in ctx])
    vals = np.array([b for _, b in ctx])
    x = np.asarray(samples, dtype=np.int8)
    edges = np.flatnonzero(np.diff(x)) + 1
    up = x[edges] == 1
    best = None
    for shift in range(-CHIPS // 2, CHIPS // 2 + 1):
        c = _chips(samples, samples_per_bit, len(bits), shift)
        seen = np.stack([c[(i - 1) * CHIPS - 2:(i + 1) * CHIPS + 2] for i in range(2, len(bits) - 1)])
        cost = (seen[:, None] != shapes[None]).sum(2) + 99 * (bits[2:len(bits) - 1, None] != vals[None])
        if best is None or (cost.min(1).mean(), abs(shift)) < best[0]:
            best = ((cost.min(1).mean(), abs(shift)), shift, cost)
    _, shift, cost = best
    by_dir = (edges[~up], edges[up])
    off = ([], [])                                       # falling, rising
    for i, k in enumerate(cost.argmin(1), 2):
        s = shapes[k][CHIPS + 1:2 * CHIPS + 2]           # one level before the bit, then the bit
        for j in np.flatnonzero(np.diff(s)):
            at = (i + (j + shift) / CHIPS) * samples_per_bit
            near = by_dir[s[j + 1]]
            q = int(np.searchsorted(near, at))
            d = min(((v - at) / samples_per_bit for v in near[max(0, q - 1):q + 1]), key=abs, default=9)
            if abs(d) < .25:
                off[s[j + 1]].append(d)
    fall, rise = (float(np.median(o)) if o else 0.0 for o in off)
    move = np.concatenate([np.array(o) - m for o, m in zip(off, (fall, rise))])
    return float((cost.min(1) == 0).mean()), rise - fall, float(np.quantile(np.abs(move), .999))


def _share(t):
    return float(t[:-1]) / 100 if t.endswith('%') else float(t)


def main(argv=None):
    ap = argparse.ArgumentParser(description='train and prove a lane decoder')
    ap.add_argument('code', help='one of: ' + ', '.join(sorted(CODES)) + '; or a code file')
    ap.add_argument('--rate', type=float, required=True, help='bits per second')
    ap.add_argument('--clock', type=float, default=60e6)
    ap.add_argument('--edge', type=_share, default=3 / 64, help='edge movement to survive (5%%)')
    ap.add_argument('--sjw', type=_share, default=0.0, help='the .sjw of the program')
    ap.add_argument('--one-edge', action='store_true', help='.sync_pin uses rise or fall only')
    ap.add_argument('--neurons', type=int, default=K, choices=range(1, K + 1))
    a = ap.parse_args(argv)
    code = CODES[a.code] if a.code in CODES else read_code(a.code)
    d = train(code, a.clock / a.rate, a.edge, a.sjw, 1 if a.one_edge else 2, a.neurons)
    if d is None:
        print('no decoder found: allow less edge movement or a lower bit rate', file=sys.stderr)
        return 1
    print(d.tla(), end='')
    return 0


if __name__ == '__main__':
    sys.exit(main())
