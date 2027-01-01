"""Lockstep differential test: RTL vs golden model, every pad, every cycle.

Each scenario runs closed-loop on the model (host SPI port at the pin level, loopbacks,
bus models), recording the pad inputs of every cycle. The same input sequence is then
replayed into the RTL (Icarus Verilog) and every output pad is compared on every cycle.
Any divergence is reported with the cycle number and both values.
"""

import os
import random
import shutil
import subprocess
import tempfile

import pytest

from tle import isa
from tle.asm import assemble_file, assemble_text
from tle.model import Engine

from buses import (dshot_frame, wiegand26, wiegand_waveform, I2cTarget, JtagTap, OneWireDevice, Ps2Device, SwdTarget,
                   nec_decode, sent_crc4, sent_decode, spi_controller_wave)
from host import SpiHost
from refs import can_frame_bits, lsb_bits, uart_waveform, usb_crc16

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
EX = os.path.join(ROOT, 'examples')
SRC = os.environ.get('TLE_RTL_DIR', os.path.join(ROOT, 'src'))
TB = os.path.join(ROOT, 'test', 'lockstep', 'tb_lockstep.v')
RTL = [os.path.join(SRC, f) for f in ('tt_um_piyushsingh0014_tle.v', 'tle_lane.v', 'tle_neural.v',
                                        'tle_repair.v')]


class Recorder:
    """Wraps the model; records every cycle's inputs and outputs."""

    def __init__(self):
        self.eng = Engine()
        self.ins, self.outs = [], []

    def step(self, ui=0, uio=0):
        o = self.eng.step(ui, uio)
        self.ins.append((ui & 0xFF) | ((uio & 0xFF) << 8))
        self.outs.append(o)
        return o

    def run(self, n, ui=0, uio=0):
        """Host idle (CS_n high) while external inputs are applied."""
        o = None
        for _ in range(n):
            o = self.step(ui | 0x40, uio)
        return o


def lane_words(fname, clock_hz=60e6):
    return assemble_file(os.path.join(EX, fname), clock_hz)


def boot(rec, host, *names, clock_hz=60e6):
    pads = {}
    mask = 0
    for nm in names:
        img = lane_words(nm, clock_hz)
        host.load(img, start=False, merge_pads=pads)
        for a, d in img['writes']:
            if isa.G_PADCFG <= a < isa.G_PADCFG + 4:
                pads[a] = pads.get(a, 0) | d
        mask |= img['start_mask']
    host.write(isa.G_CTRL, [mask | (mask << 4)])


# ------------------------------------------------------------------ scenarios
def sc_uart_loopback(rec, host):
    host.loop = lambda uo, uio, oe: (uo & 1, 0)          # TX (uo0) wired to RX (ui0)
    boot(rec, host, 'uart_tx.tla', 'uart_rx.tla')
    host.write(isa.lane_addr(0, isa.L_TXF), [0x55, 0xA3, 0x0F])
    uo = 0
    for _ in range(900):
        uo, _, _ = rec.step(0x40 | (uo & 1), 0)
    got = host.read(isa.lane_addr(1, isa.L_RXF), 3)
    assert [g >> 24 for g in got] == [0x55, 0xA3, 0x0F]


def sc_rxf_single_and_aborted_reads(rec, host):
    """One-word reads pop exactly one RX FIFO entry, and a read aborted mid-word pops none."""
    host.loop = lambda uo, uio, oe: (uo & 1, 0)
    boot(rec, host, 'uart_tx.tla', 'uart_rx.tla')
    data = [0x00, 0xFF, 0x5A, 0x81]
    host.write(isa.lane_addr(0, isa.L_TXF), data)
    uo = 0
    for _ in range(900):
        uo, _, _ = rec.step(0x40 | (uo & 1), 0)
    addr = isa.lane_addr(1, isa.L_RXF)
    bits = [(0x03 >> (7 - i)) & 1 for i in range(8)] + [(addr >> (15 - i)) & 1 for i in range(16)]
    host.idle(4)
    for b in bits + [0] * (8 + 12):                     # stop 12 bits into the first word
        for _ in range(host.hp):
            host._step(0, 0, b)
        for _ in range(host.hp):
            host._step(1, 0, b)
    host.idle(4)
    got = [host.read(addr, 1)[0] >> 24 for _ in data]
    assert got == data, got
    assert host.read(isa.lane_addr(1, isa.L_FSTAT), 1)[0] >> 4 & 7 == 0


def sc_uart_rx_offset(rec, host):
    host.ui_extra = 1                                   # idle-high RX line during host access
    boot(rec, host, 'uart_rx.tla')
    for v in uart_waveform([0x81, 0x7E], 20 * 1.02):
        rec.step(0x40 | v, 0)
    got = host.read(isa.lane_addr(1, isa.L_RXF), 2)
    assert [g >> 24 for g in got] == [0x81, 0x7E]


def sc_spi(rec, host):
    host.loop = lambda uo, uio, oe: (((uo >> 2) & 1) << 1, 0)   # MOSI (uo2) -> MISO (ui1)
    boot(rec, host, 'spi_master.tla')
    host.write(isa.lane_addr(2, isa.L_TXF), [0xA5 << 24, 0x3C << 24])
    uo = 0
    for _ in range(200):
        uo, _, _ = rec.step(0x40 | (((uo >> 2) & 1) << 1), 0)
    got = host.read(isa.lane_addr(2, isa.L_RXF), 2)
    assert [g & 0xFF for g in got] == [0xA5, 0x3C]


def sc_ws2812_joybus(rec, host):
    boot(rec, host, 'ws2812.tla', 'joybus.tla')
    host.write(isa.lane_addr(1, isa.L_TXF), [0xFF0055 << 8])
    host.write(isa.lane_addr(0, isa.L_TXF), [0x96 << 24])
    rec.run(2400)


def sc_can(rec, host):
    host.loop = lambda uo, uio, oe: (uo & 1, 0)          # bus = our TX (no other node yet)
    boot(rec, host, 'can_tx.tla')
    raw = can_frame_bits(0x123, [0xAB, 0xCD])
    padded = raw + [0] * (-len(raw) % 32)
    words = [(len(raw) - 1) << 16] + [int(''.join(map(str, padded[k:k + 32])), 2)
                                      for k in range(0, len(padded), 32)]
    from refs import can_wire_bits
    ack_at = len(can_wire_bits(0x123, [0xAB, 0xCD])[0]) + 1
    t0 = len(rec.outs)
    host.write(isa.lane_addr(0, isa.L_TXF), words)

    def sof():
        tx = [o[0] & 1 for o in rec.outs[t0:]]
        return next((t0 + i for i in range(1, len(tx)) if tx[i - 1] and not tx[i]), None)

    def bus(uo, uio, oe):
        s0 = sof()
        ack = s0 is not None and ack_at * 60 <= len(rec.outs) - s0 < (ack_at + 1) * 60
        return (uo & 1) & (0 if ack else 1), 0     # another node drives the ACK slot

    host.loop = bus
    for _ in range(60 * 75):
        extra, _ = bus(*host.last)
        host.last = rec.step(0x40 | extra, 0)
    evt = host.read(isa.G_EVT, 1)[0]
    assert evt & 0x0E == 0x04, hex(evt)               # frame sent, ACK seen, no arbitration loss


def sc_usb(rec, host):
    boot(rec, host, 'usb_ls_tx.tla')
    payload = [0x01, 0xFF, 0xFF]
    crc = usb_crc16(payload)
    bits = lsb_bits([0x80, 0xC3] + payload + [crc & 0xFF, crc >> 8])
    words = [len(bits) - 1] + [sum(b << i for i, b in enumerate(bits[k:k + 32]))
                               for k in range(0, len(bits), 32)]
    host.write(isa.lane_addr(1, isa.L_TXF), words[:4])
    rec.run(40 * 70)
    dm = [o[1] & 1 for o in rec.outs]
    assert sum(1 for a, b in zip(dm, dm[1:]) if a != b) > 20


def sc_manchester_ps2(rec, host):
    boot(rec, host, 'manchester_tx.tla', 'ps2_rx.tla')
    host.write(isa.lane_addr(2, isa.L_TXF), [0xC5A39F01])
    byte = 0x1C
    frame = [0] + [(byte >> i) & 1 for i in range(8)] + [1 - (bin(byte).count('1') & 1), 1]
    for b in frame:
        rec.run(20, uio=(1 << 2) | (b << 3))
        rec.run(20, uio=(0 << 2) | (b << 3))
    rec.run(40, uio=0x0C)
    host.read(isa.lane_addr(0, isa.L_RXF), 1)


def sc_dpll_soft(rec, host):
    src = """
.lane 1 dpll
.tick 3000000
.sample 50%
.sjw 12%
.window 49%
.decoder nrz
.readback
.tap 0 ui0
.sync_pin 0 both
.in_shift left auto 8
    sync soft
loop:
    in dec, 1
    jmp edge, loop
    jmp loop
"""
    host.load(assemble_text(src))
    rnd = random.Random(7)
    for k in range(120):
        b = rnd.randint(0, 1)
        rec.run(19 + (k % 3 == 0), ui=b)
        if k % 40 == 39:
            host.read(isa.lane_addr(1, isa.L_RXF), 1)


CRC_RX_PROG = """
.lane 2 crcrx
.decoder nrz
.tick 3000000
.sample 50%
.preset 0%
.tap 0 ui0
.sync_pin 0 fall
.crc poly={poly} width={width} init={init} residue={res} src=rx
.in_shift left
    set x, {nbits_m1}
    wait 1 pin 0
    sync arm                   ; hard sync on the start-bit edge
    wait 0 pin 0
    sync chain                 ; drop bits decoded while idle
    in dec, 1                  ; the start bit
    crc init
bit:
    in dec, 1
    jmp x--, bit
    jmp crc_ok, good
    evt set 5
    jmp done
good:
    evt set 4
done:
    jmp done
"""


def sc_crc_rx(rec, host):
    host.ui_extra = 1
    data = [0xC3, 0x5A, 0x01, 0x02]
    crc = usb_crc16(data)
    bits = lsb_bits(data) + [(crc >> i) & 1 for i in range(16)]
    host.load(assemble_text(CRC_RX_PROG.format(poly=0x8005, width=16, init='ones', res=0x800D,
                                               nbits_m1=len(bits) - 1)))
    rec.run(10, ui=1)
    for b in [0] + bits:
        rec.run(20, ui=b)
    rec.run(30, ui=1)
    assert host.read(isa.G_EVT, 1)[0] & 0x30 == 0x10    # CRC residue OK


def sc_registers(rec, host):
    """Read back every configuration register after random writes; host GPIO and IRQ pads."""
    rnd = random.Random(3)
    for lane in range(4):
        vals = [rnd.getrandbits(32) for _ in range(13)]
        host.write(isa.lane_addr(lane, 0), vals)
        host.read(isa.lane_addr(lane, 0), 13)
    host.write(isa.G_PADCFG, [0x05 | (0x05 << 8) | (0x46 << 16) | (0x86 << 24),
                              0, 0x45 | (0x85 << 8), 0])
    host.write(isa.G_HGPIO, [0x0301_0503])
    host.write(isa.G_EVT, [0x0101])
    rec.run(10)
    host.write(isa.G_FILT, [0x3_00FF])
    for k in range(60):
        rec.run(1, ui=(k * 37) & 0x1F, uio=(k * 11) & 0xFF)
    host.read(isa.G_ID, 7)


STUFF_PROG = """
.lane 0 stx
.tick 3000000
.encoder {code} pin 0
.stuff {n} {mode}
.out_shift left auto 32
.set_pins 0 1
.pad uo0 0
    set sym, 1
loop:
    out enc, 1
    jmp loop
.lane 1 srx
.tick 3000000
.sample 50%
.decoder {code}
.stuff {n} {mode}
.tap 0 ui0
.sync_pin 0 both
.sjw 10%
.window 45%
.preset 0%
.in_shift left auto 32
    sync soft
    wait 1 pin 0               ; line idle (the pad is low until the transmitter starts)
    sync arm                   ; hard sync on the first edge, soft sync after that
    wait 0 pin 0               ; first data edge
    sync chain                 ; start destuffing from here (like a CAN SOF)
rx:
    in dec, 1
    jmp rx
"""


def stuff_scenario(code, n, mode):
    def sc(rec, host):
        host.loop = lambda uo, uio, oe: (uo & 1, 0)
        img = assemble_text(STUFF_PROG.format(code=code, n=n, mode=mode))
        host.load(img)
        words = [0x0FFFFFFF, 0xF0000001, 0x7FFF8000, 0xFC0FC0FF]
        host.write(isa.lane_addr(0, isa.L_TXF), words)
        for _ in range(20 * 32 * 4 + 400):
            host.last = rec.step(0x40 | (host.last[0] & 1), 0)
        got = host.read(isa.lane_addr(1, isa.L_RXF), 4)
        assert got == words, [hex(g) for g in got]
    return sc


def sc_stuff_identical5(rec, host):
    stuff_scenario('nrz', 5, 'identical')(rec, host)


def sc_stuff_ones6_nrzi(rec, host):
    stuff_scenario('nrzi', 6, 'ones')(rec, host)


# ------------------------------------------------------------------ Phase D programs
def run_loop(rec, host, n):
    """Run n cycles with the host idle, the external bus model in host.loop stepping."""
    for _ in range(n):
        extra, uio = host.loop(*host.last)
        host.last = rec.step(0x40 | extra, uio)


def sc_i2c(rec, host):
    from test_protocols import i2c_word
    tgt = I2cTarget(0x50, stretch=150)

    def bus(uo, uio, oe):
        scl = 0 if (oe >> 1) & 1 or tgt.scl_low else 1
        sda = 0 if oe & 1 or tgt.sda_low else 1
        tgt.step(scl, sda)
        return 0, sda | (scl << 1)
    host.loop = bus
    boot(rec, host, 'i2c_controller.tla')
    txf = isa.lane_addr(0, isa.L_TXF)
    rxf = isa.lane_addr(0, isa.L_RXF)
    host.write(txf, [i2c_word(0xA0, start=True), i2c_word(0x30), i2c_word(0x6B, stop=True)])
    run_loop(rec, host, 6000)
    got = host.read(rxf, 3)                     # the RX FIFO holds 4 words: empty it first
    host.write(txf, [i2c_word(0xA0, start=True), i2c_word(0x30),
                     i2c_word(0xA1, start=True), i2c_word(ack=1, stop=True)])
    run_loop(rec, host, 8000)
    got += host.read(rxf, 4)
    assert [w >> 1 for w in got] == [0xA0, 0x30, 0x6B, 0xA0, 0x30, 0xA1, 0x6B], got
    assert tgt.mem[0x30] == 0x6B


def sc_jtag(rec, host):
    from test_protocols import jtag_reset, jtag_scan, jtag_words
    tap = JtagTap(idcode=0x4BA00477)
    host.loop = lambda uo, uio, oe: (tap.step(uo & 1, (uo >> 2) & 1, (uo >> 1) & 1), 0)
    boot(rec, host, 'jtag.tla')
    cyc, idx = jtag_scan(False, [0] * 32)
    seq = jtag_reset() + cyc
    words = jtag_words(seq)
    assert len(words) <= 4
    host.write(isa.lane_addr(0, isa.L_TXF), words)
    run_loop(rec, host, len(words) * 16 * 60 + 200)
    got = host.read(isa.lane_addr(0, isa.L_RXF), len(words))
    tdo = [(w >> (16 + i)) & 1 for w in got for i in range(16)]
    off = len(jtag_reset())
    assert sum(tdo[off + i] << k for k, i in enumerate(idx)) == 0x4BA00477


def sc_swd(rec, host):
    from test_protocols import swd_line_reset, swd_read_cmds
    tgt = SwdTarget(idcode=0x2BA01477)

    def bus(uo, uio, oe):
        host_oe = (oe >> 2) & 1
        d = (uio >> 2) & 1 if host_oe else (1 if tgt.drive is None else tgt.drive)
        tgt.step((uo >> 3) & 1, d)
        return 0, d << 2
    host.loop = bus
    boot(rec, host, 'swd.tla')
    words = swd_line_reset() + swd_read_cmds(0, 0x0)
    txf = isa.lane_addr(1, isa.L_TXF)
    for k, n in ((0, 1800), (4, 600), (8, 1400)):  # at most 4 words fit in the TX FIFO
        host.write(txf, words[k:k + 4])
        run_loop(rec, host, n)
    got = host.read(isa.lane_addr(1, isa.L_RXF), 3)
    assert got[1] == 0x2BA01477, [hex(g) for g in got]


def sc_spi_target(rec, host):
    host.ui_extra = 0x08                                 # CS_n high while the host loads
    boot(rec, host, 'spi_target.tla')
    host.write(isa.lane_addr(2, isa.L_TXF), [0xA5 << 24, 0x3C << 24])
    wave, rises = spi_controller_wave([[0x12, 0x34], [(0x0F, 3)], [0x77]])
    miso = []
    for cs, sck, mosi in wave:
        uo = rec.step(0x40 | (sck << 2) | (cs << 3) | (mosi << 4), 0)[0]
        miso.append((uo >> 5) & 1)
    got = host.read(isa.lane_addr(2, isa.L_RXF), 3)
    assert [g & 0xFF for g in got] == [0x12, 0x34, 0x77], got
    bits = [miso[r[0]] for r in rises[:16]]
    assert bits == [(0xA5 >> (7 - i)) & 1 for i in range(8)] + [(0x3C >> (7 - i)) & 1
                                                               for i in range(8)]


def sc_ps2_host_tx(rec, host):
    from test_protocols import ps2_odd_parity
    dev = Ps2Device(half=30, inhibit=590, start_delay=50)

    def bus(uo, uio, oe):
        clk = 0 if (oe >> 2) & 1 or dev.clk_low else 1
        data = 0 if (oe >> 3) & 1 or dev.data_low else 1
        dev.step(clk, data)
        return 0, (clk << 2) | (data << 3)
    host.loop = bus
    boot(rec, host, 'ps2_host_tx.tla', clock_hz=6e6)
    host.write(isa.lane_addr(0, isa.L_TXF), [0xF4 | (ps2_odd_parity(0xF4) << 8)])
    run_loop(rec, host, 3200)
    assert dev.log == [('RX', 0xF4, True, True)], dev.log
    assert host.read(isa.lane_addr(0, isa.L_RXF), 1)[0] >> 31 == 0


def sc_onewire(rec, host):
    from test_protocols import OW_ROM, ow_byte
    dev = OneWireDevice(OW_ROM, cycles_per_us=6)

    def bus(uo, uio, oe):
        line = 0 if (oe >> 4) & 1 or dev.low else 1
        dev.step(line)
        return 0, line << 4
    host.loop = bus
    boot(rec, host, 'onewire.tla', clock_hz=6e6)
    host.write(isa.lane_addr(1, isa.L_TXF), [1, ow_byte(0x33), ow_byte(0xFF), ow_byte(0xFF)])
    run_loop(rec, host, 17000)
    got = host.read(isa.lane_addr(1, isa.L_RXF), 4)
    assert got[0] >> 31 == 0 and [g >> 24 for g in got[1:]] == [0x33, OW_ROM[0], OW_ROM[1]]


def sc_usb_tx_rx(rec, host):
    from test_protocols import usb_data_packet, usb_rx_decode
    host.loop = lambda uo, uio, oe: (0, (uio & oe & 3) | (~oe & 1))   # D- pull-up
    boot(rec, host, 'usb_ls_tx.tla', 'usb_ls_rx.tla')
    bits = lsb_bits([0x80] + usb_data_packet([0xFF, 0xFF, 0x3C]))
    words = [len(bits) - 1] + [sum(b << i for i, b in enumerate(bits[k:k + 32]))
                               for k in range(0, len(bits), 32)]
    host.write(isa.lane_addr(1, isa.L_TXF), words)
    run_loop(rec, host, 40 * (len(bits) + 20))
    st = host.read(isa.lane_addr(0, isa.L_FSTAT), 1)[0]
    got = host.read(isa.lane_addr(0, isa.L_RXF), (st >> 4) & 7)
    assert usb_rx_decode(got) == bits


def sc_can_tx_rx(rec, host):
    from test_protocols import can_body, can_rx_bits
    host.loop = lambda uo, uio, oe: (uo & (uo >> 1) & 1, 0)   # bus = TX AND the ACK
    boot(rec, host, 'can_tx.tla', 'can_rx.tla')
    raw = can_frame_bits(0x0F0, [0x5A])
    padded = raw + [0] * (-len(raw) % 32)
    words = [(len(raw) - 1) << 16] + [int(''.join(map(str, padded[k:k + 32])), 2)
                                      for k in range(0, len(padded), 32)]
    host.write(isa.lane_addr(0, isa.L_TXF), words)
    run_loop(rec, host, 60 * 75)
    evt = host.read(isa.G_EVT, 1)[0]
    assert evt & 0x3E == 0x14, hex(evt)                # sent + ACK seen, received OK
    got = host.read(isa.lane_addr(1, isa.L_RXF), 2)
    assert can_rx_bits(got, 1) == can_body(0x0F0, [0x5A])


def sc_blind_dshot_wiegand(rec, host):
    host.loop = lambda uo, uio, oe: (0, 0x60)            # Wiegand DATA0/DATA1 idle high
    boot(rec, host, 'blind/dshot600.tla', 'blind/wiegand_rx.tla')
    host.write(isa.lane_addr(0, isa.L_TXF), [dshot_frame(1046, 1) << 16])
    host.write(isa.lane_addr(1, isa.L_TXF), [25])
    bits = wiegand26(42, 0x1234)
    for d0, d1 in wiegand_waveform([bits], width=40, gap=80, frame_gap=200):
        rec.step(0x40, (d0 << 5) | (d1 << 6))
    got = host.read(isa.lane_addr(1, isa.L_RXF), 1)[0]
    assert got == sum(b << (25 - i) for i, b in enumerate(bits)), hex(got)


def sc_nec_ir_tx(rec, host):
    """NEC infrared frame with its 38 kHz carrier, assembled for a 1 MHz clock (1 cycle = 1 us)
    so the 67.5 ms frame fits in a short simulation; the lane counts the same ticks."""
    boot(rec, host, 'nec_ir_tx.tla', clock_hz=1e6)
    addr, cmd = 0x04, 0x08
    host.write(isa.lane_addr(2, isa.L_TXF),
               [addr | ((~addr & 0xFF) << 8) | (cmd << 16) | ((~cmd & 0xFF) << 24)])
    t0 = len(rec.outs)
    rec.run(70000)
    wave = [(o[0] >> 6) & 1 for o in rec.outs[t0:]]
    assert nec_decode(wave, 1)[:4] == (addr, ~addr & 0xFF, cmd, ~cmd & 0xFF)


def sc_blind_sent_tx(rec, host):
    """SENT (blind protocol): two frames, the host topping up the TX FIFO over SPI."""
    boot(rec, host, 'blind/sent_tx.tla', clock_hz=6e6)
    f1 = (0, [0x1, 0x2, 0x3, 0xA, 0xB, 0xC])
    f2 = (0x8, [0xF, 0x0, 0x8, 0x7, 0x5, 0x5])
    pulses = []
    for st, data in (f1, f2):
        pulses += [56, 12 + st] + [12 + d for d in data] + [12 + sent_crc4(data), 100]
    words = [sum(p << (8 * i) for i, p in enumerate(pulses[k:k + 4]))
             for k in range(0, len(pulses), 4)]
    t0 = len(rec.outs)
    host.write(isa.lane_addr(2, isa.L_TXF), words[:4])
    rest = words[4:]
    while rest:
        rec.run(400)
        if host.read(isa.lane_addr(2, isa.L_FSTAT), 1)[0] & 7 < isa.FIFO_DEPTH:
            host.write(isa.lane_addr(2, isa.L_TXF), [rest.pop(0)])
    rec.run(sum(pulses) * 18)
    frames, lows = sent_decode([(o[0] >> 4) & 1 for o in rec.outs[t0:]], 18)
    assert frames[0][:3] == (f1[0], f1[1], sent_crc4(f1[1]))
    assert frames[1][:3] == (f2[0], f2[1], sent_crc4(f2[1]))


MILLER = """
; python -m tle.train miller --rate 937500 --edge 3.125% (with 60 rounds and 2 tries)
; proven for all data: edges within +-3.1% of a bit, and a false pulse of up to 12 clocks
.neuron 0  3 -1  1 -1 -1 -1  0  2  5  6  7  7  5  7  7  4
.neuron 1  1  5  5  3  5  5  3  2  2  2  1 -1 -3  5  0 -6
.neuron 2  2 -1  1  3 -2 -4 -4 -7  3  3  5  7  3  7  7  5
.table 0x042404300c202420
"""


def sc_neural_miller(rec, host):
    """The trained decoder reads Miller code, which the one-sample receiver cannot, with false
    pulses at the proven limit; lane 1 reads it too, from its own weights."""
    from test_neural import PROGRAM, waveform
    from tle import asm, train
    rnd = random.Random(12)
    bits = [rnd.getrandbits(1) for _ in range(104)]
    wave, idle = waveform(train.CODES['miller'], bits, 64, rnd, move=2, pulse=12)
    for lane in (0, 1):
        host.load(asm.assemble_text(PROGRAM.format(
            lane=lane, rate=937500, preset=1 / 64, sjw=0, decoder=MILLER, edges='both',
            soft='nop', idle=idle, start=1 - idle)), start=False)
    host.ui_extra = idle
    host.write(isa.G_CTRL, [0x33])
    for v in wave:
        rec.step(0x40 | v, 0)
    for lane in (0, 1):
        words = host.read(isa.lane_addr(lane, isa.L_RXF), 3)
        got = [(w >> (31 - i)) & 1 for w in words for i in range(32)]
        assert got[3:] == bits[3:96]
    host.read(isa.lane_addr(0, isa.L_PCFLAGS), 1)


def sc_neural_long_bit(rec, host):
    """Short pulses hold the bit clock back, so the sums of one bit reach their limit of 511."""
    from tle import asm
    text = """
.lane 2 long
.tick 937500
.decoder neural
.neuron 0  7 7 7 7 7 7 7 7 7 7 7 7 7 7 7 7
.neuron 1  -7 -7 -7 -7 -7 -7 -7 -7 -7 -7 -7 -7 -7 -7 -7 -7
.neuron 2  1 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1
.table 0x2222222222222222
.tap 0 ui0
.sync_pin 0 fall
.sjw 25%
.window 49%
.in_shift left auto 8
    sync soft
rx: in dec, 1
    jmp rx
"""
    host.ui_extra = 1
    host.load(asm.assemble_text(text), start=False)
    host.write(isa.G_CTRL, [0x44])
    top = 0
    for pulses in (30, 60, 90, 120, 150, 180):
        for _ in range(pulses):
            for v in (0, 0, 1, 1, 1, 1, 1, 1, 1, 1):
                rec.step(0x40 | v, 0)
                top = max(top, rec.eng.lanes[2].acc0)
        rec.run(200, ui=1)
    assert top == isa.ACC_MAX
    got = host.read(isa.lane_addr(2, isa.L_RXF), 2)
    assert got[0] & 0xFF == 0xFF


def sc_repair_far(rec, host):
    """Bits after number 126 of a frame are never repaired. The CRC is one parity bit, wrong in
    both frames; the only uncertain bit is number ~60, then number ~140."""
    from tle import asm
    text = """
.lane 0 far
.tick 7500000
.decoder neural
.neuron 0  7 7 7 7 7 7 7 7 7 7 7 7 7 7 7 7
.neuron 1  0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
.neuron 2  0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
.table 0xaaaaaaaaaaaaaaaa
.repair 5
.crc poly=1 width=1 init=zeros residue=1 src=rx
.tap 0 ui0
.in_shift left
    sync chain
    crc init
    set x, 4
outer:
    set y, 31
more:
    in dec, 1
    jmp y--, more
    jmp x--, outer
    crc fix [16]
    mov isr, fix
    push
end:
    jmp end
"""
    for weak in (60, 140):
        host.ui_extra = 1
        host.write(isa.G_CTRL, [0])
        host.load(asm.assemble_text(text), start=False)
        host.write(isa.G_CTRL, [0x11])
        rec.run(8 * weak, ui=1)
        rec.run(3, ui=0)
        rec.run(8 * (170 - weak), ui=1)
        word = host.read(isa.lane_addr(0, isa.L_RXF), 1)[0]
        assert word == 0xFFFFFFFF if weak > 126 else 55 < word & 0xFF < 65, hex(word)
        host.read(isa.lane_addr(0, isa.L_PCFLAGS), 1)


def sc_can_repair(rec, host):
    """A clean CAN frame, then one with two weak bits that lane 0 repairs."""
    from refs import stuff
    from test_neural import can_bits, can_words_to_bits, weak_bits
    from tle import hostlib
    boot(rec, host, 'can_rx_repair.tla')
    rnd = random.Random(0)
    for weak in (0, 2):
        bits = can_bits(rnd, 1)
        host.ui_extra = 1
        rec.run(200, ui=0x41)
        for v in weak_bits(stuff(bits, 5, True), 60, rnd, weak):
            rec.step(0x40 | v, 0)
        rec.run(200, ui=0x41)
        words = host.read(isa.lane_addr(0, isa.L_RXF), 3)
        fixed, n = hostlib.repair(can_words_to_bits(words[:-1], len(bits)), words[-1])
        assert fixed == bits and n == weak
        host.read(isa.lane_addr(0, isa.L_PCFLAGS), 1)


REPAIR_FUZZ = """
.lane 0 fuzz
.tick {rate}
.decoder neural
{weights}
.repair {thr} {pair}
.crc poly={poly:#x} width={width} init=ones residue={res:#x} src=rx
{stuff}
.in_shift left
.tap 0 ui0
.sync_pin 0 {edges}
.sjw {sjw}%
    sync chain
    sync {soft}
.wrap_target
    crc init
    set x, {m}
outer:
    set y, {n}
more:
    in dec, 1
    jmp y--, more
    jmp x--, outer
    crc fix [{wait}]
    mov isr, fix
    push noblock
    jmp fixed, yes
    evt set 1
    jmp again
yes:
    evt set 2
again:
    {gap}
.wrap
"""


def repair_fuzz(rec, host, seed, rounds=6):
    """Frame repair with random CRCs, weights, thresholds and data, many short frames each."""
    from tle import asm
    rnd = random.Random(seed)
    for _ in range(rounds):
        host.write(isa.G_CTRL, [0])
        width = rnd.choice([1, 2, 3, 4, 5, 6, 7, 8, 8, 10, 12, 15, 16, 16, 17, 24])
        host.load(asm.assemble_text(REPAIR_FUZZ.format(
            thr=rnd.choice([63, 63, 40, 20, 5]), pair=rnd.choice(['', 'pair']), width=width,
            poly=rnd.getrandbits(width) | 1, res=rnd.getrandbits(width), n=rnd.choice([3, 7, 12, 20, 31]),
            m=rnd.choice([0, 0, 0, 1, 4]),
            stuff=rnd.choice(['', '.stuff 3 identical', '.stuff 2 ones']),
            gap=rnd.choice([f'nop [{rnd.randint(0, 15)}]', 'sync arm', 'sync hard']),
            soft=rnd.choice(['off', 'soft']), edges=rnd.choice(['rise', 'fall', 'both']),
            sjw=rnd.randint(1, 49),
            wait=rnd.choice([0, 5, 15, 16, 16, 16]), rate=rnd.choice([7500000, 7500000, 2000000, 500000]),
            weights='\n'.join([f'.neuron {k} ' + ' '.join(str(rnd.randint(-7, 7)) for _ in range(16))
                               for k in range(3)] + [f'.table {rnd.getrandbits(64):#x}']))),
            start=False)
        host.write(isa.G_CTRL, [0x11])
        level, run = 0, 4

        def noise(*_):                                  # ui0 is noisy, quiet or in between
            nonlocal level, run
            if rnd.randrange(600) == 0:
                run = rnd.choice([2, 4, 9, 20, 9999])
            level ^= rnd.randrange(run) == 0
            return level, 0
        host.loop = noise
        for _ in range(4):
            host.read(isa.lane_addr(0, isa.L_RXF), 4)
            host.read(isa.lane_addr(0, isa.L_PCFLAGS), 1)
        host.read(isa.G_EVT, 1)
        host.loop = None


SCENARIOS = {f.__name__[3:]: f for f in (sc_uart_loopback, sc_rxf_single_and_aborted_reads,
                                         sc_uart_rx_offset, sc_spi,
                                         sc_ws2812_joybus, sc_can, sc_usb, sc_manchester_ps2,
                                         sc_dpll_soft, sc_crc_rx, sc_registers,
                                         sc_stuff_identical5, sc_stuff_ones6_nrzi,
                                         sc_i2c, sc_jtag, sc_swd, sc_spi_target,
                                         sc_ps2_host_tx, sc_onewire, sc_usb_tx_rx,
                                         sc_can_tx_rx, sc_blind_dshot_wiegand, sc_nec_ir_tx,
                                         sc_blind_sent_tx, sc_neural_miller,
                                         sc_neural_long_bit, sc_repair_far, sc_can_repair)}


# ------------------------------------------------------------------ runner
@pytest.fixture(scope='session')
def rtl_sim():
    if not shutil.which('iverilog'):
        pytest.skip('iverilog not installed')
    d = tempfile.mkdtemp(prefix='tle_lockstep_')
    vvp = os.path.join(d, 'tb.vvp')
    subprocess.run(['iverilog', '-g2012', '-o', vvp, '-I', SRC, TB] + RTL, check=True)
    return d, vvp


def run_rtl(rtl_sim, name, ins):
    d, vvp = rtl_sim
    stim = os.path.join(d, f'{name}.hex')
    out = os.path.join(d, f'{name}.out')
    with open(stim, 'w') as fh:
        fh.write('\n'.join(f'{v:04x}' for v in ins) + '\n')
    subprocess.run(['vvp', '-n', vvp, f'+STIM={stim}', f'+OUT={out}', f'+N={len(ins)}'],
                   check=True, capture_output=True)
    with open(out) as fh:
        return [(int(l[0:2], 16), int(l[2:4], 16), int(l[4:6], 16)) for l in fh.read().split()]


@pytest.mark.parametrize('name', list(SCENARIOS))
def test_lockstep(rtl_sim, name):
    rec = Recorder()
    host = SpiHost(rec, half_period=6, ui_extra=0)
    SCENARIOS[name](rec, host)
    rtl = run_rtl(rtl_sim, name, rec.ins)
    assert len(rtl) == len(rec.outs)
    for cyc, (m, r) in enumerate(zip(rec.outs, rtl)):
        if m != r:
            ctx = [(c, rec.outs[c], rtl[c]) for c in range(max(0, cyc - 3), min(len(rtl), cyc + 3))]
            pytest.fail(f'{name}: first mismatch at cycle {cyc}: model uo/uio/oe='
                        f'{m[0]:02x}/{m[1]:02x}/{m[2]:02x} rtl={r[0]:02x}/{r[1]:02x}/{r[2]:02x}\n'
                        + '\n'.join(f'  {c}: model {a} rtl {b}' for c, a, b in ctx))


# ------------------------------------------------------------------ constrained random
def random_scenario(seed, cycles=3000):
    """Random instruction words, random configuration, random pad routing and random pad
    inputs on all four lanes; host pushes TX FIFO words and pops RX FIFOs while it runs.
    Every 24-bit word is a defined instruction (reserved encodings execute as NOP), so the
    model and the RTL must agree on all of them."""
    def sc(rec, host):
        rnd = random.Random(seed)
        for lane in range(4):
            cfg = [rnd.getrandbits(32) for _ in range(13)]
            # bias towards useful settings: frequent ticks, sometimes exact powers of two
            cfg[isa.L_NCO0] = rnd.choice([1 << rnd.randint(19, 23), rnd.getrandbits(23) | 1 << 20])
            cfg[isa.L_NCO1] = rnd.getrandbits(24)
            chain = cfg[isa.L_CHAIN]
            chain = (chain & ~(7 << 11)) | (rnd.choice([0, 1, 2, 3, 5, 6]) << 11)
            cfg[isa.L_CHAIN] = chain
            host.write(isa.lane_addr(lane, 0), cfg)
            prog = []
            for _ in range(32):
                w = rnd.getrandbits(24)
                if rnd.random() < 0.6:                    # mostly no delay, sometimes no tick
                    w &= ~(0x1F << 13)
                prog.append(w)
            host.write(isa.imem_addr(lane, 0), prog)
            weights = random.Random(seed * 4 + lane)         # the decoder may be on: load its latches too
            host.write(isa.wmem_addr(lane, 0), [weights.getrandbits(32) for _ in range(8)])
        host.write(isa.G_PADCFG, [rnd.getrandbits(32) for _ in range(4)])
        host.write(isa.G_FILT, [rnd.getrandbits(18)])
        host.write(isa.G_EVT, [rnd.getrandbits(16)])
        host.write(isa.G_CTRL, [0xFF])
        ui, uio = 0, 0
        for cyc in range(cycles):
            if rnd.random() < 0.08:
                ui ^= 1 << rnd.randint(0, 4)
            if rnd.random() < 0.08:
                uio ^= 1 << rnd.randint(0, 7)
            if cyc % 500 == 250:
                lane = rnd.randint(0, 3)
                host.ui_extra = ui
                host.write(isa.lane_addr(lane, isa.L_TXF), [rnd.getrandbits(32) for _ in range(2)])
                host.read(isa.lane_addr(rnd.randint(0, 3), isa.L_RXF), 1)
                host.read(isa.lane_addr(lane, isa.L_PCFLAGS), 6)
            rec.step(0x40 | ui, uio)
    return sc


N_RANDOM = int(os.environ.get('TLE_RANDOM_SEEDS', '12'))


@pytest.mark.parametrize('seed', range(N_RANDOM))
def test_lockstep_random(rtl_sim, seed):
    rec = Recorder()
    host = SpiHost(rec, half_period=6)
    random_scenario(seed)(rec, host)
    rtl = run_rtl(rtl_sim, f'random{seed}', rec.ins)
    toggles = sum(1 for a, b in zip(rec.outs, rec.outs[1:]) if a != b)
    assert toggles > 20, 'scenario produced too little activity to be useful'
    for cyc, (m, r) in enumerate(zip(rec.outs, rtl)):
        if m != r:
            pytest.fail(f'seed {seed}: first mismatch at cycle {cyc}: model {m} rtl {r}')


# ------------------------------------------------------------------ constrained random, coding chain
def random_chain_scenario(seed, cycles=6000, neural=False):
    """Constrained-random stimulus aimed at the coding chain and the timing hardware (added in
    Phase E2 after the coverage report showed the fully random stimulus rarely reaches them).
    Configuration is random but self-consistent: frequent NCO ticks, a real line code, bit
    stuffing, CRC, DPLL tracking, and taps that loop each lane's own encoder pins back into its
    RX chain. Programs are random instruction words drawn with weights that favour `out enc`,
    `set sym`, `in dec`, `sync`, `crc` and conditional jumps. With `neural`, most lanes use the
    trained decoder with random weights and tables, and lane 0 repairs frames."""
    def sc(rec, host):
        rnd = random.Random(1000 + seed)
        pick = rnd.choice

        def word(op, a, tick=None):
            if tick is None:
                tick = pick([0, 0, 1, 1, 2, 3])
            sd = 0 if rnd.random() < 0.8 else rnd.getrandbits(5)
            return isa.encode(op, tick, sd, a & 0x1FFF)

        def instr():
            r = rnd.random()
            O = isa.OP
            if r < 0.14:
                return word(O['OUT'], (5 << 5) | 1)                            # out enc, 1
            if r < 0.22:
                return word(O['OUT'], rnd.getrandbits(8))                      # any out
            if r < 0.30:
                return word(O['SET'], (4 << 8) | rnd.getrandbits(2), 1)       # set sym
            if r < 0.36:
                return word(O['SET'], (rnd.randint(0, 3) << 8) | rnd.getrandbits(8))
            if r < 0.44:
                return word(O['IN'], (4 << 5) | 1)                             # in dec, 1
            if r < 0.50:
                return word(O['IN'], rnd.getrandbits(8))
            if r < 0.62:
                return word(O['JMP'], (rnd.randint(0, 15 if neural else 14) << 5) | rnd.getrandbits(5))
            if r < 0.70:
                return word(O['SYNC'], rnd.getrandbits(3))
            if r < 0.74:
                return word(O['CRC'], rnd.getrandbits(2))
            if r < 0.78:
                return word(O['CMP'], rnd.getrandbits(1))
            if r < 0.82:
                return word(O['PUSHPULL'], rnd.getrandbits(8))
            if r < 0.87:
                return word(O['MOV'], rnd.getrandbits(8))
            if r < 0.91:
                return word(O['ADD'], rnd.getrandbits(9))
            if r < 0.95:
                return word(O['EVT'], rnd.getrandbits(5))
            if r < 0.97:
                return word(O['WAIT'], rnd.getrandbits(8))
            return word(O['CFG'], rnd.getrandbits(1))

        def program():
            prog = [instr() for _ in range(32)]
            for i, w in enumerate(prog):             # no jump to itself (a dead end)
                op, tick, sd, a = isa.fields(w)
                if op == isa.OP['JMP'] and a & 0x1F == i:
                    prog[i] = isa.encode(op, tick, sd, (a & ~0x1F) | ((i + 1) & 0x1F))
            return prog

        for lane in range(isa.N_LANES):
            width = pick([0, 1, 3, 5, 8, 16, rnd.randint(1, 31)])
            if neural and lane == isa.FIX_LANE and rnd.random() < .8:
                width = rnd.randint(1, 8)                # short CRCs are often repairable
            own = [isa.SRC_LANE + 2 * lane, isa.SRC_LANE + 2 * lane + 1]
            taps = [pick(own + own + [rnd.randint(0, 31)]) for _ in range(8)]
            vals = dict(
                pull_thresh=rnd.getrandbits(5), push_thresh=rnd.getrandbits(5),
                out_right=rnd.getrandbits(1), in_right=rnd.getrandbits(1),
                autopull=int(rnd.random() < 0.3), autopush=int(rnd.random() < 0.3),
                side_count=pick([0, 0, 1, 2]), side_opt=rnd.getrandbits(1),
                wrap_top=31, wrap_bottom=pick([0, 0, rnd.getrandbits(5)]),
                out_base=rnd.getrandbits(3), out_count=rnd.randint(0, 8),
                set_base=rnd.getrandbits(3), set_count=rnd.randint(0, 8),
                side_base=rnd.getrandbits(3), jmp_tap=rnd.getrandbits(3),
                sync_tap=rnd.getrandbits(3), sync_edge=rnd.getrandbits(2),
                inc0=rnd.randint(1 << 20, 1 << 22), inc1=rnd.randint(1 << 19, 1 << 22),
                sp0=rnd.getrandbits(8), sp1=rnd.getrandbits(8), hs_preset=rnd.getrandbits(8),
                sjw=rnd.randint(0, 64), window=rnd.randint(0, 127),
                rx_en=int(rnd.random() < 0.95), tx_code=rnd.randint(0, 2),
                rx_nrzi=rnd.getrandbits(1), invert=int(rnd.random() < 0.2),
                nrzi_one_toggles=rnd.getrandbits(1), diff=int(rnd.random() < 0.3),
                enc_pin=rnd.randint(0, 1) if rnd.random() < 0.8 else rnd.getrandbits(3),
                stuff_n=pick([0, 1, 2, 3, 5, 6]), stuff_identical=rnd.getrandbits(1),
                rbk_en=rnd.getrandbits(1), crc_src_rx=rnd.getrandbits(1),
                man_pol=rnd.getrandbits(1), crc_init_ones=rnd.getrandbits(1),
                crc_xor_ones=rnd.getrandbits(1), crc_width=width,
                crc_poly=rnd.getrandbits(32), crc_res=rnd.getrandbits(32),
                match0=rnd.getrandbits(16), mask0=pick([0, 1, 3, 0xF, rnd.getrandbits(16)]),
                match1=rnd.getrandbits(16), mask1=pick([0, 1, 3, 0xF, rnd.getrandbits(16)]))
            for i, t in enumerate(taps):
                vals[f'tap{i}'] = t
            if neural:
                vals.update(nn_en=int(rnd.random() < .8), rx_en=1, fix_pair=rnd.getrandbits(1),
                            fix_thr=pick([63, 63, rnd.getrandbits(6)]),
                            crc_src_rx=int(rnd.random() < .8))
                host.write(isa.wmem_addr(lane, 0), [rnd.getrandbits(32) for _ in range(8)])
            regs = isa.pack_fields(vals)
            host.write(isa.lane_addr(lane, 0), [regs.get(r, 0) for r in range(13)])
            host.write(isa.imem_addr(lane, 0), program())
        # route lane pins to every pad (uo7 is MISO), so the lockstep compare sees them
        pads = [0] * 16
        for q in range(16):
            if q != 7:
                src = 1 + q % isa.N_LANES
                bit = pick([0, 1, rnd.getrandbits(3)])
                pads[q] = src | (bit << 3) | (rnd.getrandbits(2) << 6)
        host.write(isa.G_PADCFG, [sum(pads[4 * w + i] << (8 * i) for i in range(4))
                                  for w in range(4)])
        host.write(isa.G_EVT, [rnd.getrandbits(8)])
        host.write(isa.G_CTRL, [0x77])
        ui, uio = 0, 0
        for cyc in range(cycles):
            if rnd.random() < 0.05:
                ui ^= 1 << rnd.randint(0, 4)
            if rnd.random() < 0.05:
                uio ^= 1 << rnd.randint(0, 7)
            if cyc % 400 == 200:
                lane = rnd.randint(0, isa.N_LANES - 1)
                host.ui_extra = ui
                host.write(isa.lane_addr(lane, isa.L_TXF), [rnd.getrandbits(32) for _ in range(2)])
                host.read(isa.lane_addr(rnd.randint(0, isa.N_LANES - 1), isa.L_RXF), 1)
                # restart a lane: random programs often end up waiting forever
                host.write(isa.G_CTRL, [0x07 | (0x10 << rnd.randint(0, isa.N_LANES - 1))])
            rec.step(0x40 | ui, uio)
    return sc


N_RANDOM_CHAIN = int(os.environ.get('TLE_RANDOM_CHAIN_SEEDS', '12'))


@pytest.mark.parametrize('seed', range(N_RANDOM_CHAIN))
def test_lockstep_random_chain(rtl_sim, seed):
    rec = Recorder()
    host = SpiHost(rec, half_period=6)
    random_chain_scenario(seed)(rec, host)
    rtl = run_rtl(rtl_sim, f'chain{seed}', rec.ins)
    toggles = sum(1 for a, b in zip(rec.outs, rec.outs[1:]) if a != b)
    assert toggles > 10, 'scenario produced too little activity to be useful'
    for cyc, (m, r) in enumerate(zip(rec.outs, rtl)):
        if m != r:
            pytest.fail(f'chain seed {seed}: first mismatch at cycle {cyc}: model {m} rtl {r}')


@pytest.mark.parametrize('seed', range(N_RANDOM_CHAIN))
@pytest.mark.parametrize('kind', ['neural', 'repair'])
def test_lockstep_random_receiver(rtl_sim, kind, seed):
    rec = Recorder()
    host = SpiHost(rec, half_period=6)
    if kind == 'neural':
        random_chain_scenario(seed, neural=True)(rec, host)
    else:
        repair_fuzz(rec, host, seed)
    rtl = run_rtl(rtl_sim, f'{kind}{seed}', rec.ins)
    for cyc, (m, r) in enumerate(zip(rec.outs, rtl)):
        if m != r:
            pytest.fail(f'{kind} seed {seed}: first mismatch at cycle {cyc}: model {m} rtl {r}')
