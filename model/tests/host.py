"""Pin-level driver for the TLE host port (SPI mode 0 on ui_in[5]=SCK, [6]=CS_n, [7]=MOSI;
MISO on uo_out[7]). Works with anything that has step(ui_in, uio_in) -> (uo, uio, oe)."""

from tle import isa


class SpiHost:
    def __init__(self, dut, half_period=6, ui_extra=0, loop=None):
        self.dut = dut
        self.hp = half_period
        self.ui_extra = ui_extra & 0x1F
        self.loop = loop          # optional f(uo, uio, oe) -> (ui[4:0], uio_in) for loopbacks
        self.last = (0, 0, 0)

    def _step(self, sck, csn, mosi):
        extra, uio = self.ui_extra, 0
        if self.loop:
            extra, uio = self.loop(*self.last)
        ui = (extra & 0x1F) | (sck << 5) | (csn << 6) | (mosi << 7)
        self.last = self.dut.step(ui, uio)
        return self.last

    def idle(self, n):
        for _ in range(n):
            self._step(0, 1, 0)

    def transaction(self, cmd, addr, words_out, nread=0):
        self.idle(4)
        got = []
        bits = [(cmd >> (7 - i)) & 1 for i in range(8)]
        bits += [(addr >> (15 - i)) & 1 for i in range(16)]
        for w in words_out:
            bits += [(w >> (31 - i)) & 1 for i in range(32)]
        if nread:
            bits += [0] * (8 + 32 * nread)
        sampled = []
        for b in bits:
            miso = 0
            for _ in range(self.hp):
                uo, _, _ = self._step(0, 0, b)
                miso = (uo >> 7) & 1          # value just before the rising edge
            sampled.append(miso)
            for _ in range(self.hp):
                self._step(1, 0, b)
        self.idle(4)
        if nread:
            rb = sampled[24 + 8:]
            for k in range(nread):
                chunk = rb[32 * k: 32 * (k + 1)]
                got.append(int(''.join(map(str, chunk)), 2))
        return got

    def write(self, addr, words):
        self.transaction(0x02, addr, list(words))

    def read(self, addr, n):
        return self.transaction(0x03, addr, [], n)

    def load(self, image, start=True, merge_pads=None):
        """Load an assembler image with burst writes of contiguous registers."""
        writes = list(image['writes'])
        if merge_pads:
            writes = [(a, d | merge_pads.get(a, 0)) for a, d in writes]
        burst = []
        for addr, data in writes:
            if burst and addr == burst[0][0] + len(burst) and not self._is_port(addr):
                burst.append((addr, data))
            else:
                if burst:
                    self.write(burst[0][0], [d for _, d in burst])
                burst = [(addr, data)]
        if burst:
            self.write(burst[0][0], [d for _, d in burst])
        if start:
            self.write(image['start'][0], [image['start'][1]])

    @staticmethod
    def _is_port(addr):
        if isa.LANE_BASE <= addr < isa.LANE_BASE + isa.LANE_SLOTS * isa.LANE_STRIDE:
            return (addr - isa.LANE_BASE) % isa.LANE_STRIDE in (isa.L_TXF, isa.L_RXF)
        return False
