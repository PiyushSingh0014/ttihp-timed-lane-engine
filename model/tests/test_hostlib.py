"""The host library (tle/hostlib.py) driving each program on the golden model through
tle/modelport.py, against the independent device models in buses.py."""

import os
import random

import pytest

from tle import hostlib, isa
from tle.asm import assemble_file
from tle.model import Engine
from tle.modelport import ModelPort, PinPort

import buses
from buses import I2cTarget, JtagTap, OneWireDevice, SwdTarget
from test_examples import EX
from test_protocols import OW_ROM


def image(name, clock_hz=60e6):
    return assemble_file(os.path.join(EX, name), clock_hz)


def test_register_map_matches_isa():
    assert hostlib.ID_VALUE == isa.ID_VALUE
    assert (hostlib.G_ID, hostlib.G_CTRL, hostlib.G_EVT) == (isa.G_ID, isa.G_CTRL, isa.G_EVT)
    assert (hostlib.LANE_BASE, hostlib.LANE_STRIDE) == (isa.LANE_BASE, isa.LANE_STRIDE)
    assert (hostlib.L_TXF, hostlib.L_RXF, hostlib.L_FSTAT) == (isa.L_TXF, isa.L_RXF, isa.L_FSTAT)
    assert hostlib.FIFO_DEPTH == isa.FIFO_DEPTH


def test_i2c_driver():
    tgt = I2cTarget(0x50, stretch=200)

    def bus(uo, uio, oe):
        scl = 0 if (oe >> 1) & 1 or tgt.scl_low else 1
        sda = 0 if oe & 1 or tgt.sda_low else 1
        tgt.step(scl, sda)
        return 0, sda | (scl << 1)
    tle = hostlib.Tle(ModelPort(Engine(), bus))
    tle.check_id()
    tle.load(image('i2c_controller.tla'))
    i2c = hostlib.I2c(tle)
    i2c.write(0x50, [0x10, 0x5A, 0xC3])
    assert i2c.write_read(0x50, [0x10], 2) == bytes([0x5A, 0xC3])
    with pytest.raises(hostlib.Nack):
        i2c.write(0x42, [0x00])
    with pytest.raises(hostlib.Nack):
        i2c.read(0x42, 1)
    assert tgt.log[-1] == ('P',)                         # the bus was released after the NACK
    expect = tgt.mem[tgt.ptr]                            # (a NACKed read does not move ptr)
    assert i2c.read(0x50, 1) == bytes([expect])


def test_jtag_driver():
    tap = JtagTap(idcode=0x0BA00477)
    tle = hostlib.Tle(ModelPort(Engine(), lambda uo, uio, oe: (
        tap.step(uo & 1, (uo >> 2) & 1, (uo >> 1) & 1), 0)))
    tle.load(image('jtag.tla'))
    jtag = hostlib.Jtag(tle)
    assert jtag.idcode() == 0x0BA00477
    jtag.scan_ir(JtagTap.USER, 4)
    jtag.scan_dr(0x89ABCDEF, 32)
    assert jtag.scan_dr(0, 32) == 0x89ABCDEF


def test_swd_driver():
    tgt = SwdTarget(idcode=0x4C013477)

    def bus(uo, uio, oe):
        d = (uio >> 2) & 1 if (oe >> 2) & 1 else (1 if tgt.drive is None else tgt.drive)
        tgt.step((uo >> 3) & 1, d)
        return 0, d << 2
    tle = hostlib.Tle(ModelPort(Engine(), bus))
    tle.load(image('swd.tla'))
    swd = hostlib.Swd(tle)
    assert swd.connect() == 0x4C013477
    swd.write_dp(0x4, 0x50000000)
    assert swd.read_dp(0x4) == 0xF0000000


def test_onewire_driver():
    dev = OneWireDevice(OW_ROM, cycles_per_us=6)

    def bus(uo, uio, oe):
        line = 0 if (oe >> 4) & 1 or dev.low else 1
        dev.step(line)
        return 0, line << 4
    tle = hostlib.Tle(ModelPort(Engine(), bus))
    tle.load(image('onewire.tla', 6e6))
    assert hostlib.OneWire(tle).read_rom() == OW_ROM


def test_can_driver_loopback():
    tle = hostlib.Tle(ModelPort(Engine(), lambda uo, uio, oe: (uo & (uo >> 1) & 1, 0)))
    pads = tle.load(image('can_tx.tla'))
    tle.load(image('can_rx.tla'), pads=pads)
    can = hostlib.Can(tle)
    assert can.send(0x123, b'\x01\x02\x03') is True      # acknowledged by our own receiver
    assert can.receive() == (0x123, 0, b'\x01\x02\x03')
    assert can.send(0x7FF, b'') is True
    assert can.receive() == (0x7FF, 0, b'')


def test_usb_ls_driver_loopback():
    tle = hostlib.Tle(ModelPort(Engine(), lambda uo, uio, oe: (0, (uio & oe & 3) | (~oe & 1))))
    pads = tle.load(image('usb_ls_tx.tla'))
    tle.load(image('usb_ls_rx.tla'), pads=pads)
    pkt = bytes([0x4B, 0xFF, 0x00, 0x7E]) + bytes([0x12, 0x34])
    bits = [(b >> i) & 1 for b in b'\x80' + pkt for i in range(8)]
    words = [len(bits) - 1] + [sum(b << i for i, b in enumerate(bits[k:k + 32]))
                               for k in range(0, len(bits), 32)]
    tle.send(1, words)
    assert hostlib.UsbLsRx(tle).packet() == pkt


def test_uart_through_the_pin_level_host_port():
    """Load and run through the real 4-wire SPI host port, as the RP2350 does."""
    port = PinPort(Engine(), lambda uo, uio, oe: (uo & 1 | 0, 0))   # TX (uo0) -> RX (ui0)
    tle = hostlib.Tle(port)
    tle.check_id()
    pads = tle.load(image('uart_tx.tla'))
    tle.load(image('uart_rx.tla'), pads=pads)
    uart = hostlib.Uart(tle)
    uart.write(b'TLE')
    assert uart.read(3) == b'TLE'


def test_blind_helpers_match_references():
    rnd = random.Random(5)
    for _ in range(50):
        nib = [rnd.randrange(16) for _ in range(6)]
        assert hostlib.sent_crc4(nib) == buses.sent_crc4(nib)
        t = rnd.randrange(2048)
        assert hostlib.dshot_frame(t, t & 1) == buses.dshot_frame(t, t & 1)
    w = sum(b << (25 - i) for i, b in enumerate(buses.wiegand26(77, 31337)))
    assert hostlib.wiegand26_decode(w) == (77, 31337)
    with pytest.raises(hostlib.TleError):
        hostlib.wiegand26_decode(w ^ 1)
    assert hostlib.crc8_maxim(OW_ROM[:7]) == OW_ROM[7]
