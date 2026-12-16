"""Phase D protocol programs, run on the golden model against the independent device
models in tests/buses.py (and reference encoders in tests/refs.py)."""

import os

from tle import isa
from tle.asm import assemble_file
from tle.model import Engine

import pytest

from buses import (I2cTarget, JtagTap, OneWireDevice, Ps2Device, SwdTarget, crc8_maxim,
                   nec_decode, parity, spi_controller_wave, usb_ls_waveform)
from refs import can_frame_bits, crc_bits, lsb_bits, stuff, usb_crc16
from test_examples import EX, boot


def boot_at(name, clock_hz):
    """Like boot(), with the program's tick rates computed for another clock frequency, so
    that slow protocols simulate in fewer cycles. Lane programs only count ticks, so the
    behaviour in ticks is the same as at 60 MHz."""
    img = assemble_file(os.path.join(EX, name), clock_hz)
    eng = Engine()
    eng.load(img)
    eng.write_reg(*img['start'])
    return eng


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


# =========================================================================== SPI target
def spi_target_run(transactions, replies):
    eng = boot('spi_target.tla')
    # boot() loads with ui_in = 0, i.e. CS_n low, so the lane starts out "selected" and its
    # first `pull noblock` would take a reply queued now. Deselect it first, as a real bus
    # with CS_n pulled up would be, and only then queue the replies.
    for _ in range(8):
        eng.step(ui_in=1 << 3)
    fifo = Fifo(eng, 2, [r << 24 for r in replies])
    fifo.service()                                      # replies queued before any edge
    wave, rises = spi_controller_wave(transactions)
    at = {r[0]: r[1:] for r in rises}
    miso = {}
    for cyc, (cs, sck, mosi) in enumerate(wave):
        uo, _, _ = eng.step(ui_in=(sck << 2) | (cs << 3) | (mosi << 4))
        if cyc in at:
            t, k, i = at[cyc]
            miso[(t, k)] = miso.get((t, k), 0) | (((uo >> 5) & 1) << (7 - i))
        fifo.service()
    return [w & 0xFF for w in fifo.rx], miso


def test_spi_target_transfers_and_deselect():
    rx, miso = spi_target_run([[0x12, 0x34, 0x56], [(0xF0, 4)], [0x99]], [0xA5, 0x3C, 0x81])
    assert rx == [0x12, 0x34, 0x56, 0x99]               # the 4-bit partial byte is dropped
    assert [miso[(0, k)] for k in range(3)] == [0xA5, 0x3C, 0x81]
    assert miso[(2, 0)] == 0x00                         # nothing queued: zeros


# =========================================================================== PS/2 host TX
def ps2_odd_parity(b):
    return 1 ^ (bin(b).count('1') & 1)


def ps2_tx_run(data, dev, clock_hz=6e6):
    eng = boot_at('ps2_host_tx.tla', clock_hz)
    fifo = Fifo(eng, 0, [b | (ps2_odd_parity(b) << 8) for b in data])
    bus, clk_trace, end = 0x0C, [], None
    for cyc in range(40000):
        fifo.service()
        _, uio, oe = eng.step(uio_in=bus)
        assert uio & 0x0C == 0, 'open drain must never drive high'
        clk = 0 if (oe >> 2) & 1 or dev.clk_low else 1
        data_l = 0 if (oe >> 3) & 1 or dev.data_low else 1
        dev.step(clk, data_l)
        bus = (clk << 2) | (data_l << 3)
        clk_trace.append((oe >> 2) & 1)
        if end is None and len(fifo.rx) == len(data) and not fifo.tx:
            end = cyc + 200
        if end is not None and cyc >= end:
            break
    return fifo.rx, clk_trace


def test_ps2_host_tx_with_ack():
    dev = Ps2Device(half=30, inhibit=590, start_delay=50)
    rx, host_clk = ps2_tx_run([0xED, 0x02], dev)        # "set LEDs", then the LED mask
    assert dev.log == [('RX', 0xED, True, True), ('RX', 0x02, True, True)]
    assert [w >> 31 for w in rx] == [0, 0]              # both acknowledged
    holds = pulses(host_clk, 1)                         # how long the host held CLK low
    assert len(holds) == 2 and min(holds) >= 600        # >= 100 us (600 cycles at 6 MHz)


def test_ps2_host_tx_without_ack():
    dev = Ps2Device(half=30, inhibit=590, start_delay=50, ack=False)
    rx, _ = ps2_tx_run([0xFF], dev)
    assert dev.log == [('RX', 0xFF, True, True)]
    assert rx[0] >> 31 == 1


# =========================================================================== 1-Wire
OW_ROM = bytes([0x28, 0x1D, 0x39, 0x31, 0x02, 0x00, 0x00])
OW_ROM += bytes([crc8_maxim(OW_ROM)])


def ow_byte(b):
    return b << 1


def ow_run(words, dev, n_rx, clock_hz=6e6):
    us = int(clock_hz / 1e6)
    eng = boot_at('onewire.tla', clock_hz)
    fifo = Fifo(eng, 1, words)
    line, master, end = 1, [], None
    for cyc in range(200000):
        fifo.service()
        _, uio, oe = eng.step(uio_in=line << 4)
        assert uio & 0x10 == 0, 'open drain must never drive high'
        line = 0 if (oe >> 4) & 1 or (dev is not None and dev.low) else 1
        if dev is not None:
            dev.step(line)
        master.append((oe >> 4) & 1)
        if end is None and len(fifo.rx) >= n_rx and not fifo.tx:
            end = cyc + 100 * us
        if end is not None and cyc >= end:
            break
    assert len(fifo.rx) == n_rx
    return fifo.rx, master


def test_onewire_read_rom():
    dev = OneWireDevice(OW_ROM, cycles_per_us=6)
    rx, master = ow_run([1, ow_byte(0x33)] + [ow_byte(0xFF)] * 8, dev, 10)
    assert rx[0] >> 31 == 0                             # presence pulse seen
    assert rx[1] >> 24 == 0x33                          # the command, read back off the wire
    assert bytes(w >> 24 for w in rx[2:]) == OW_ROM
    assert dev.log == [('RESET',), ('ROM', 0x33)]
    # master pulse widths at 6 cycles/us: write-1/read 6 us, write-0 60 us, reset 480 us
    for w in pulses(master, 1):
        assert 34 <= w <= 38 or 356 <= w <= 364 or 2870 <= w <= 2960, w


def test_onewire_write_and_read_scratchpad():
    dev = OneWireDevice(OW_ROM, cycles_per_us=6)
    words = ([1, ow_byte(0xCC), ow_byte(0x4E), ow_byte(0x11), ow_byte(0x22), ow_byte(0x33),
              1, ow_byte(0xCC), ow_byte(0xBE)] + [ow_byte(0xFF)] * 9)
    rx, _ = ow_run(words, dev, 18)
    scratch = bytes(w >> 24 for w in rx[-9:])
    assert scratch[2:5] == bytes([0x11, 0x22, 0x33])
    assert crc8_maxim(scratch) == 0                     # CRC-8 over all 9 bytes checks out
    assert ('WRITE', bytes([0x11, 0x22, 0x33])) in dev.log


def test_onewire_no_device():
    rx, _ = ow_run([1], None, 1)
    assert rx[0] >> 31 == 1


# =========================================================================== NEC IR
def test_nec_ir_tx():
    eng = boot_at('nec_ir_tx.tla', 1e6)                 # 1 cycle = 1 us
    addr, cmd = 0x04, 0x08
    eng.write_reg(isa.lane_addr(2, isa.L_TXF),
                  addr | ((~addr & 0xFF) << 8) | (cmd << 16) | ((~cmd & 0xFF) << 24))
    wave = []
    for _ in range(72000):
        uo, _, _ = eng.step()
        wave.append((uo >> 6) & 1)
    a, na, c, nc, carrier = nec_decode(wave, 1)
    assert (a, na, c, nc) == (addr, ~addr & 0xFF, cmd, ~cmd & 0xFF)
    assert 37000 <= carrier <= 39000
    highs = pulses(wave, 1)
    assert all(12 <= h <= 15 for h in highs)            # 50% duty carrier (13.2 us halves)


# =========================================================================== USB LS receive
def usb_rx_decode(words):
    """Bits of one packet (SYNC..CRC) from the RX words of usb_ls_rx, status word last."""
    nbits = 0xFFFF - (words[-1] & 0xFFFF)
    total = nbits + 1                                   # plus the SE0 sample
    data = words[:-1]
    assert len(data) == total // 32 + 1, (len(data), nbits)
    bits = [(w >> i) & 1 for w in data[:-1] for i in range(32)]
    rem = total % 32
    bits += [(data[-1] >> (32 - rem + i)) & 1 for i in range(rem)]
    return bits[:nbits]


class PacketCollector:
    """Drains a lane's RX FIFO; when event flag `flag` rises, closes one packet."""

    def __init__(self, eng, lane, flag):
        self.fifo = Fifo(eng, lane)
        self.eng, self.flag = eng, flag
        self.packets = []

    def service(self):
        self.fifo.service()
        if (self.eng.evt >> self.flag) & 1:
            self.packets.append(self.fifo.rx)
            self.fifo.rx = []
            self.eng.write_reg(isa.G_EVT, self.eng.evt & ~(1 << self.flag))


def usb_data_packet(payload, pid=0xC3):
    crc = usb_crc16(payload)
    return [pid] + list(payload) + [crc & 0xFF, crc >> 8]


@pytest.mark.parametrize('ppm', [-15000, 0, 15000])   # USB low speed allows +/-1.5%
def test_usb_ls_rx_reference_packets(ppm):
    eng = boot('usb_ls_rx.tla')
    pkts = [usb_data_packet([0x01, 0xFF, 0xFF, 0x7E, 0x00, 0x80]), [0xD2]]   # DATA0, ACK
    col = PacketCollector(eng, 0, 0)
    for dm, dp in usb_ls_waveform(pkts, 40 * (1 + ppm / 1e6)):
        eng.step(uio_in=dm | (dp << 1))
        col.service()
    assert [usb_rx_decode(w) for w in col.packets] == [lsb_bits([0x80] + p) for p in pkts]


def test_usb_ls_tx_to_rx_loopback():
    eng = boot('usb_ls_tx.tla', 'usb_ls_rx.tla')        # TX on lane 1, RX on lane 0
    pkt = usb_data_packet([0xFF, 0xFF, 0xFF, 0x12])
    bits = lsb_bits([0x80] + pkt)
    words = [len(bits) - 1] + [sum(b << i for i, b in enumerate(bits[k:k + 32]))
                               for k in range(0, len(bits), 32)]
    tx = Fifo(eng, 1, words)
    col = PacketCollector(eng, 0, 0)
    uio, oe = 0, 0
    for _ in range(40 * (len(bits) + 40)):
        tx.service()
        line = (uio & oe & 3) | (~oe & 1)               # D- pulled up when nobody drives
        _, uio, oe = eng.step(uio_in=line)
        col.service()
    assert [usb_rx_decode(w) for w in col.packets] == [bits]


# =========================================================================== CAN receive
def can_rx_bits(words, dlc):
    """The bit string SOF..CRC from the RX words of one can_rx frame."""
    n = 19 + 8 * dlc
    bits = [(words[0] >> (14 - i)) & 1 for i in range(15)]
    rest = words[1:]
    assert len(rest) == n // 32 + 1, (len(rest), dlc)
    for w in rest[:-1]:
        bits += [(w >> (31 - i)) & 1 for i in range(32)]
    r = n % 32
    bits += [(rest[-1] >> (r - 1 - i)) & 1 for i in range(r)]
    return bits


def can_body(ident, data, corrupt=False):
    body = can_frame_bits(ident, data)
    crc = crc_bits(body, 0x4599, 15)
    if corrupt:
        crc ^= 1 << 3
    return body + [(crc >> (14 - i)) & 1 for i in range(15)]


def test_can_rx_reference_frames_with_ack():
    frames = [(0x123, [0xAB, 0xCD], False), (0x7FF, [], False),
              (0x055, list(range(1, 9)), False), (0x321, [0x11], True)]
    cpb = 60 * 1.01                                     # sender 1% slow
    wave, acks, acc = [1] * 200, [], 0.0
    for ident, data, bad in frames:
        line = stuff(can_body(ident, data, bad), 5, True)
        line += [1, 1, 1] + [1] * 7 + [1] * 3           # CRC delim, ACK slot, ACK delim, EOF, IFS
        sof = len(wave)
        for b in line:
            acc += cpb
            n = int(acc)
            acc -= n
            wave += [b] * n
        acks.append(int(sof + (len(line) - 12 + 0.5) * cpb))   # middle of the ACK slot
    eng = boot('can_rx.tla')
    col = PacketCollector(eng, 1, 4)
    bus, uo = [], 0
    for v in wave:
        b = v & (uo >> 1) & 1                            # the receiver's ACK joins the bus
        uo, _, _ = eng.step(ui_in=b)
        bus.append(b)
        col.service()
    assert eng.evt >> 5 & 1 == 1                         # the corrupted frame was refused
    good = [f for f in frames if not f[2]]
    assert len(col.packets) == len(good)
    for words, (ident, data, _) in zip(col.packets, good):
        assert can_rx_bits(words, len(data)) == can_body(ident, data)
    assert [bus[a] for a in acks] == [0, 0, 0, 1]        # ACK only for good CRCs


def can_loopback(ident, data):
    """can_tx (lane 0) -> bus -> can_rx (lane 1). Returns (evt, packets, diagnosis)."""
    eng = boot('can_tx.tla', 'can_rx.tla')
    raw = can_frame_bits(ident, data)
    padded = raw + [0] * (-len(raw) % 32)
    words = [(len(raw) - 1) << 16] + [int(''.join(map(str, padded[k:k + 32])), 2)
                                      for k in range(0, len(padded), 32)]
    tx = Fifo(eng, 0, words)
    col = PacketCollector(eng, 1, 4)
    uo, bus = 0xFF, []
    for cyc in range(60 * 130):
        tx.service()
        b = uo & (uo >> 1) & 1                             # bus = TX AND the receiver's ACK
        if cyc < 16:
            # A uo pad shows the lane pin's reset value 0 (dominant) until can_tx's first
            # `set pins, 1`, and the receiver, started at the same clock, took that pulse
            # for a start of frame. On a board the transceiver stays in standby until the
            # lanes run (docs/protocols.md); model that by keeping the bus recessive.
            b = 1
        bus.append(b)
        uo, _, _ = eng.step(ui_in=b)
        col.service()
    # what went over the wire, sampled at bit centres, against the reference stuffer
    sof = next(i for i in range(10, len(bus)) if bus[i - 1] and not bus[i])
    want = stuff(can_body(ident, data), 5, True)
    got = [bus[int(sof + (k + 0.5) * 60)] for k in range(len(want))]
    diff = next((k for k in range(len(want)) if got[k] != want[k]), None)
    diag = ('id 0x%03x evt 0x%02x wire %s\n want %s\n got  %s\n rx words %s'
            % (ident, eng.evt, 'OK' if diff is None else 'differs at bit %d' % diff,
               ''.join(map(str, want)), ''.join(map(str, got)),
               [hex(w) for p in col.packets + [col.fifo.rx] for w in p]))
    return eng.evt, col.packets, diag


def test_can_tx_to_rx_loopback():
    for ident, data in [(0x2A5, [0xDE, 0xAD, 0xBE]), (0x123, [0x01, 0x02, 0x03])]:
        evt, packets, diag = can_loopback(ident, data)
        assert (evt >> 2) & 1 == 1 and (evt >> 3) & 1 == 0, diag   # sender saw our ACK
        assert len(packets) == 1, diag
        assert can_rx_bits(packets[0], len(data)) == can_body(ident, data), diag
