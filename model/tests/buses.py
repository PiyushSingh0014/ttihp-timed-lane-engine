"""Independent wire-level models of the devices on the other end of each protocol.

Like refs.py, nothing here imports the TLE model: each class is written from the protocol
specification so that a mistake in a lane program cannot hide by being mirrored here.
Every model is stepped once per clock with the bus levels it sees and exposes what it
drives for the next clock. Each keeps a `log` of what it understood, for the tests.
"""


# --------------------------------------------------------------------------- I2C
class I2cTarget:
    """I2C target with a 256-byte register file (like a 24C02 EEPROM or a sensor).

    The first byte written after the address sets the register pointer; further bytes are
    stored at the pointer, which increments. Reads return bytes from the pointer. With
    `stretch` > 0 the target holds SCL low for that many clocks after the 8th bit of every
    byte (clock stretching), before the ACK bit.

    step(scl, sda) takes the bus levels (1 = released/high). Afterwards `scl_low` and
    `sda_low` say whether the target pulls each line low during the next clock.
    """

    def __init__(self, addr, mem=None, stretch=0):
        self.addr = addr
        self.mem = bytearray(256) if mem is None else bytearray(mem)
        self.stretch = stretch
        self.scl_low = False
        self.sda_low = False
        self.prev = (1, 1)
        self.state = 'idle'     # idle, addr, wr, rd, ignore
        self.nbit = 0           # SCL rising edges seen in the current 9-bit frame
        self.shift = 0
        self.ptr = 0
        self.ptr_next = False   # the next written byte is the register pointer
        self.tx = 0             # byte being read out
        self.rd_first = False
        self.master_ack = 1
        self.hold = 0
        self.stretches = 0
        self.log = []

    def _drive_bit(self, k):
        self.sda_low = not ((self.tx >> (7 - k)) & 1)

    def step(self, scl, sda):
        pscl, psda = self.prev
        self.prev = (scl, sda)
        if self.hold:
            self.hold -= 1
            if self.hold == 0:
                self.scl_low = False
        if scl and pscl and psda and not sda:              # START (or repeated START)
            self.log.append(('S',))
            self.state, self.nbit, self.shift = 'addr', 0, 0
            self.sda_low = False
            return
        if scl and pscl and not psda and sda:              # STOP
            self.log.append(('P',))
            self.state = 'idle'
            self.sda_low = False
            return
        if self.state in ('idle', 'ignore'):
            return
        if scl and not pscl:                               # rising edge: sample SDA
            if self.nbit < 8:
                self.shift = ((self.shift << 1) | sda) & 0xFF
            else:
                self.master_ack = sda
            self.nbit += 1
        elif pscl and not scl:                             # falling edge: change SDA
            if self.nbit == 8:
                self._byte_done()
                if self.stretch:
                    self.hold = self.stretch
                    self.scl_low = True
                    self.stretches += 1
            elif self.nbit == 9:
                self.nbit, self.shift = 0, 0
                self.sda_low = False
                if self.state == 'rd':
                    if self.rd_first:
                        self.rd_first = False
                    else:
                        self.log.append(('R', self.tx, self.master_ack))
                        if self.master_ack:                # NACK: the controller is done
                            self.state = 'ignore'
                            return
                        self.ptr = (self.ptr + 1) & 0xFF
                    self.tx = self.mem[self.ptr]
                    self._drive_bit(0)
            elif self.state == 'rd' and 1 <= self.nbit < 8:
                self._drive_bit(self.nbit)

    def _byte_done(self):
        b = self.shift
        if self.state == 'addr':
            if b >> 1 == self.addr:
                self.log.append(('A', b, True))
                self.sda_low = True
                if b & 1:
                    self.state, self.rd_first = 'rd', True
                else:
                    self.state, self.ptr_next = 'wr', True
            else:
                self.log.append(('A', b, False))
                self.state = 'ignore'
        elif self.state == 'wr':
            self.log.append(('W', b))
            if self.ptr_next:
                self.ptr, self.ptr_next = b, False
            else:
                self.mem[self.ptr] = b
                self.ptr = (self.ptr + 1) & 0xFF
            self.sda_low = True
        elif self.state == 'rd':
            self.sda_low = False                           # the controller ACKs or NACKs


# --------------------------------------------------------------------------- JTAG
TAP_NEXT = {  # IEEE 1149.1 TAP controller: state -> (next if TMS=0, next if TMS=1)
    'TLR': ('RTI', 'TLR'), 'RTI': ('RTI', 'SELDR'),
    'SELDR': ('CAPDR', 'SELIR'), 'CAPDR': ('SHDR', 'EX1DR'), 'SHDR': ('SHDR', 'EX1DR'),
    'EX1DR': ('PADR', 'UPDR'), 'PADR': ('PADR', 'EX2DR'), 'EX2DR': ('SHDR', 'UPDR'),
    'UPDR': ('RTI', 'SELDR'),
    'SELIR': ('CAPIR', 'TLR'), 'CAPIR': ('SHIR', 'EX1IR'), 'SHIR': ('SHIR', 'EX1IR'),
    'EX1IR': ('PAIR', 'UPIR'), 'PAIR': ('PAIR', 'EX2IR'), 'EX2IR': ('SHIR', 'UPIR'),
    'UPIR': ('RTI', 'SELDR'),
}


class JtagTap:
    """A JTAG TAP with a 4-bit IR: IDCODE (0xE, selected after reset), BYPASS (0xF) and a
    32-bit read/write USER data register (0x8). TMS/TDI are sampled on TCK rising edges;
    TDO changes on falling edges, as IEEE 1149.1 requires."""
    IR_LEN = 4
    IDCODE, USER, BYPASS = 0xE, 0x8, 0xF

    def __init__(self, idcode=0x4BA00477):
        self.idcode = idcode
        self.state = 'TLR'
        self.ir = self.IDCODE
        self.user = 0
        self.sr = 0
        self.sr_len = 1
        self.tdo = 1
        self.prev_tck = 0
        self.log = []

    def _dr(self):
        if self.ir == self.IDCODE:
            return self.idcode, 32
        if self.ir == self.USER:
            return self.user, 32
        return 0, 1                                        # BYPASS (and unknown codes)

    def step(self, tck, tms, tdi):
        rising = tck and not self.prev_tck
        falling = self.prev_tck and not tck
        self.prev_tck = tck
        if rising:
            st = self.state
            if st == 'CAPDR':
                self.sr, self.sr_len = self._dr()
            elif st == 'CAPIR':
                self.sr, self.sr_len = 0b0001, self.IR_LEN
            elif st in ('SHDR', 'SHIR'):
                self.sr = (self.sr >> 1) | (tdi << (self.sr_len - 1))
            self.state = TAP_NEXT[st][tms]
            if self.state == 'TLR':
                self.ir = self.IDCODE
        elif falling:
            st = self.state
            if st in ('SHDR', 'SHIR'):
                self.tdo = self.sr & 1
            elif st == 'UPIR':
                self.ir = self.sr & ((1 << self.IR_LEN) - 1)
                self.log.append(('IR', self.ir))
            elif st == 'UPDR':
                if self.ir == self.USER:
                    self.user = self.sr
                self.log.append(('DR', self.ir, self.sr))
        return self.tdo


# --------------------------------------------------------------------------- SWD
def parity(v):
    return bin(v).count('1') & 1


class SwdTarget:
    """ARM SWD debug port (ADIv5 SW-DP), DP registers only.

    SWDIO is sampled on SWCLK rising edges, and the target changes its own SWDIO output
    just after them. A line reset (50 or more ones) followed by an idle 0 is needed before
    the first request. DP registers: read 0x0 DPIDR, 0x4 CTRL/STAT (power-up requests in
    bits 30/28 are acknowledged in bits 31/29), 0xC RDBUFF; write 0x0 ABORT, 0x4 CTRL/STAT,
    0x8 SELECT. AP accesses answer OK and read as 0.

    `drive` is None when the target releases SWDIO, else the level it drives.
    """
    OK = 0b001

    def __init__(self, idcode=0x2BA01477):
        self.idcode = idcode
        self.ctrl = 0
        self.select = 0
        self.state = 'reset'
        self.ones = 0
        self.bits = []
        self.k = 0
        self.req = None
        self.data = 0
        self.drive = None
        self.prev_clk = 0
        self.log = []

    def _read(self, ap, a):
        if ap:
            return 0
        if a == 0x0:
            return self.idcode
        if a == 0x4:
            v = self.ctrl
            v |= (1 << 31) if v & (1 << 30) else 0
            v |= (1 << 29) if v & (1 << 28) else 0
            return v
        return 0

    def _write(self, ap, a, v):
        if ap:
            return
        if a == 0x4:
            self.ctrl = v & 0x5FFFFFFF
        elif a == 0x8:
            self.select = v

    def step(self, clk, swdio):
        rising = clk and not self.prev_clk
        self.prev_clk = clk
        if rising:
            self._edge(swdio)

    def _edge(self, d):
        st = self.state
        if st in ('reset', 'lr', 'idle'):
            self.ones = self.ones + 1 if d else 0
            if self.ones >= 50:
                if st != 'lr':
                    self.log.append(('LINE_RESET',))
                self.state = 'lr'
                return
        if st == 'reset':
            return
        if st == 'lr':
            if d == 0:
                self.state = 'idle'
            return
        if st == 'idle':
            if d:
                self.state, self.bits = 'req', [1]
            return
        if st == 'req':
            self.bits.append(d)
            if len(self.bits) == 8:
                b = self.bits
                ap, rnw, a = b[1], b[2], (b[3] << 2) | (b[4] << 3)
                if b[5] != (ap ^ rnw ^ b[3] ^ b[4]) or b[6] != 0 or b[7] != 1:
                    self.log.append(('BAD_REQUEST', b))
                    self.state, self.ones = 'reset', 0
                    return
                self.req = (ap, rnw, a)
                self.state, self.k = 'xfer', 0
                if rnw:
                    self.data = self._read(ap, a)
            return
        # st == 'xfer': rising edges counted from the one after the park bit
        self.k += 1
        k = self.k
        ap, rnw, a = self.req
        if k <= 3:
            self.drive = (self.OK >> (k - 1)) & 1            # ACK, LSB first
            return
        if rnw:
            if k <= 35:
                self.drive = (self.data >> (k - 4)) & 1
            elif k == 36:
                self.drive = parity(self.data)
            elif k == 37:
                self.drive = None                          # turnaround
                self.log.append(('R', ap, a, self.data))
            else:
                self.state = 'idle'                        # the turnaround edge itself
        else:
            if k == 4:
                self.drive = None                          # turnaround
                self.data = 0
            elif k == 5:
                pass
            elif k <= 37:
                self.data |= d << (k - 6)
            else:
                ok = d == parity(self.data)
                self.log.append(('W', ap, a, self.data, ok))
                if ok:
                    self._write(ap, a, self.data)
                self.state = 'idle'


# --------------------------------------------------------------------------- SPI
def spi_controller_wave(transactions, half=10, lead=20, gap=40):
    """SPI mode-0 controller stimulus. `transactions` is a list of lists of bytes, or of
    (byte, nbits) to stop a byte early. Returns per-cycle (cs_n, sck, mosi) and, for every
    SCK rising edge, the (transaction, byte, bit) it belongs to."""
    wave, rises = [(1, 0, 0)] * gap, []
    for t, frames in enumerate(transactions):
        wave += [(0, 0, 0)] * lead
        for k, fr in enumerate(frames):
            byte, nbits = fr if isinstance(fr, tuple) else (fr, 8)
            for i in range(nbits):
                b = (byte >> (7 - i)) & 1
                wave += [(0, 0, b)] * half
                rises.append((len(wave), t, k, i))
                wave += [(0, 1, b)] * half
        wave += [(0, 0, 0)] * lead
        wave += [(1, 0, 0)] * gap
    return wave, rises


# --------------------------------------------------------------------------- PS/2
class Ps2Device:
    """PS/2 keyboard/mouse receiving a host-to-device byte.

    The host requests to send by holding CLK low for at least 100 us, then pulling DATA low
    and releasing CLK. The device then makes 11 clock pulses: it reads data bits 0-7, the
    odd parity bit and the stop bit on rising edges 1-10, and acknowledges by pulling DATA
    low around the 11th pulse."""

    def __init__(self, half=300, inhibit=5900, start_delay=500, ack=True):
        self.half, self.inhibit, self.start_delay, self.ack = half, inhibit, start_delay, ack
        self.clk_low = False
        self.data_low = False
        self.state = 'idle'
        self.cnt = 0
        self.prev_clk = 1
        self.t = 0
        self.n = 0
        self.bits = []
        self.log = []

    def step(self, clk, data):
        if self.state == 'idle':
            if not clk:
                self.cnt += 1
            else:
                if not self.prev_clk and self.cnt >= self.inhibit and not data:
                    self.state, self.t = 'rts', self.start_delay
                self.cnt = 0
        elif self.state == 'rts':
            self.t -= 1
            if self.t == 0:
                self.state, self.n, self.t, self.bits = 'clock', 1, self.half, []
                self.clk_low = True
        elif self.state == 'clock':
            self.t -= 1
            if self.t == 0:
                if self.clk_low:                          # rising edge of pulse n
                    self.clk_low = False
                    if self.n <= 10:
                        self.bits.append(data)
                    if self.n == 10 and self.ack:
                        self.data_low = True              # ACK during the 11th pulse
                    if self.n == 11:
                        self.data_low = False
                        byte = sum(b << i for i, b in enumerate(self.bits[:8]))
                        par_ok = (sum(self.bits[:9]) & 1) == 1
                        self.log.append(('RX', byte, par_ok, self.bits[9] == 1))
                        self.state = 'idle'
                        self.cnt = 0
                    self.n += 1
                else:
                    self.clk_low = True
                self.t = self.half
        self.prev_clk = clk


# --------------------------------------------------------------------------- 1-Wire
def crc8_maxim(data):
    """Dallas/Maxim 1-Wire CRC-8 (x^8 + x^5 + x^4 + 1, LSB first, init 0)."""
    crc = 0
    for b in data:
        for _ in range(8):
            mix = (crc ^ b) & 1
            crc >>= 1
            if mix:
                crc ^= 0x8C
            b >>= 1
    return crc


class OneWireDevice:
    """A DS18B20-like 1-Wire device at standard speed, timed in clock cycles.

    Reset (low >= 450 us): answers with a presence pulse 30 us after the line rises, for
    120 us. ROM commands: 0x33 READ ROM, 0xCC SKIP ROM. Function commands after SKIP ROM:
    0x4E WRITE SCRATCHPAD (3 bytes into bytes 2-4), 0xBE READ SCRATCHPAD (9 bytes, the last
    is the CRC-8). Bits written by the master are sampled 30 us after its falling edge; a
    0 read bit is sent by holding the line low until 30 us after the falling edge."""

    def __init__(self, rom, cycles_per_us=60):
        self.us = cycles_per_us
        self.rom = bytes(rom)
        self.scratch = bytearray([0x50, 0x05, 0x4B, 0x46, 0x7F, 0xFF, 0x0C, 0x10, 0])
        self.scratch[8] = crc8_maxim(self.scratch[:8])
        self.t = 0
        self.prev = 1
        self.fall = None
        self.low = False
        self.low_until = -1
        self.presence = (-1, -1)
        self.sample_at = -1
        self.mode = 'idle'
        self.rx = []
        self.tx = []
        self.nwrite = 0
        self.log = []

    def step(self, line):
        t = self.t
        if self.prev and not line and not self.low:      # a slot started by the master
            self.fall = t
            if self.mode == 'send' and self.tx:
                if self.tx.pop(0) == 0:
                    self.low_until = t + 30 * self.us
                if not self.tx:
                    self.mode = 'idle'
            elif self.mode in ('rom', 'func', 'recv'):
                self.sample_at = t + 30 * self.us
        if not self.prev and line:
            if self.fall is not None and t - self.fall >= 450 * self.us:
                self.log.append(('RESET',))
                self.presence = (t + 30 * self.us, t + 150 * self.us)
                self.mode, self.rx, self.tx, self.sample_at = 'rom', [], [], -1
            self.fall = None                              # our own pulses never count
        if t == self.sample_at:
            self.rx.append(line)
            if len(self.rx) == 8:
                self._byte(sum(b << i for i, b in enumerate(self.rx)))
                self.rx = []
        self.prev = line
        self.t = t + 1
        n = self.t
        self.low = self.presence[0] <= n < self.presence[1] or n < self.low_until

    def _send(self, data):
        self.mode, self.tx = 'send', [(b >> i) & 1 for b in data for i in range(8)]

    def _byte(self, b):
        if self.mode == 'rom':
            self.log.append(('ROM', b))
            if b == 0x33:
                self._send(self.rom)
            elif b == 0xCC:
                self.mode = 'func'
            else:
                self.mode = 'idle'
        elif self.mode == 'func':
            self.log.append(('FUNC', b))
            if b == 0xBE:
                self._send(self.scratch)
            elif b == 0x4E:
                self.mode, self.nwrite = 'recv', 0
            else:
                self.mode = 'idle'
        elif self.mode == 'recv':
            self.scratch[2 + self.nwrite] = b
            self.nwrite += 1
            if self.nwrite == 3:
                self.scratch[8] = crc8_maxim(self.scratch[:8])
                self.log.append(('WRITE', bytes(self.scratch[2:5])))
                self.mode = 'idle'


# --------------------------------------------------------------------------- NEC IR
def nec_decode(wave, cycles_per_us):
    """Decode an NEC infrared frame from the LED drive signal (38 kHz carrier bursts).

    Returns (address, ~address, command, ~command, carrier_hz) or raises AssertionError.
    Bursts are runs of carrier pulses separated by gaps shorter than 3 carrier periods."""
    us = cycles_per_us
    rises = [i for i in range(1, len(wave)) if wave[i] and not wave[i - 1]]
    assert len(rises) > 100, 'no carrier'
    bursts, start, last = [], rises[0], rises[0]
    for r in rises[1:]:
        if r - last > 80 * us:                         # 3 carrier periods = 79 us
            fall = next(i for i in range(last, len(wave)) if not wave[i])
            bursts.append((start, fall))
            start = r
        last = r
    fall = next(i for i in range(last, len(wave)) if not wave[i])
    bursts.append((start, fall))
    periods = [b - a for a, b in zip(rises, rises[1:]) if b - a < 80 * us]
    carrier = 1e6 * us / (sum(periods) / len(periods)) if periods else 0

    def near(v_us, target, tol=0.15):
        return abs(v_us - target) <= tol * target
    marks = [(b - a) / us for a, b in bursts]
    spaces = [(bursts[k + 1][0] - bursts[k][1]) / us for k in range(len(bursts) - 1)]
    assert near(marks[0], 9000) and near(spaces[0], 4500), (marks[0], spaces[0])
    assert len(bursts) == 34, f'{len(bursts)} bursts'      # leader, 32 bits, stop
    bits = []
    for k in range(1, 33):
        assert near(marks[k], 562.5, 0.25), marks[k]
        if near(spaces[k], 562.5, 0.25):
            bits.append(0)
        else:
            assert near(spaces[k], 1687.5, 0.2), spaces[k]
            bits.append(1)
    assert near(marks[33], 562.5, 0.25)
    by = [sum(bits[8 * j + i] << i for i in range(8)) for j in range(4)]
    return by[0], by[1], by[2], by[3], carrier


# --------------------------------------------------------------------------- USB low speed
def usb_ls_waveform(packets, cycles_per_bit=40.0, gap_bits=8):
    """D- and D+ levels, one pair per clock, for low-speed packets. Each packet is a list of
    bytes from the PID on; SYNC is added. NRZI (a 0 toggles the line), a 0 stuffed after six
    1s, an SE0 end-of-packet of two bit times, then J. Low speed idles in J (D- high)."""
    out, acc = [], 0.0

    def emit(dm, dp, nbits=1):
        nonlocal acc
        acc += nbits * cycles_per_bit
        n = int(acc)
        acc -= n
        out.extend([(dm, dp)] * n)
    emit(1, 0, gap_bits)
    for pkt in packets:
        bits = [(b >> i) & 1 for b in [0x80] + list(pkt) for i in range(8)]
        stuffed, run = [], 0
        for b in bits:
            stuffed.append(b)
            run = run + 1 if b else 0
            if run == 6:
                stuffed.append(0)
                run = 0
        level = 1
        for b in stuffed:
            if b == 0:
                level ^= 1
            emit(level, 1 - level)
        emit(0, 0, 2)
        emit(1, 0, gap_bits)
    return out


# --------------------------------------------------------------------------- blind protocols
def dshot_frame(throttle, telemetry=0):
    """DShot frame: 11-bit throttle, telemetry bit, 4-bit XOR of the other three nibbles."""
    v = (throttle << 1) | telemetry
    return (v << 4) | ((v ^ (v >> 4) ^ (v >> 8)) & 0xF)


def dshot_decode(wave, cycles_per_us):
    """Frames from a DShot600 line: a 1 is high ~1.25 us, a 0 ~0.625 us; frames are
    separated by more than 2 us of low. Returns (frames, high widths, bit periods) in cycles."""
    us = cycles_per_us
    rises = [i for i in range(1, len(wave)) if wave[i] and not wave[i - 1]]
    frames, cur, widths, periods = [], [], [], []
    for k, r in enumerate(rises):
        f = next(i for i in range(r, len(wave)) if not wave[i])
        widths.append(f - r)
        if cur and r - rises[k - 1] > 2.5 * us:
            frames.append(cur)
            cur = []
        elif cur:
            periods.append(r - rises[k - 1])
        cur.append(1 if (f - r) > 0.94 * us else 0)
    frames.append(cur)
    return [sum(b << (len(fr) - 1 - i) for i, b in enumerate(fr)) for fr in frames
            if len(fr) == 16], widths, periods


SENT_POLY = 0b1101            # x^4 + x^3 + x^2 + 1, without the x^4 term


def _sent_mul_x4(v):
    """v * x^4 mod (x^4 + x^3 + x^2 + 1)."""
    for _ in range(4):
        v <<= 1
        if v & 0x10:
            v = (v ^ 0x10) ^ SENT_POLY
    return v


def sent_crc4(nibbles):
    """SAE J2716 (2010) CRC-4 of the data nibbles: seed 0101, then one 0 nibble appended."""
    crc = 0b0101
    for n in list(nibbles) + [0]:
        crc = _sent_mul_x4(crc) ^ n
    return crc


def sent_decode(wave, cycles_per_tick_hint=None):
    """Falling-edge-to-falling-edge periods of a SENT line, in ticks calibrated from each
    56-tick sync pulse. Returns a list of frames: (status, data nibbles, crc, pause or None),
    and the low times (in ticks) of every pulse."""
    falls = [i for i in range(1, len(wave)) if wave[i - 1] and not wave[i]]
    lows = []
    for f in falls:
        r = next((i for i in range(f, len(wave)) if wave[i]), None)
        if r is not None:
            lows.append(r - f)
    periods = [b - a for a, b in zip(falls, falls[1:])]
    frames, k = [], 0
    while k < len(periods):
        tick = periods[k] / 56
        if cycles_per_tick_hint and abs(tick - cycles_per_tick_hint) > 0.1 * cycles_per_tick_hint:
            k += 1
            continue
        vals = [round(p / tick) for p in periods[k + 1:k + 10]]
        if len(vals) < 8:
            break
        nib = [v - 12 for v in vals[:8]]
        pause = vals[8] if len(vals) > 8 and vals[8] != 56 else None
        frames.append((nib[0], nib[1:7], nib[7], pause))
        k += 9 + (1 if pause is not None else 0)
    return frames, [lo / (periods[0] / 56) for lo in lows]


def wiegand26(facility, card):
    """26-bit Wiegand: even parity over the first 12 bits, 8-bit facility, 16-bit card,
    odd parity over the last 12 bits. Returns the bits, first bit first."""
    body = [(facility >> (7 - i)) & 1 for i in range(8)] + [(card >> (15 - i)) & 1
                                                             for i in range(16)]
    return [sum(body[:12]) & 1] + body + [1 - (sum(body[12:]) & 1)]


def wiegand_waveform(frames, width=100, gap=300, frame_gap=2000):
    """(DATA0, DATA1) levels per clock: a 0 pulses DATA0 low, a 1 pulses DATA1 low."""
    out = [(1, 1)] * frame_gap
    for bits in frames:
        for b in bits:
            out += [(1, 0) if b else (0, 1)] * width + [(1, 1)] * gap
        out += [(1, 1)] * frame_gap
    return out
