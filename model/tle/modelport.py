"""Ports that connect tle.hostlib to the golden model on a PC.

    from tle.model import Engine
    from tle.modelport import ModelPort
    from tle.hostlib import Tle, I2c

    port = ModelPort(Engine(), bus=my_bus)       # my_bus(uo, uio, oe) -> (ui[4:0], uio_in)
    tle = Tle(port)
    tle.load(json.load(open('i2c.json')))
    I2c(tle).write(0x50, [0x10, 0x5A])

`bus` is the outside world: it gets the pad outputs of each clock and returns the pad
inputs for the next one (device models from model/tests/buses.py fit here).
"""

from . import isa


class ModelPort:
    """Zero-time register access; idle() runs `chunk` clocks with the bus stepping."""

    def __init__(self, engine, bus=None, chunk=32):
        self.eng = engine
        self.bus = bus
        self.chunk = chunk
        self.last = (0, 0, 0)
        self.trace = None             # set to a list to record (uo, uio, oe) per clock

    def _addr_step(self, addr):
        return 0 if self.eng._is_port(addr) else 1

    def write(self, addr, words):
        for w in words:
            self.eng.write_reg(addr, w)
            addr += self._addr_step(addr)

    def read(self, addr, n):
        out = []
        for _ in range(n):
            out.append(self.eng.poke_reg(addr))
            addr += self._addr_step(addr)
        return out

    def step(self):
        ui, uio = (0, 0) if self.bus is None else self.bus(*self.last)
        self.last = self.eng.step((ui & 0x1F) | 0x40, uio)   # host CS_n high: port idle
        if self.trace is not None:
            self.trace.append(self.last)
        return self.last

    def idle(self):
        for _ in range(self.chunk):
            self.step()


class PinPort(ModelPort):
    """Register access through the chip's real 4-pin SPI host port (mode 0, ui_in[5] SCK,
    ui_in[6] CS_n, ui_in[7] MOSI, uo_out[7] MISO), bit by bit, exactly as the RP2350 does
    it. Slower than ModelPort, but it exercises the host protocol of docs/isa.md section 8."""

    def __init__(self, engine, bus=None, chunk=32, half_period=7):
        ModelPort.__init__(self, engine, bus, chunk)
        self.hp = half_period         # SCK half period in clocks (reads need >= 7 at 60 MHz)

    def _pin_step(self, sck, csn, mosi):
        ui, uio = (0, 0) if self.bus is None else self.bus(*self.last)
        ui = (ui & 0x1F) | (sck << 5) | (csn << 6) | (mosi << 7)
        self.last = self.eng.step(ui, uio)
        if self.trace is not None:
            self.trace.append(self.last)
        return self.last

    def _xfer(self, cmd, addr, words, nread):
        for _ in range(4):
            self._pin_step(0, 1, 0)
        bits = [(cmd >> (7 - i)) & 1 for i in range(8)]
        bits += [(addr >> (15 - i)) & 1 for i in range(16)]
        for w in words:
            bits += [(w >> (31 - i)) & 1 for i in range(32)]
        if nread:
            bits += [0] * (8 + 32 * nread)
        miso = []
        for b in bits:
            m = 0
            for _ in range(self.hp):
                m = (self._pin_step(0, 0, b)[0] >> 7) & 1
            miso.append(m)
            for _ in range(self.hp):
                self._pin_step(1, 0, b)
        for _ in range(4):
            self._pin_step(0, 1, 0)
        out = []
        rb = miso[32:]
        for k in range(nread):
            v = 0
            for b in rb[32 * k:32 * (k + 1)]:
                v = (v << 1) | b
            out.append(v)
        return out

    def write(self, addr, words):
        self._xfer(0x02, addr, list(words), 0)

    def read(self, addr, n):
        return self._xfer(0x03, addr, [], n)


def lane_fifo_addrs(lane):
    return isa.lane_addr(lane, isa.L_TXF), isa.lane_addr(lane, isa.L_RXF)
