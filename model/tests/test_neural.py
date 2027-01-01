"""The trained decoder, its proof, and frame repair, on the golden model.

The line codes, the noise and the CRC arithmetic used to judge the chip are written here or in
refs.py, without using the trainer's own bounds.
"""
import os
import random

import numpy as np
import pytest

from refs import can_frame_bits, crc_bits, stuff, usb_crc16
from tle import asm, hostlib, isa, train
from tle.model import Engine, Repair

EX = os.path.join(os.path.dirname(__file__), '..', '..', 'examples')

PROGRAM = """
.lane {lane} nn_rx
.tick {rate}
.preset {preset}
.sjw {sjw}
.window 12%
.decoder neural
{decoder}
.tap 0 ui0
.sync_pin 0 {edges}
.in_shift left auto 32
    {soft}
    wait {idle} pin 0
    sync arm                   ; the bit clock starts on the first edge
    wait {start} pin 0
    sync chain
rx:
    in dec, 1
    jmp rx
"""


def receive(wave, dec, idle, sjw=0.0, soft=False, edges='both', lane=0):
    image = asm.assemble_text(PROGRAM.format(
        lane=lane, rate=60e6 / dec.cpb, preset=1 / dec.cpb, sjw=sjw, decoder=dec.tla(),
        edges=edges, soft='sync soft' if soft else 'nop', idle=idle, start=1 - idle))
    eng = Engine()
    eng.load(image)
    eng.write_reg(*image['start'])
    out = []
    for v in wave:
        eng.step(int(v), 0)
        if eng.lanes[lane].rxf:
            w = eng.lanes[lane].rxf.pop(0)
            out += [(w >> (31 - i)) & 1 for i in range(32)]
    return out


def waveform(code, bits, cpb, rng, move=0, pulse=0, true_cpb=None, every=2):
    """Samples of the wire. Edges move by up to `move` clocks, mostly all the way, and one in
    `every` bits has a false pulse of `pulse` clocks somewhere. The first edge is exact."""
    true_cpb = true_cpb or cpb
    state, levels = 0, []
    for b in bits:
        wave, state = code[state][b]
        levels += [int(c) for c in wave]
    idle, out = 1 - levels[0], []
    prev = idle
    for k, v in enumerate(levels):
        if v != prev:
            d = 0 if k == 0 else rng.choice([-move, move, rng.randint(-move, move)])
            at = max(len(out), round(k * true_cpb / 8) + d)
            out += [prev] * (at - len(out))
            prev = v
    out += [prev] * (round(len(bits) * true_cpb) - len(out))
    for k in range(2, len(bits) - 1, every) if pulse else ():
        a = round(k * true_cpb) + rng.randint(0, int(cpb) - pulse)
        for i in range(a, a + pulse):
            out[i] ^= 1
    return [idle] * 40 + out + [prev] * 64, idle


def wrong_bits(name, dec, seed, n=131, **kw):
    rng = random.Random(seed)
    bits = [rng.getrandbits(1) for _ in range(n)]
    wave_kw = {k: kw.pop(k) for k in ('move', 'pulse', 'true_cpb', 'every') if k in kw}
    wave, idle = waveform(train.CODES[name], bits, dec.cpb, rng, **wave_kw)
    got = receive(wave, dec, idle, **kw)
    assert len(got) >= n - 35
    return sum(a != b for a, b in zip(got[3:], bits[3:]))       # the first bits have no past


FAST = dict(rounds=60, tries=2)


@pytest.mark.parametrize('name', sorted(train.CODES))
def test_no_wrong_bit_at_the_proven_limit(name):
    dec = train.train(name, 64, 2 / 64, **FAST)
    assert dec.pulse >= 2
    assert wrong_bits(name, dec, 1, move=2, pulse=dec.pulse) == 0
    assert wrong_bits(name, dec, 2, move=2, pulse=dec.pulse) == 0


@pytest.mark.parametrize('name', ['nrz', 'manchester', 'miller'])
def test_the_limit_is_not_pessimistic(name):
    dec = train.train(name, 64, 2 / 64, **FAST)
    assert wrong_bits(name, dec, 1, move=2, pulse=dec.pulse + 8) > 5


@pytest.mark.parametrize('name,cpb', [('manchester', 12), ('nrz', 20), ('fm0', 37.5), ('nrz', 400)])
def test_other_bit_lengths(name, cpb):
    # one clock of edge movement, and one more because an edge can fall between two clocks
    dec = train.train(name, cpb, max(2 / cpb, 1 / 32), **FAST)
    for seed in range(3):
        assert wrong_bits(name, dec, seed, n=99 if cpb > 99 else 163, move=1, pulse=max(0, dec.pulse)) == 0


@pytest.mark.parametrize('error', [-0.003, 0.003])
def test_with_clock_recovery(error):
    """The sender's clock is 0.3% off, edges move, and pulses pull the bit clock. The proof needs
    an edge that the clock can follow between two pulses, so they are 9 bits apart here."""
    sjw = 2 / 64
    dec = train.train('manchester', 64, 4 / 64, sjw=sjw, pulse_edges=2, **FAST)
    assert dec.pulse >= 5
    assert wrong_bits('manchester', dec, 3, n=323, move=1, pulse=dec.pulse, every=9,
                      true_cpb=64 * (1 + error), sjw=sjw, soft=True) == 0


def test_learning_from_a_recording():
    """400 known bits are enough to find the shapes of the code, without its description."""
    rng = random.Random(4)
    for name in ('manchester', 'miller', 'cmi'):
        bits = [rng.getrandbits(1) for _ in range(400)]
        wave, _ = waveform(train.CODES[name], bits, 64, rng, move=3)
        ctx, share, shift = train.learn(wave[40:], 64, bits)
        assert share > .9 and shift == 0
        dec = train.train(ctx, 64, 2 / 64, **FAST)
        assert wrong_bits(name, dec, 5, move=2, pulse=dec.pulse) == 0


def test_measure_checks_a_description():
    rng = np.random.default_rng(6)
    bits = rng.integers(0, 2, 400)
    c = train.encode(train.CODES['fm0'], bits)
    wave = np.repeat(c, 8)
    rise = np.flatnonzero(np.diff(wave) == 1) + 1
    for k in range(6):                                          # rising edges 6 clocks late
        wave[rise + k] = 0
    fit, late, edge = train.measure('fm0', wave, 64, bits)
    assert abs(late - 6 / 64) < .01 and edge < .01
    assert train.measure('fm0', np.repeat(c, 8), 64, bits)[0] > .95
    assert train.measure('manchester', np.repeat(c, 8), 64, bits)[0] < .5


# ------------------------------------------------------------------ frame repair
def test_repair_unit_against_polynomial_division():
    """Random CRCs: the unit finds the wrong bits whenever they are among the four doubtful ones."""
    rng = random.Random(7)
    repaired = 0
    for _ in range(400):
        width = rng.choice([5, 8, 12, 15, 16])
        poly = rng.getrandbits(width) | 1
        n, pair = rng.randint(width + 5, 120), rng.getrandbits(1)
        sent = [rng.getrandbits(1) for _ in range(n)]
        weak = sorted(rng.sample(range(n - 1), rng.randint(1, 6)))
        bad = set(rng.sample(weak, rng.randint(0, min(3, len(weak)))))
        doubts = {p: rng.randint(0, 20) for p in weak}
        got = list(sent)
        for p in bad:
            got[p] ^= 1
            if pair:
                got[p + 1] ^= 1
        u = Repair(True)
        common = dict(stuff=False, thr=25, pair=pair, width=width, poly=poly)
        u.cycle(init=True, go=False, bit=False, doubt=0, syndrome=0, **common)
        for p in range(n):
            u.cycle(init=False, go=False, bit=True, doubt=doubts.get(p, 40), syndrome=0, **common)
        syn = crc_bits(got, poly, width) ^ crc_bits(sent, poly, width)
        u.cycle(init=False, go=True, bit=False, doubt=0, syndrome=syn, **common)
        for _ in range(isa.FIX_CYCLES - 1):
            u.cycle(init=False, go=False, bit=False, doubt=0, syndrome=0, **common)
        assert not u.busy
        fixed, k = hostlib.repair(got, u.word())
        if u.found:                                             # whatever it found fits the CRC
            assert crc_bits(fixed, poly, width) == crc_bits(sent, poly, width)
            repaired += fixed == sent and k > 0
        kept = sorted(weak, key=lambda p: (doubts[p], p))[:4]
        if bad <= set(kept) and len(weak) <= 4:
            assert u.found
    assert repaired > 150


def can_bits(rng, n):
    b = can_frame_bits(rng.randrange(2048), [rng.randrange(256) for _ in range(n)])
    c = crc_bits(b, 0x4599, 15)
    return b + [(c >> (14 - i)) & 1 for i in range(15)]


def can_words_to_bits(words, n):
    bits = [(words[0] >> (14 - i)) & 1 for i in range(15)]
    m = n - 15
    for i, w in enumerate(words[1:]):
        k = min(32, m - 32 * i)
        bits += [(w >> (k - 1 - j)) & 1 for j in range(k)]
    return bits


def run_can(frames):
    """frames: list of sample lists. Returns [(words, frame flag)]."""
    image = asm.assemble_file(os.path.join(EX, 'can_rx_repair.tla'))
    eng = Engine()
    eng.load(image)
    eng.write_reg(*image['start'])
    out = []
    for wave in frames:
        words = []
        eng.write_reg(isa.G_EVT, 0)
        for v in [1] * 300 + wave + [1] * 900:
            eng.step(v, 0)
            if eng.lanes[0].rxf:
                words.append(eng.lanes[0].rxf.pop(0))
        out.append((words, bool(eng.evt & 0x10)))
    return out


def weak_bits(line, cpb, rng, k):
    """Samples of `line` with k bits that look slightly more like their opposite."""
    wave = [b for b in line for _ in range(cpb)]
    for p in rng.sample(range(25, len(line) - 1), k):
        for i in range(cpb // 2 - 5, cpb - 8):
            wave[p * cpb + i] ^= 1
    return wave


def test_can_frames_are_repaired():
    rng = random.Random(8)
    sent = [can_bits(rng, n) for n in (0, 1, 4, 8, 8, 2)]
    got = run_can([[v for v in stuff(b, 5, True) for _ in range(60)] for b in sent])
    for b, (words, ok) in zip(sent, got):                       # a clean frame needs no repair
        assert ok and words[-1] == 0xFFFFFFFF and can_words_to_bits(words[:-1], len(b)) == b
    repaired = 0
    got = run_can([weak_bits(stuff(b, 5, True), 60, rng, 1 + i % 2) for i, b in enumerate(sent)])
    for b, (words, ok) in zip(sent, got):
        if ok:                                                  # a changed stuff bit cannot be repaired
            bits, k = hostlib.repair(can_words_to_bits(words[:-1], len(b)), words[-1])
            assert bits == b and k > 0
            repaired += 1
    assert repaired >= 3


def test_usb_packet_is_repaired():
    rng = random.Random(9)
    image = asm.assemble_file(os.path.join(EX, 'usb_ls_rx_repair.tla'))
    eng = Engine()
    eng.load(image)
    eng.write_reg(*image['start'])
    for weak in (None, 41, 60):
        data = [0x80, 0xC3] + [rng.randrange(0, 256, 5) for _ in range(8)]
        crc = usb_crc16(data[2:])
        bits = [(b >> i) & 1 for b in data for i in range(8)] + [(crc >> i) & 1 for i in range(16)]
        level, line = 1, []
        for b in stuff(bits, 6, False):
            level = level if b else 1 - level
            line.append(level)
        dm = [v for v in line for _ in range(40)]
        if weak:
            for i in range(13, 35):
                dm[weak * 40 + i] ^= 1
        words = []
        eng.write_reg(isa.G_EVT, 0)
        for v in [(1, 0)] * 200 + [(v, 1 - v) for v in dm] + [(0, 0)] * 80 + [(1, 0)] * 200:
            eng.step(0, v[0] | (v[1] << 1))
            if eng.lanes[0].rxf:
                words.append(eng.lanes[0].rxf.pop(0))
        assert eng.evt & 3 == 1
        n = 0xFFFF - (words[-1] & 0xFFFF)
        raw = ''.join(f'{w:032b}'[::-1] for w in words[1:1 + n // 32])
        raw += f'{words[1 + n // 32]:032b}'[::-1][32 - n % 32:] if n % 32 else ''
        fixed, k = hostlib.repair([int(c) for c in raw], words[-2])
        assert [(words[0] >> (16 + i)) & 1 for i in range(16)] == bits[:16]
        assert fixed == bits[16:] and k == (1 if weak else 0)


def test_repair_is_in_lane_0_only():
    with pytest.raises(asm.AsmError, match='only lane 0'):
        asm.assemble_text('.lane 1 x\n.repair 20\nnop\n')
    eng = Engine()
    image = asm.assemble_text('.lane 1 x\n.set_pins 0 1\n.pad uo0 0\n crc init\n crc fix [16]\n'
                              ' jmp fixed, no\n set pins, 1\nno: jmp no\n')
    eng.load(image)
    eng.write_reg(*image['start'])
    assert eng.run(40, trace=[])[-1][0] == 1
