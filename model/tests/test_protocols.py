"""Phase D protocol programs, run on the golden model against the independent device
models in tests/buses.py (and reference encoders in tests/refs.py)."""

import pytest

from tle import isa

from buses import I2cTarget, JtagTap, SwdTarget, parity
from test_examples import boot


class Fifo:
    """Keeps a lane's TX FIFO topped up from a list of words and drains its RX FIFO."""

    def __init__(self, eng, lane, words=()):
        self.eng, self.lane = eng, lane
        self.tx = list(words)
        self.rx = []

    def service(self):
        fstat = isa.lane_addr(self.lane, isa.L_FSTAT)
        while self.tx and (self.eng.read_reg(fstat) & 7) < isa.FIFO_DEPTH:
            self.eng.write_reg(isa.lane_addr(self.lane, isa.L_TXF), self.tx.pop(0))
        while (self.eng.read_reg(fstat) >> 4) & 7:
            self.rx.append(self.eng.poke_reg(isa.lane_addr(self.lane, isa.L_RXF)))


def pulses(trace, level):
    """Lengths of complete runs of `level` (runs touching either end are dropped)."""
    runs, i = [], 0
    while i < len(trace) and trace[i] == level:
        i += 1
    while i < len(trace):
        if trace[i] == level:
            j = i
            while j < len(trace) and trace[j] == level:
                j += 1
            if j < len(trace):
                runs.append(j - i)
            i = j
        else:
            i += 1
    return runs


# =========================================================================== I2C
def i2c_word(byte=0xFF, start=False, stop=False, ack=1, nodata=False):
    return (start << 31) | (stop << 30) | (nodata << 29) | (byte << 21) | (ack << 20)


def i2c_run(words, tgt, n_rx, tail=600, limit=60000):
    eng = boot('i2c_controller.tla')
    fifo = Fifo(eng, 0, words)
    bus, scl_trace, sda_trace = 3, [], []
    end = None
    for cyc in range(limit):
        fifo.service()
        _, uio, oe = eng.step(uio_in=bus)
        assert uio & 3 == 0, 'open drain must never drive SDA or SCL high'
        scl = 0 if (oe >> 1) & 1 or tgt.scl_low else 1
        sda = 0 if oe & 1 or tgt.sda_low else 1
        tgt.step(scl, sda)
        bus = sda | (scl << 1)
        scl_trace.append(scl)
        sda_trace.append(sda)
        if end is None and len(fifo.rx) >= n_rx and not fifo.tx:
            end = cyc + tail
        if end is not None and cyc >= end:
            break
    assert len(fifo.rx) == n_rx, f'{len(fifo.rx)} RX words, expected {n_rx}'
    return fifo.rx, scl_trace, sda_trace


def test_i2c_write_then_read_with_repeated_start():
    tgt = I2cTarget(0x50)
    words = [i2c_word(0xA0, start=True), i2c_word(0x10), i2c_word(0x5A),
             i2c_word(0xC3, stop=True),
             i2c_word(0xA0, start=True), i2c_word(0x10),
             i2c_word(0xA1, start=True), i2c_word(ack=0), i2c_word(ack=1, stop=True)]
    rx, scl, sda = i2c_run(words, tgt, 9)
    assert tgt.log == [('S',), ('A', 0xA0, True), ('W', 0x10), ('W', 0x5A), ('W', 0xC3), ('P',),
                       ('S',), ('A', 0xA0, True), ('W', 0x10),
                       ('S',), ('A', 0xA1, True), ('R', 0x5A, 0), ('R', 0xC3, 1), ('P',)]
    assert tgt.mem[0x10:0x12] == bytes([0x5A, 0xC3])
    # writes: the byte echoed back and ACK = 0; reads: the data and our own ACK/NACK bit
    assert [(w >> 1, w & 1) for w in rx] == [(0xA0, 0), (0x10, 0), (0x5A, 0), (0xC3, 0),
                                             (0xA0, 0), (0x10, 0), (0xA1, 0),
                                             (0x5A, 0), (0xC3, 1)]
    # SCL timing: low 2 quarters (40 cycles each), high 2 quarters plus the sense latency
    highs, lows = pulses(scl, 1), pulses(scl, 0)
    assert min(lows) >= 78, lows                      # tLOW >= 1.3 us (fast mode)
    assert min(highs) >= 78, highs                    # tHIGH >= 0.6 us, with margin
    assert sorted(highs)[len(highs) // 2] <= 100, highs   # data bits: 2 quarters + latency
    rises = [i for i in range(1, len(scl)) if scl[i] and not scl[i - 1]]
    assert min(b - a for a, b in zip(rises, rises[1:])) >= 150     # f_SCL <= 400 kHz


def test_i2c_start_stop_conditions():
    tgt = I2cTarget(0x50)
    rx, scl, sda = i2c_run([i2c_word(0xA0, start=True), i2c_word(0x00, stop=True)], tgt, 2)
    # SDA changes only while SCL is low, except once at START (falls) and once at STOP (rises)
    changes_high = [i for i in range(1, len(scl)) if sda[i] != sda[i - 1] and scl[i] and scl[i - 1]]
    assert len(changes_high) == 2
    starts = [i for i in range(1, len(scl)) if scl[i] and scl[i - 1] and sda[i - 1] and not sda[i]]
    stops = [i for i in range(1, len(scl)) if scl[i] and scl[i - 1] and not sda[i - 1] and sda[i]]
    assert len(starts) == 1 and len(stops) == 1
    assert tgt.log[0] == ('S',) and tgt.log[-1] == ('P',)


def test_i2c_nack_then_stop_only():
    tgt = I2cTarget(0x50)
    words = [i2c_word(0x42 << 1, start=True), i2c_word(nodata=True, stop=True)]
    rx, _, _ = i2c_run(words, tgt, 1)
    assert rx == [((0x42 << 1) << 1) | 1]               # nobody answered: ACK bit = 1
    assert tgt.log == [('S',), ('A', 0x84, False), ('P',)]


def test_i2c_clock_stretching():
    tgt = I2cTarget(0x50, stretch=500)
    words = [i2c_word(0xA0, start=True), i2c_word(0x20), i2c_word(0x99, stop=True)]
    rx, scl, _ = i2c_run(words, tgt, 3, tail=1500)
    assert tgt.stretches == 3
    assert tgt.mem[0x20] == 0x99 and all(w & 1 == 0 for w in rx)
    assert max(pulses(scl, 0)) >= 500                   # the target really held SCL low
    assert min(pulses(scl, 1)) >= 78                    # and every high phase stayed full


# =========================================================================== JTAG
def jtag_reset():
    return [(1, 0)] * 5 + [(0, 0)]                      # Test-Logic-Reset, then Run-Test/Idle


def jtag_scan(ir, bits):
    """From Run-Test/Idle: shift `bits` (LSB first) through IR or DR, back to Run-Test/Idle.
    Returns the (tms, tdi) cycles and the indexes of the cycles whose TDO is the data."""
    pre = [(1, 0), (1, 0), (0, 0), (0, 0)] if ir else [(1, 0), (0, 0), (0, 0)]
    shift = [(0, b) for b in bits[:-1]] + [(1, bits[-1])]
    return pre + shift + [(1, 0), (0, 0)], list(range(len(pre), len(pre) + len(bits)))


def lsb(v, n):
    return [(v >> i) & 1 for i in range(n)]


def from_lsb(bits):
    return sum(b << i for i, b in enumerate(bits))


def jtag_words(cycles):
    cycles = cycles + [(0, 0)] * (-len(cycles) % 16)    # pad in Run-Test/Idle
    words = []
    for k in range(0, len(cycles), 16):
        words.append(sum((tdi | (tms << 1)) << (2 * i)
                         for i, (tms, tdi) in enumerate(cycles[k:k + 16])))
    return words


def jtag_run(cycles, tap):
    eng = boot('jtag.tla')
    words = jtag_words(cycles)
    fifo = Fifo(eng, 0, words)
    tdo, tck = 1, []
    for _ in range(len(words) * 16 * 60 + 400):
        fifo.service()
        uo, _, _ = eng.step(ui_in=tdo)
        tck.append(uo & 1)
        tdo = tap.step(uo & 1, (uo >> 2) & 1, (uo >> 1) & 1)
        if len(fifo.rx) == len(words):
            break
    assert len(fifo.rx) == len(words)
    return [(w >> (16 + i)) & 1 for w in fifo.rx for i in range(16)], tck


def test_jtag_idcode_user_register_and_bypass():
    tap = JtagTap(idcode=0x4BA00477)
    seq, reads = jtag_reset(), []

    def scan(ir, bits):
        cyc, idx = jtag_scan(ir, bits)
        reads.append([len(seq) + i for i in idx])
        seq.extend(cyc)

    scan(False, [0] * 32)                               # IDCODE is selected after reset
    scan(True, lsb(JtagTap.USER, 4))
    scan(False, lsb(0xCAFEF00D, 32))
    scan(False, lsb(0x12345678, 32))
    scan(True, lsb(JtagTap.BYPASS, 4))
    pattern = [1, 0, 1, 1, 0, 0, 1, 1]
    scan(False, pattern)
    tdo, tck = jtag_run(seq, tap)
    got = [[tdo[i] for i in r] for r in reads]
    assert from_lsb(got[0]) == 0x4BA00477
    assert got[1] == [1, 0, 0, 0]                       # IR capture pattern ...0001
    assert from_lsb(got[2]) == 0                        # USER register starts at 0
    assert from_lsb(got[3]) == 0xCAFEF00D               # and returns what was written
    assert got[5] == [0] + pattern[:-1]                 # BYPASS: one-cycle delay
    assert tap.user == 0x12345678
    assert ('IR', JtagTap.USER) in tap.log and ('IR', JtagTap.BYPASS) in tap.log
    rises = [i for i in range(1, len(tck)) if tck[i] and not tck[i - 1]]
    assert all(b - a in (59, 60, 61) for a, b in zip(rises[1:], rises[2:20]))   # TCK 1 MHz


# =========================================================================== SWD
def swd_w(n, value):
    return [(n - 1), value & ((1 << n) - 1)]


def swd_r(n):
    return [(n - 1) | 32]


def swd_request(ap, rnw, a):
    a2, a3 = (a >> 2) & 1, (a >> 3) & 1
    bits = [1, ap, rnw, a2, a3, ap ^ rnw ^ a2 ^ a3, 0, 1]
    return from_lsb(bits)


def swd_line_reset():
    return swd_w(32, 0xFFFFFFFF) + swd_w(24, 0xFFFFFF) + swd_w(8, 0)


def swd_read_cmds(ap, a):
    """request, then turnaround + ACK (4 bits), data (32), parity + turnaround (2)."""
    return swd_w(8, swd_request(ap, 1, a)) + swd_r(4) + swd_r(32) + swd_r(2)


def swd_write_cmds(ap, a, v):
    """request, then turnaround + ACK + turnaround (5 bits), data (32), parity, idle."""
    return (swd_w(8, swd_request(ap, 0, a)) + swd_r(5) + swd_w(32, v) + swd_w(1, parity(v))
            + swd_w(8, 0))


def swd_run(words, tgt, n_rx, tail=2500):
    eng = boot('swd.tla')
    fifo = Fifo(eng, 1, words)
    d, clk, end = 1, [], None
    for cyc in range(80000):
        fifo.service()
        uo, uio, oe = eng.step(uio_in=d << 2)
        host_oe = (oe >> 2) & 1
        assert not (host_oe and tgt.drive is not None), f'both ends drive SWDIO at cycle {cyc}'
        d = (uio >> 2) & 1 if host_oe else (1 if tgt.drive is None else tgt.drive)
        tgt.step((uo >> 3) & 1, d)
        clk.append((uo >> 3) & 1)
        if end is None and len(fifo.rx) >= n_rx and not fifo.tx:
            end = cyc + tail                            # let queued writes finish
        if end is not None and cyc >= end:
            break
    assert len(fifo.rx) == n_rx
    return fifo.rx, clk


def test_swd_dpidr_and_ctrl_stat():
    tgt = SwdTarget(idcode=0x2BA01477)
    words = (swd_line_reset() + swd_read_cmds(0, 0x0)
             + swd_write_cmds(0, 0x4, 0x50000000) + swd_read_cmds(0, 0x4))
    rx, clk = swd_run(words, tgt, 7)
    ack1 = (rx[0] >> 28) >> 1                           # first bit is the turnaround
    assert ack1 == SwdTarget.OK
    assert rx[1] == 0x2BA01477
    assert (rx[2] >> 30) & 1 == parity(0x2BA01477)
    ack2 = ((rx[3] >> 27) >> 1) & 7                     # turnaround, ACK, turnaround
    assert ack2 == SwdTarget.OK
    assert ((rx[4] >> 28) >> 1) == SwdTarget.OK
    assert rx[5] == 0xF0000000                          # power-up requests acknowledged
    assert (rx[6] >> 30) & 1 == parity(0xF0000000)
    assert tgt.log == [('LINE_RESET',), ('R', 0, 0x0, 0x2BA01477),
                       ('W', 0, 0x4, 0x50000000, True), ('R', 0, 0x4, 0xF0000000)]
    rises = [i for i in range(1, len(clk)) if clk[i] and not clk[i - 1]]
    assert all(b - a in (29, 30, 31) for a, b in zip(rises[1:], rises[2:20]))  # 2 MHz SWCLK


def test_swd_bad_parity_is_refused():
    tgt = SwdTarget()
    bad = swd_w(8, swd_request(0, 0, 0x4)) + swd_r(5) + swd_w(32, 0x50000000) + swd_w(1, 1)
    rx, _ = swd_run(swd_line_reset() + bad + swd_w(8, 0), tgt, 1)
    assert tgt.log[-1] == ('W', 0, 0x4, 0x50000000, False)
    assert tgt.ctrl == 0
