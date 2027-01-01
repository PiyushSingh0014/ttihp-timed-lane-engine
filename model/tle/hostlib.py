"""Host library for the Timed-Lane Engine: load programs, move FIFO data and speak each
protocol from the host side.

The same file runs on a PC (CPython, driving the golden model through `tle.modelport`) and
on the RP2350 of the Tiny Tapeout demo board (MicroPython, driving the real chip through
`host/micropython/tle_rp2350.py`). It therefore uses only plain Python: no imports beyond
`json`, no dataclasses, no typing.

A *port* is any object with:
    write(addr, words)   host register write (a burst; FIFO ports do not auto-increment)
    read(addr, n)        host register read, returns a list of n words
    idle()               let time pass (the model runs some clocks; hardware may sleep)
"""

# Register map: copied from model/tle/isa.py (tests/test_hostlib.py checks they agree),
# so that this file does not need isa.py on the board.
G_ID, G_CTRL, G_EVT = 0x00, 0x01, 0x02
ID_VALUE = 0x544C4531
LANE_BASE, LANE_STRIDE = 0x40, 0x20
L_TXF, L_RXF, L_FSTAT, L_PCFLAGS = 0x10, 0x11, 0x12, 0x13
FIFO_DEPTH = 4


class TleError(Exception):
    pass


class Timeout(TleError):
    pass


class Nack(TleError):
    pass


def lane_addr(lane, off):
    return LANE_BASE + LANE_STRIDE * lane + off


def _bits_lsb(v, n):
    return [(v >> i) & 1 for i in range(n)]


def _from_lsb(bits):
    v = 0
    for i, b in enumerate(bits):
        v |= b << i
    return v


def _popcount(v):
    n = 0
    while v:
        n += v & 1
        v >>= 1
    return n


def repair(bits, word):
    """Apply a lane's repair word to the received bits it counts from (`crc init` = bit 0).

    Returns (bits, number of wrong decisions corrected). The chip found these bits by making the
    CRC right, so a repaired frame is very likely, not certainly, what was sent."""
    bits = list(bits)
    n = 0
    for i in range(4):
        b = (word >> (8 * i)) & 0xFF
        if b != 0xFF:
            n += 1
            for p in (b & 0x7F, (b & 0x7F) + 1)[:1 + (b >> 7)]:
                bits[p] ^= 1
    return bits, n


# =========================================================================== chip level
class Tle:
    """The chip: program loading, lane control, FIFOs and event flags."""

    def __init__(self, port, timeout=200000):
        self.port = port
        self.timeout = timeout          # idle() calls before giving up
        self.rxbuf = {}                 # lane -> words already popped from its RX FIFO

    def check_id(self):
        got = self.port.read(G_ID, 1)[0]
        if got != ID_VALUE:
            raise TleError('chip ID 0x%08x, expected 0x%08x' % (got, ID_VALUE))

    def load(self, image, start=True, pads=None):
        """Apply an assembler image (dict with 'writes' and 'start', e.g. from JSON).
        `pads` merges pad routes of programs already loaded: pass the dict that a previous
        load returned to run several programs on different lanes at once."""
        pads = dict(pads or {})
        writes = []
        for addr, data in image['writes']:
            if addr == G_CTRL:
                continue
            if 0x08 <= addr < 0x0C:
                data |= pads.get(addr, 0)
                pads[addr] = data
            writes.append((addr, data))
        burst = []
        for addr, data in writes:
            if burst and addr == burst[0][0] + len(burst) and not self._is_port(addr):
                burst.append((addr, data))
            else:
                if burst:
                    self.port.write(burst[0][0], [d for _, d in burst])
                burst = [(addr, data)]
        if burst:
            self.port.write(burst[0][0], [d for _, d in burst])
        if start:
            self.start(image['start'][1] & 0xF)
        return pads

    @staticmethod
    def _is_port(addr):
        if LANE_BASE <= addr < LANE_BASE + 4 * LANE_STRIDE:
            return (addr - LANE_BASE) % LANE_STRIDE in (L_TXF, L_RXF)
        return False

    def start(self, mask):
        """Restart and enable the lanes in `mask` (others keep running)."""
        en = self.port.read(G_CTRL, 1)[0] & 0xF
        self.port.write(G_CTRL, [(en | mask) | (mask << 4)])
        for k in range(4):
            if (mask >> k) & 1:
                self.rxbuf[k] = []

    def stop(self, mask):
        en = self.port.read(G_CTRL, 1)[0] & 0xF
        self.port.write(G_CTRL, [en & ~mask])

    def fstat(self, lane):
        v = self.port.read(lane_addr(lane, L_FSTAT), 1)[0]
        return v & 7, (v >> 4) & 7                       # TX level, RX level

    def evt(self):
        return self.port.read(G_EVT, 1)[0] & 0xFF

    def evt_clear(self, mask):
        v = self.port.read(G_EVT, 1)[0]
        self.port.write(G_EVT, [v & ~mask & 0xFFFF])

    def wait_evt(self, flag):
        for _ in range(self.timeout):
            if (self.evt() >> flag) & 1:
                return
            self.port.idle()
        raise Timeout('event flag %d' % flag)

    def _drain(self, lane):
        _, nrx = self.fstat(lane)
        if nrx:
            self.rxbuf.setdefault(lane, []).extend(
                self.port.read(lane_addr(lane, L_RXF), nrx))

    def send(self, lane, words):
        """Queue words on a lane's TX FIFO, waiting for room; RX words that arrive in the
        meantime are kept for recv(), so a lane never stalls on a full RX FIFO."""
        words = list(words)
        for _ in range(self.timeout):
            if not words:
                return
            ntx, _ = self.fstat(lane)
            room = FIFO_DEPTH - ntx
            if room:
                self.port.write(lane_addr(lane, L_TXF), words[:room])
                words = words[room:]
            self._drain(lane)
            if words:
                self.port.idle()
        raise Timeout('lane %d TX FIFO stayed full' % lane)

    def wait_tx_empty(self, lane):
        """Wait until the lane has pulled every TX word (RX words are kept for recv())."""
        for _ in range(self.timeout):
            self._drain(lane)
            if self.fstat(lane)[0] == 0:
                return
            self.port.idle()
        raise Timeout('lane %d TX FIFO did not empty' % lane)

    def recv(self, lane, n):
        """Wait for n RX words from a lane."""
        for _ in range(self.timeout):
            buf = self.rxbuf.setdefault(lane, [])
            if len(buf) >= n:
                self.rxbuf[lane] = buf[n:]          # (no slice deletion: MicroPython)
                return buf[:n]
            self._drain(lane)
            if len(self.rxbuf[lane]) < n:
                self.port.idle()
        raise Timeout('lane %d: %d of %d RX words' % (lane, len(self.rxbuf[lane]), n))

    def recv_all(self, lane):
        self._drain(lane)
        out = self.rxbuf.get(lane, [])
        self.rxbuf[lane] = []
        return out

    def idle(self, n=1):
        for _ in range(n):
            self.port.idle()


# =========================================================================== UART
class Uart:
    """examples/uart_tx.tla (TX lane) and examples/uart_rx.tla (RX lane)."""

    def __init__(self, tle, tx_lane=0, rx_lane=1):
        self.tle, self.tx_lane, self.rx_lane = tle, tx_lane, rx_lane

    def write(self, data):
        self.tle.send(self.tx_lane, list(data))

    def read(self, n):
        return bytes(w >> 24 for w in self.tle.recv(self.rx_lane, n))


# =========================================================================== I2C
def i2c_word(byte=0xFF, start=False, stop=False, ack=1, nodata=False):
    """TX word for examples/i2c_controller.tla."""
    return ((int(start) << 31) | (int(stop) << 30) | (int(nodata) << 29) | ((byte & 0xFF) << 21)
            | ((ack & 1) << 20))


class I2c:
    """I2C controller on examples/i2c_controller.tla. Addresses are 7-bit."""

    def __init__(self, tle, lane=0):
        self.tle, self.lane = tle, lane

    def _run(self, words, n_rx):
        self.tle.send(self.lane, words)
        return self.tle.recv(self.lane, n_rx)

    def write(self, addr, data, stop=True):
        """Write bytes to a device. With stop=False the bus is kept (for write_read)."""
        data = list(data)
        words = [i2c_word(addr << 1, start=True, stop=stop and not data)]
        for k, b in enumerate(data):
            words.append(i2c_word(b, stop=stop and k == len(data) - 1))
        rx = self._run(words, len(words))
        # every queued byte has gone out by now; the last one carried the STOP if asked
        bad = [k for k, w in enumerate(rx) if w & 1]
        if bad and not stop:
            self._stop()
        elif stop:
            self._settle()
        if bad:
            if bad[0] == 0:
                raise Nack('no device at 0x%02x' % addr)
            raise Nack('byte %d not acknowledged' % (bad[0] - 1))
        for k, w in enumerate(rx[1:]):
            if (w >> 1) != data[k]:
                raise TleError('arbitration lost at byte %d' % k)

    def _stop(self):
        self.tle.send(self.lane, [i2c_word(nodata=True, stop=True)])
        self._settle()

    def _settle(self):
        """Return only once a STOP is on the bus. The last RX word is pushed after the
        ACK bit, before the STOP sequence runs, so queue a word that does nothing (no
        byte, no STOP): the lane pulls it only after the STOP, then wait for that."""
        self.tle.send(self.lane, [i2c_word(nodata=True)])
        self.tle.wait_tx_empty(self.lane)
        self.tle.idle()

    def read(self, addr, n):
        """Read n bytes (ACK each, NACK the last, then STOP)."""
        words = [i2c_word((addr << 1) | 1, start=True)]
        words += [i2c_word(ack=0) for _ in range(n - 1)] + [i2c_word(ack=1, stop=True)]
        rx = self._run(words, len(words))
        self._settle()
        if rx[0] & 1:                     # the queued reads ran on an idle bus, then STOP
            raise Nack('no device at 0x%02x' % addr)
        return bytes((w >> 1) & 0xFF for w in rx[1:])

    def write_read(self, addr, wdata, n):
        """Write (typically a register number), repeated START, then read n bytes."""
        self.write(addr, wdata, stop=False)
        return self.read(addr, n)


# =========================================================================== JTAG
class Jtag:
    """JTAG probe on examples/jtag.tla. Bits are LSB first, as shifted."""

    def __init__(self, tle, lane=0):
        self.tle, self.lane = tle, lane

    def run(self, cycles):
        """Clock (tms, tdi) pairs; returns the TDO of every cycle. Pads with TMS=0 cycles,
        so call it from a stable state (Run-Test/Idle or Test-Logic-Reset)."""
        n = len(cycles)
        cycles = list(cycles) + [(0, 0)] * (-n % 16)
        words = []
        for k in range(0, len(cycles), 16):
            w = 0
            for i, (tms, tdi) in enumerate(cycles[k:k + 16]):
                w |= (tdi | (tms << 1)) << (2 * i)
            words.append(w)
        self.tle.send(self.lane, words)
        rx = self.tle.recv(self.lane, len(words))
        return [(w >> (16 + i)) & 1 for w in rx for i in range(16)][:n]

    def reset(self):
        """Test-Logic-Reset, then Run-Test/Idle."""
        self.run([(1, 0)] * 5 + [(0, 0)])

    def _scan(self, ir, value, nbits):
        pre = [(1, 0), (1, 0), (0, 0), (0, 0)] if ir else [(1, 0), (0, 0), (0, 0)]
        bits = _bits_lsb(value, nbits)
        shift = [(0, b) for b in bits[:-1]] + [(1, bits[-1])]
        tdo = self.run(pre + shift + [(1, 0), (0, 0)])
        return _from_lsb(tdo[len(pre):len(pre) + nbits])

    def scan_ir(self, value, nbits):
        return self._scan(True, value, nbits)

    def scan_dr(self, value, nbits):
        return self._scan(False, value, nbits)

    def idcode(self):
        """Read the IDCODE register (selected by Test-Logic-Reset)."""
        self.reset()
        return self.scan_dr(0, 32)


# =========================================================================== SWD
class Swd:
    """ARM SWD probe on examples/swd.tla: DP and AP register access."""
    OK, WAIT, FAULT = 1, 2, 4

    def __init__(self, tle, lane=1):
        self.tle, self.lane = tle, lane

    def _w(self, n, v):
        return [n - 1, v & ((1 << n) - 1) if n < 32 else v & 0xFFFFFFFF]

    def _r(self, n):
        return [(n - 1) | 32]

    @staticmethod
    def request(ap, rnw, a):
        a2, a3 = (a >> 2) & 1, (a >> 3) & 1
        return (1 | (ap << 1) | (rnw << 2) | (a2 << 3) | (a3 << 4)
                | ((ap ^ rnw ^ a2 ^ a3) << 5) | (1 << 7))

    def line_reset(self):
        """At least 50 ones, then idle zeros."""
        self.tle.send(self.lane, self._w(32, 0xFFFFFFFF) + self._w(24, 0xFFFFFF) + self._w(8, 0))

    def _ack(self, v, nbits):
        ack = (v >> (32 - nbits + 1)) & 7
        if ack != self.OK:
            raise TleError('SWD ACK %s' % bin(ack))

    def read(self, ap, a):
        self.tle.send(self.lane, self._w(8, self.request(ap, 1, a)) + self._r(4)
                      + self._r(32) + self._r(2))
        ackw, data, par = self.tle.recv(self.lane, 3)
        self._ack(ackw, 4)
        if (par >> 30) & 1 != _popcount(data) & 1:
            raise TleError('SWD read parity error')
        return data

    def write(self, ap, a, v):
        self.tle.send(self.lane, self._w(8, self.request(ap, 0, a)) + self._r(5)
                      + self._w(32, v) + self._w(1, _popcount(v) & 1) + self._w(8, 0))
        ackw, = self.tle.recv(self.lane, 1)
        self._ack(ackw, 5)

    def read_dp(self, a):
        return self.read(0, a)

    def write_dp(self, a, v):
        self.write(0, a, v)

    def read_ap(self, a):
        """AP reads are posted: the value arrives with the next access (RDBUFF)."""
        self.read(1, a)
        return self.read_dp(0xC)

    def write_ap(self, a, v):
        self.write(1, a, v)

    def connect(self):
        """Line reset and DPIDR read, which an SWD target requires before anything else."""
        self.line_reset()
        return self.read_dp(0x0)


# =========================================================================== SPI target
class SpiTarget:
    """examples/spi_target.tla: answer an external SPI controller."""

    def __init__(self, tle, lane=2):
        self.tle, self.lane = tle, lane

    def queue_replies(self, data):
        """Reply bytes for the next transaction (queue one transaction at a time)."""
        self.tle.send(self.lane, [b << 24 for b in data])

    def received(self):
        return bytes(w & 0xFF for w in self.tle.recv_all(self.lane))


# =========================================================================== PS/2
def ps2_odd_parity(b):
    return 1 ^ (_popcount(b) & 1)


class Ps2Host:
    """examples/ps2_host_tx.tla sends; examples/ps2_rx.tla (another lane) receives."""

    def __init__(self, tle, tx_lane=0, rx_lane=None):
        self.tle, self.tx_lane, self.rx_lane = tle, tx_lane, rx_lane

    def send(self, byte):
        """Send one command byte; returns True if the device acknowledged it."""
        self.tle.send(self.tx_lane, [byte | (ps2_odd_parity(byte) << 8)])
        return self.tle.recv(self.tx_lane, 1)[0] >> 31 == 0

    def receive(self):
        """One byte from a device-to-host frame (ps2_rx lane), checking parity and framing."""
        w = self.tle.recv(self.rx_lane, 1)[0]
        byte, par = (w >> 22) & 0xFF, (w >> 30) & 1
        if (w >> 21) & 1 or not (w >> 31) & 1 or par != ps2_odd_parity(byte):
            raise TleError('PS/2 frame error 0x%08x' % w)
        return byte


# =========================================================================== 1-Wire
def crc8_maxim(data):
    """Dallas/Maxim CRC-8, table-free reflected form (0x8C)."""
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8C if crc & 1 else crc >> 1
    return crc


class OneWire:
    """1-Wire master on examples/onewire.tla."""

    def __init__(self, tle, lane=1):
        self.tle, self.lane = tle, lane

    def reset(self):
        """Reset pulse; returns True if a device answered with a presence pulse."""
        self.tle.send(self.lane, [1])
        return self.tle.recv(self.lane, 1)[0] >> 31 == 0

    def transfer(self, data):
        """Write bytes (0xFF to read); returns the bytes seen on the line."""
        data = list(data)
        self.tle.send(self.lane, [b << 1 for b in data])
        return bytes(w >> 24 for w in self.tle.recv(self.lane, len(data)))

    def write(self, data):
        self.transfer(data)

    def read(self, n):
        return self.transfer([0xFF] * n)

    def read_rom(self):
        if not self.reset():
            raise TleError('no 1-Wire device')
        self.write([0x33])
        rom = self.read(8)
        if crc8_maxim(rom[:7]) != rom[7]:
            raise TleError('ROM CRC error')
        return rom


# =========================================================================== NEC IR
def nec_word(address, command):
    if address < 0x100:
        address |= (~address & 0xFF) << 8          # standard NEC; extended uses 16 bits
    return address | ((command & 0xFF) << 16) | ((~command & 0xFF) << 24)


class NecTx:
    def __init__(self, tle, lane=2):
        self.tle, self.lane = tle, lane

    def send(self, address, command):
        self.tle.send(self.lane, [nec_word(address, command)])


# =========================================================================== USB LS receive
def usb_ls_packet_bits(words):
    """Bits SYNC..CRC of one packet from usb_ls_rx RX words (status word last)."""
    nbits = 0xFFFF - (words[-1] & 0xFFFF)
    total = nbits + 1
    data = words[:-1]
    if len(data) != total // 32 + 1:
        raise TleError('USB RX: %d words for %d bits' % (len(data), nbits))
    bits = []
    for w in data[:-1]:
        bits += _bits_lsb(w, 32)
    rem = total % 32
    bits += [(data[-1] >> (32 - rem + i)) & 1 for i in range(rem)]
    return bits[:nbits]


def usb_ls_packet_bytes(words):
    """The packet bytes from PID on (SYNC removed), from usb_ls_rx RX words."""
    bits = usb_ls_packet_bits(words)
    by = [_from_lsb(bits[k:k + 8]) for k in range(0, len(bits) - len(bits) % 8, 8)]
    if not by or by[0] != 0x80:
        raise TleError('USB RX: bad SYNC')
    return bytes(by[1:])


class UsbLsRx:
    def __init__(self, tle, lane=0, flag=0):
        self.tle, self.lane, self.flag = tle, lane, flag

    def packet(self):
        """Wait for one packet; returns its bytes from the PID on."""
        self.tle.wait_evt(self.flag)
        words = self.tle.recv_all(self.lane)
        self.tle.evt_clear(1 << self.flag)
        return usb_ls_packet_bytes(words)


# =========================================================================== CAN
def can_tx_words(ident, data, rtr=0):
    """TX words for examples/can_tx.tla: bit count word, then SOF..data MSB first."""
    bits = [0] + [(ident >> (10 - i)) & 1 for i in range(11)] + [rtr, 0, 0]
    bits += [(len(data) >> (3 - i)) & 1 for i in range(4)]
    for b in data:
        bits += [(b >> (7 - i)) & 1 for i in range(8)]
    words = [(len(bits) - 1) << 16]
    bits += [0] * (-len(bits) % 32)
    for k in range(0, len(bits), 32):
        w = 0
        for b in bits[k:k + 32]:
            w = (w << 1) | b
        words.append(w)
    return words


def can_rx_frame(words):
    """(ident, rtr, data, words used) from the RX words of one can_rx frame."""
    hdr, w = words[0], words[1]
    ident = (hdr >> 3) & 0x7FF
    rtr = (hdr >> 2) & 1
    # the bit string DLC, data, CRC is 19 + 8*DLC bits: with DLC >= 2 the first word is
    # full and starts with the DLC; with DLC 1 or 0 it holds 27 or 19 bits
    if w >> 28:
        dlc = w >> 28
    elif w >> 23:
        dlc = 1
    else:
        dlc = 0
    n = 19 + 8 * dlc
    nw = n // 32 + 1
    if len(words) < 1 + nw:
        raise TleError('CAN RX: %d words, frame needs %d' % (len(words), 1 + nw))
    bits = []
    for x in words[1:nw]:
        bits += [(x >> (31 - i)) & 1 for i in range(32)]
    r = n % 32
    bits += [(words[nw] >> (r - 1 - i)) & 1 for i in range(r)]
    data = bytes(_from_bits_msb(bits[4 + 8 * k: 12 + 8 * k]) for k in range(dlc))
    return ident, rtr, data, 1 + nw


def _from_bits_msb(bits):
    v = 0
    for b in bits:
        v = (v << 1) | b
    return v


class Can:
    """can_tx.tla (TX lane, events 1-3) and can_rx.tla (RX lane, events 4-5)."""

    def __init__(self, tle, tx_lane=0, rx_lane=1):
        self.tle, self.tx_lane, self.rx_lane = tle, tx_lane, rx_lane

    def send(self, ident, data):
        """Send a frame; returns True if acknowledged. Raises on arbitration loss."""
        self.tle.evt_clear(0x0E)
        self.tle.send(self.tx_lane, can_tx_words(ident, data))
        for _ in range(self.tle.timeout):
            e = self.tle.evt()
            if e & 0x02:
                raise TleError('CAN arbitration lost (restart the lane to retry)')
            if e & 0x04:
                return not e & 0x08
            self.tle.port.idle()
        raise Timeout('CAN send')

    def receive(self):
        """Wait for one frame with a good CRC; returns (ident, rtr, data)."""
        self.tle.wait_evt(4)
        words = self.tle.recv_all(self.rx_lane)
        self.tle.evt_clear(0x10)
        ident, rtr, data, _ = can_rx_frame(words)
        return ident, rtr, data


# =========================================================================== blind protocols
def dshot_frame(throttle, telemetry=0):
    v = ((throttle & 0x7FF) << 1) | (telemetry & 1)
    return (v << 4) | ((v ^ (v >> 4) ^ (v >> 8)) & 0xF)


SENT_CRC4_TABLE = (0, 13, 7, 10, 14, 3, 9, 4, 1, 12, 6, 11, 15, 2, 8, 5)   # SAE J2716


def sent_crc4(nibbles):
    crc = 5
    for n in nibbles:
        crc = n ^ SENT_CRC4_TABLE[crc]
    return SENT_CRC4_TABLE[crc]


def sent_frame_pulses(status, data, pause=None):
    """Pulse periods (ticks) of one SENT frame for examples/blind/sent_tx.tla."""
    p = [56, 12 + (status & 0xF)] + [12 + (d & 0xF) for d in data] + [12 + sent_crc4(data)]
    if pause is not None:
        if not 12 <= pause <= 255:
            raise TleError('pause is 12..255 ticks on this lane')
        p.append(pause)
    return p


def pack_bytes(values):
    """Four bytes per FIFO word, first byte in [7:0]."""
    out = []
    for k in range(0, len(values), 4):
        w = 0
        for i, v in enumerate(values[k:k + 4]):
            w |= (v & 0xFF) << (8 * i)
        out.append(w)
    return out


def wiegand26_decode(word):
    """(facility, card) from a 26-bit Wiegand RX word; raises on a parity error."""
    if _popcount(word >> 13) & 1 or not _popcount(word & 0x1FFF) & 1:
        raise TleError('Wiegand parity error')
    return (word >> 17) & 0xFF, (word >> 1) & 0xFFFF
