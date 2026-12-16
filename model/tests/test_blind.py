"""Phase D5 "blind protocol" exercise: protocols the chip was not designed for, written only
from public documentation (see docs/blind.md). Each program is checked against a reference
decoder in buses.py written from the same documentation."""

from tle import isa

from buses import (dshot_decode, dshot_frame, sent_crc4, sent_decode, wiegand26,
                   wiegand_waveform)
from test_examples import boot
from test_protocols import Fifo, boot_at


def test_dshot600_frames():
    eng = boot('blind/dshot600.tla')
    sent = [dshot_frame(48), dshot_frame(1046, 1), dshot_frame(2047)]
    fifo = Fifo(eng, 0, [f << 16 for f in sent])
    wave = []
    for _ in range(6000):
        fifo.service()
        uo, _, _ = eng.step()
        wave.append(uo & 1)
    frames, widths, periods = dshot_decode(wave, 60)
    assert frames == sent
    for f in frames:                                      # checksum, computed independently
        v = f >> 4
        assert (v ^ (v >> 4) ^ (v >> 8)) & 0xF == f & 0xF
    assert all(36 <= w <= 39 or 73 <= w <= 77 for w in widths), sorted(set(widths))
    assert all(99 <= p <= 101 for p in periods)          # 1.67 us bit period


def sent_pulses(status, data, pause):
    return [56, 12 + status] + [12 + d for d in data] + [12 + sent_crc4(data), pause]


def test_sent_frames():
    eng = boot_at('blind/sent_tx.tla', 6e6)               # 18 cycles per 3 us tick
    f1 = (0, [0x1, 0x2, 0x3, 0xA, 0xB, 0xC])
    f2 = (0x8, [0xF, 0x0, 0x8, 0x7, 0x5, 0x5])
    pulses = sent_pulses(*f1, 100) + sent_pulses(*f2, 100)
    words = [sum(p << (8 * i) for i, p in enumerate(pulses[k:k + 4]))
             for k in range(0, len(pulses), 4)]
    fifo = Fifo(eng, 2, words)
    wave = []
    for _ in range(sum(pulses) * 18 + 2000):
        fifo.service()
        uo, _, _ = eng.step()
        wave.append((uo >> 4) & 1)
    frames, lows = sent_decode(wave, 18)
    assert frames[0] == (f1[0], f1[1], sent_crc4(f1[1]), 100)
    assert frames[1][:3] == (f2[0], f2[1], sent_crc4(f2[1]))
    assert all(4.8 <= lo <= 5.2 for lo in lows)           # every pulse is 5 ticks low


def test_wiegand26_rx():
    eng = boot('blind/wiegand_rx.tla')
    cards = [(123, 4567), (255, 0xBEEF)]
    frames = [wiegand26(f, c) for f, c in cards]
    fifo = Fifo(eng, 1, [25, 25])
    for d0, d1 in wiegand_waveform(frames):
        fifo.service()
        eng.step(uio_in=(d0 << 5) | (d1 << 6))
    fifo.service()
    expect = [sum(b << (25 - i) for i, b in enumerate(bits)) for bits in frames]
    assert fifo.rx == expect
    for w, (f, c) in zip(fifo.rx, cards):                 # decode as an access panel would
        assert (w >> 17) & 0xFF == f and (w >> 1) & 0xFFFF == c
        assert bin(w >> 13).count('1') % 2 == 0           # even parity, first 13 bits
        assert bin(w & 0x1FFF).count('1') % 2 == 1        # odd parity, last 13 bits
