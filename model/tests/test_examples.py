"""Run every example program on the golden model and check the pins against
independent reference encoders/decoders (tests/refs.py)."""

import os
import random

import pytest

from tle import isa
from tle.asm import assemble_file, assemble_text
from tle.model import Engine

from refs import (can_wire_bits, crc_bits, destuff_ones, lsb_bits, nrzi_decode, uart_decode,
                  uart_waveform, usb_crc16, usb_crc5)

EX = os.path.join(os.path.dirname(__file__), '..', '..', 'examples')
CLK = 60_000_000


def boot(*names, eng=None):
    eng = eng or Engine()
    mask = 0
    for nm in names:
        img = assemble_file(os.path.join(EX, nm))
        for addr, data in img['writes']:
            if addr == isa.G_CTRL:
                continue
            if isa.G_PADCFG <= addr < isa.G_PADCFG + 4:      # merge pad routing
                data |= eng.read_reg(addr)
            eng.write_reg(addr, data)
        mask |= img['start_mask']
    eng.write_reg(isa.G_CTRL, mask | (mask << 4))
    return eng


def push(eng, lane, *words):
    for w in words:
        eng.write_reg(isa.lane_addr(lane, isa.L_TXF), w)


def bit(v, i):
    return (v >> i) & 1


def test_uart_tx():
    eng = boot('uart_tx.tla')
    data = [0x55, 0xA3, 0x00, 0xFF]
    push(eng, 0, *data)
    wave = []
    for _ in range(1200):
        uo, _, _ = eng.step()
        wave.append(bit(uo, 0))
    assert uart_decode(wave[5:], 20) == data
    # bit-exact timing: every transition lands on a 20-cycle grid (+/- 1 for NCO rounding)
    edges = [i for i in range(1, len(wave)) if wave[i] != wave[i - 1]]
    first = edges[1]
    for e in edges[1:]:
        assert min((e - first) % 20, 20 - (e - first) % 20) <= 1


@pytest.mark.parametrize('ppm', [-25000, 0, 20000])
def test_uart_rx_with_baud_error(ppm):
    eng = boot('uart_rx.tla')
    data = [0x00, 0xFF, 0x5A, 0x81, 0x3C]
    cpb = 20 * (1 + ppm / 1e6)
    wave = uart_waveform(data, cpb)
    got = []
    for v in wave:
        eng.step(ui_in=v)
        if (eng.read_reg(isa.lane_addr(1, isa.L_FSTAT)) >> 4) & 7:
            got.append(eng.poke_reg(isa.lane_addr(1, isa.L_RXF)) >> 24)
    assert got == data
    assert eng.evt & 1 == 0


def test_uart_loopback_both_lanes():
    eng = boot('uart_tx.tla', 'uart_rx.tla')
    data = list(range(0, 256, 37))
    push(eng, 0, *data[:4])
    got, sent = [], 4
    uo = 0
    for cyc in range(4000):
        uo, _, _ = eng.step(ui_in=bit(uo, 0) | 0x01 if cyc < 3 else bit(uo, 0))
        if sent < len(data) and (eng.read_reg(isa.lane_addr(0, isa.L_FSTAT)) & 7) < 4:
            push(eng, 0, data[sent])
            sent += 1
        if (eng.read_reg(isa.lane_addr(1, isa.L_FSTAT)) >> 4) & 7:
            got.append(eng.poke_reg(isa.lane_addr(1, isa.L_RXF)) >> 24)
    assert got == data


def test_spi_master_loopback():
    eng = boot('spi_master.tla')
    data = [0xA5, 0x3C, 0xFF, 0x01]
    push(eng, 2, *[d << 24 for d in data])
    uo = 0
    sck = []
    for _ in range(400):
        mosi = bit(uo, 2)
        uo, _, _ = eng.step(ui_in=mosi << 1)
        sck.append(bit(uo, 1))
    got = []
    while (eng.read_reg(isa.lane_addr(2, isa.L_FSTAT)) >> 4) & 7:
        got.append(eng.poke_reg(isa.lane_addr(2, isa.L_RXF)) & 0xFF)
    assert got == data
    rises = [i for i in range(1, len(sck)) if sck[i] and not sck[i - 1]]
    assert len(rises) == 32
    assert all(b - a == 8 for a, b in zip(rises, rises[1:8]))


def test_ws2812_timing():
    eng = boot('ws2812.tla')
    colours = [0xFF0055, 0x0F0F0F]
    push(eng, 1, *[c << 8 for c in colours])
    wave = []
    for _ in range(80 * 50):
        uo, _, _ = eng.step()
        wave.append(bit(uo, 3))
    highs, i = [], 0
    while i < len(wave):
        if wave[i]:
            j = i
            while j < len(wave) and wave[j]:
                j += 1
            highs.append(j - i)
            i = j
        i += 1
    bits = [1 if h > 37 else 0 for h in highs]
    exp = [(c >> (23 - k)) & 1 for c in colours for k in range(24)]
    assert bits == exp
    assert set(highs) <= {24, 25, 26, 49, 50, 51}


def test_joybus_open_drain():
    eng = boot('joybus.tla')
    push(eng, 0, 0x96 << 24)
    low = []
    for _ in range(60 * 40):
        _, uio, oe = eng.step()
        assert bit(uio, 0) == 0                 # open drain never drives high
        low.append(bit(oe, 0))
    pulses, i = [], 0
    while i < len(low):
        if low[i]:
            j = i
            while j < len(low) and low[j]:
                j += 1
            pulses.append(j - i)
            i = j
        i += 1
    got = [1 if p < 120 else 0 for p in pulses]
    assert got == [(0x96 >> (7 - k)) & 1 for k in range(8)]


def run_can(inject=None, cycles=60 * 140, ident=0x123, data=(0xAB, 0xCD)):
    eng = boot('can_tx.tla')
    frame = can_wire_bits(ident, list(data))[0]
    from refs import can_frame_bits
    raw = can_frame_bits(ident, list(data))
    words = [((len(raw) - 1) << 16)]
    padded = raw + [0] * (-len(raw) % 32)
    for k in range(0, len(padded), 32):
        words.append(int(''.join(map(str, padded[k:k + 32])), 2))
    push(eng, 0, *words[:4])
    rest = words[4:]
    uo, bus = 0xFF, []
    sof = None
    for cyc in range(cycles):
        tx = bit(uo, 0)
        line = tx
        if sof is not None and inject:
            line &= inject(cyc - sof)
        if sof is None and cyc > 5 and tx == 0:
            sof = cyc
        bus.append(line)
        uo, _, _ = eng.step(ui_in=line)
        if rest and (eng.read_reg(isa.lane_addr(0, isa.L_FSTAT)) & 7) < 4:
            push(eng, 0, rest.pop(0))
    return eng, bus, sof, frame


def sample_bits(wave, start, period, count, frac=0.5):
    return [wave[int(start + (k + frac) * period)] for k in range(count)]


def test_can_frame_stuffing_crc_ack():
    ack_at = None

    def ack(t):
        return 0 if ack_at <= t < ack_at + 60 else 1

    frame, crc = can_wire_bits(0x123, [0xAB, 0xCD])
    ack_at = (len(frame) + 1) * 60                     # SOF..CRC stuffed, then delimiter
    eng, bus, sof, frame = run_can(inject=ack)
    got = sample_bits(bus, sof, 60, len(frame) + 10)
    assert got[:len(frame)] == frame                    # stuffing and CRC-15 match the reference
    assert got[len(frame)] == 1                         # CRC delimiter
    assert got[len(frame) + 1] == 0                     # ACK slot (driven by the other node)
    assert got[len(frame) + 2:] == [1] * 8              # ACK delimiter + EOF
    assert bit(eng.evt, 2) == 1 and bit(eng.evt, 3) == 0 and bit(eng.evt, 1) == 0


def test_can_arbitration_lost():
    frame, _ = can_wire_bits(0x123, [0xAB, 0xCD])
    k = frame.index(1, 1)                               # first recessive bit after SOF

    def other(t):
        return 0 if k * 60 <= t < (k + 1) * 60 else 1

    eng, bus, sof, _ = run_can(inject=other)
    assert bit(eng.evt, 1) == 1                         # arbitration lost flag
    assert bit(eng.evt, 2) == 0
    after = bus[sof + (k + 2) * 60: sof + (k + 20) * 60]
    assert all(after)                                   # we stopped driving dominant


def test_usb_ls_packet():
    eng = boot('usb_ls_tx.tla')
    payload = [0x01, 0x02, 0xFF, 0xFF, 0xFF]            # long runs of ones force stuffing
    crc = usb_crc16(payload)
    pkt = [0x80, 0xC3] + payload + [crc & 0xFF, crc >> 8]
    bits = lsb_bits(pkt)
    words = [len(bits) - 1]
    for k in range(0, len(bits), 32):
        chunk = bits[k:k + 32]
        words.append(sum(b << i for i, b in enumerate(chunk)))
    push(eng, 1, *words[:4])
    rest = words[4:]
    dm, dp = [], []
    for _ in range(40 * 110):
        _, uio, oe = eng.step()
        dm.append(bit(uio, 0))
        dp.append(bit(uio, 1))
        if rest and (eng.read_reg(isa.lane_addr(1, isa.L_FSTAT)) & 7) < 4:
            push(eng, 1, rest.pop(0))
    # the lane first drives idle J (D- high); the packet starts at the next transition
    edges = [i for i in range(1, len(dm)) if dm[i] != dm[i - 1]]
    start = edges[1]
    levels = []
    k = 0
    while True:
        i = int(start + (k + 0.5) * 40)
        if dm[i] == 0 and dp[i] == 0:
            break
        assert dm[i] != dp[i]
        levels.append(dm[i])
        k += 1
    decoded = destuff_ones(nrzi_decode(levels, 1), 6)
    assert decoded == bits
    assert len(levels) > len(bits)                      # stuff bits were inserted
    i = int(start + (k + 0.5) * 40)
    assert (dm[i], dp[i]) == (0, 0)                     # two bit times of SE0
    i = int(start + (k + 2.5) * 40)
    assert (dm[i], dp[i]) == (1, 0)                     # then J


def test_manchester():
    eng = boot('manchester_tx.tla')
    word = 0xC5A39F01
    push(eng, 2, word)
    wave = []
    for _ in range(6 * 40):
        uo, _, _ = eng.step()
        wave.append(bit(uo, 4))
    # bit 0 is a 1 (low then high) and the line idles low, so the first edge is mid-bit
    start = next(i for i in range(1, len(wave)) if wave[i] != wave[i - 1]) - 3
    first_half = sample_bits(wave, start, 6, 32, 0.25)
    second_half = sample_bits(wave, start, 6, 32, 0.75)
    assert all(a != b for a, b in zip(first_half, second_half))
    assert second_half == [(word >> k) & 1 for k in range(32)]   # 1 = low->high


def test_ps2_rx():
    eng = boot('ps2_rx.tla')
    byte = 0x1C
    parity = 1 - (bin(byte).count('1') & 1)
    frame = [0] + [(byte >> i) & 1 for i in range(8)] + [parity, 1]
    clk, dat = [], []
    for b in frame:                 # data changes while CLK is high, sampled on the falling edge
        clk += [1] * 20 + [0] * 20
        dat += [b] * 40
    clk += [1] * 50
    dat += [1] * 50
    for c, d in zip(clk, dat):
        eng.step(uio_in=(c << 2) | (d << 3))
    w = eng.poke_reg(isa.lane_addr(0, isa.L_RXF))
    assert (w >> 22) & 0xFF == byte
    assert (w >> 30) & 1 == parity and (w >> 21) & 1 == 0 and (w >> 31) & 1 == 1


# ------------------------------------------------------------------ chain primitives
from test_lockstep import CRC_RX_PROG as CRC_RX


@pytest.mark.parametrize('name,poly,width,init,res,bits', [
    ('usb-crc16', 0x8005, 16, 'ones', 0x800D,
     lsb_bits([0x00, 0x01, 0x02, 0x03]) + [(usb_crc16([0, 1, 2, 3]) >> i) & 1 for i in range(16)]),
    ('usb-crc5', 0x05, 5, 'ones', 0x0C,
     [(0x3A5 >> i) & 1 for i in range(11)] + [(usb_crc5(0x3A5, 11) >> i) & 1 for i in range(5)]),
    ('can-crc15', 0x4599, 15, 'zeros', 0x0,
     [1, 0, 1, 1, 0, 0, 1, 0, 1, 1, 1, 0, 1] +
     [(crc_bits([1, 0, 1, 1, 0, 0, 1, 0, 1, 1, 1, 0, 1], 0x4599, 15) >> (14 - i)) & 1
      for i in range(15)]),
])
def test_crc_residue_on_rx(name, poly, width, init, res, bits):
    src = CRC_RX.format(poly=poly, width=width, init=init, res=res, nbits_m1=len(bits) - 1)
    img = assemble_text(src)
    eng = Engine()
    eng.load(img)
    eng.write_reg(*img['start'])
    wave = [1] * 7
    for b in [0] + bits:
        wave += [b] * 20
    wave += [1] * 30
    for v in wave:
        eng.step(ui_in=v)
    assert bit(eng.evt, 4) == 1 and bit(eng.evt, 5) == 0, name
    # corrupt one bit: the residue check must fail
    eng = Engine()
    eng.load(img)
    eng.write_reg(*img['start'])
    bad = list(bits)
    bad[3] ^= 1
    wave = [1] * 7
    for b in [0] + bad:
        wave += [b] * 20
    wave += [1] * 30
    for v in wave:
        eng.step(ui_in=v)
    assert bit(eng.evt, 4) == 0 and bit(eng.evt, 5) == 1, name


def test_dpll_tracks_clock_offset():
    """A 2% fast transmitter, 2000 bits of alternating data: without soft sync the receiver
    slips; with soft sync (SJW) it locks."""
    def run(soft):
        src = f"""
.tick 3000000
.sample 50%
.sjw 12%
.window 49%
.decoder nrz
.tap 0 ui0
.sync_pin 0 both
.in_shift left auto 32
    {'sync soft' if soft else 'nop'}
loop:
    in dec, 1
    jmp loop
"""
        img = assemble_text(src)
        eng = Engine()
        eng.load(img)
        eng.write_reg(*img['start'])
        rnd = random.Random(1)
        bits = [rnd.randint(0, 1) | (k % 3 == 0) for k in range(600)]
        bits = [b if k % 2 else 1 - b for k, b in enumerate(bits)]
        wave = [1] * 3
        acc = 0.0
        for b in bits:
            acc += 20 * 0.98
            n = int(acc)
            acc -= n
            wave += [b] * n
        got = []
        for v in wave:
            eng.step(ui_in=v)
            while (eng.read_reg(isa.lane_addr(0, isa.L_FSTAT)) >> 4) & 7:
                w = eng.poke_reg(isa.lane_addr(0, isa.L_RXF))
                got += [(w >> (31 - i)) & 1 for i in range(32)]
        return bits, got

    bits, got = run(True)
    s = ''.join(map(str, bits))
    g = ''.join(map(str, got))
    assert g[10:500] in s
    bits, got = run(False)
    g = ''.join(map(str, got))
    assert g[10:500] not in ''.join(map(str, bits))


def test_host_port_spi_roundtrip():
    """Load and read registers through the 4-pin SPI host port at the pin level."""
    from host import SpiHost
    eng = Engine()
    host = SpiHost(eng, half_period=6)
    host.write(isa.lane_addr(2, isa.L_MATCH0), [0xDEADBEEF, 0x12345678])
    assert host.read(isa.G_ID, 1) == [isa.ID_VALUE]
    assert host.read(isa.lane_addr(2, isa.L_MATCH0), 2) == [0xDEADBEEF, 0x12345678]
