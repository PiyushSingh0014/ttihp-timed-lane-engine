"""MicroPython port for the Timed-Lane Engine on the Tiny Tapeout demo board (RP2350).

The chip's host port is SPI mode 0 on its own pins: ui_in[5] = SCK, ui_in[6] = CS_n,
ui_in[7] = MOSI, uo_out[7] = MISO. On the demo board those chip pins are wired to RP2350
GPIOs; pass the GPIO numbers of your board revision (the Tiny Tapeout MicroPython SDK
lists them as ui_in5, ui_in6, ui_in7 and uo_out7). Bit-banged SoftSPI works on any GPIO.

Keep SCK at or below clk/14 (about 4 MHz with a 60 MHz project clock) for reads.
Before using the chip, select the project and start its clock with the Tiny Tapeout SDK,
at the frequency the program images were assembled for (default 60 MHz).

Copy to the board: this file, model/tle/hostlib.py (as hostlib.py), and the JSON images
made on a PC with:  python -m tle.asm examples/i2c_controller.tla -o i2c.json
"""

import json
import time

from machine import Pin, SoftSPI

import hostlib


class SpiPort:
    def __init__(self, sck, mosi, miso, cs_n, baudrate=2000000):
        self.cs = Pin(cs_n, Pin.OUT, value=1)
        self.spi = SoftSPI(baudrate=baudrate, polarity=0, phase=0, bits=8, firstbit=SoftSPI.MSB,
                           sck=Pin(sck), mosi=Pin(mosi), miso=Pin(miso))

    def write(self, addr, words):
        buf = bytearray(3 + 4 * len(words))
        buf[0], buf[1], buf[2] = 0x02, (addr >> 8) & 0xFF, addr & 0xFF
        for i, w in enumerate(words):
            for k in range(4):
                buf[3 + 4 * i + k] = (w >> (24 - 8 * k)) & 0xFF
        self.cs(0)
        self.spi.write(buf)
        self.cs(1)

    def read(self, addr, n):
        self.cs(0)
        self.spi.write(bytes((0x03, (addr >> 8) & 0xFF, addr & 0xFF, 0)))   # + dummy byte
        data = self.spi.read(4 * n)
        self.cs(1)
        return [(data[4 * i] << 24) | (data[4 * i + 1] << 16) | (data[4 * i + 2] << 8)
                | data[4 * i + 3] for i in range(n)]

    def idle(self):
        time.sleep_us(20)


def load_json(tle, path, pads=None):
    with open(path) as fh:
        return tle.load(json.load(fh), pads=pads)


def demo_i2c_scan(port):
    """Example: load the I2C controller and list the 7-bit addresses that answer."""
    tle = hostlib.Tle(port, timeout=5000)
    tle.check_id()
    load_json(tle, 'i2c.json')
    i2c = hostlib.I2c(tle, lane=0)
    found = []
    for addr in range(0x08, 0x78):
        try:
            i2c.write(addr, [])
            found.append(addr)
        except hostlib.Nack:
            pass
    return found
