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
