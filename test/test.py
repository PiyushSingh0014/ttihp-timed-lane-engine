# SPDX-FileCopyrightText: © 2026 PiyushSingh0014
# SPDX-License-Identifier: Apache-2.0
"""Tiny Tapeout smoke tests for the Timed-Lane Engine.

These drive the chip only through its pins, the way the demo board will: the 4-pin SPI host
port (ui_in[5] SCK, ui_in[6] CS_n, ui_in[7] MOSI, uo_out[7] MISO) loads programs assembled
from ../examples, and the protocol pins are checked. The exhaustive cycle-by-cycle comparison
against the Python golden model lives in ../model/tests (pytest).
"""

import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'model'))

from tle import isa                       # noqa: E402
from tle.asm import assemble_file         # noqa: E402

EXAMPLES = os.path.join(HERE, '..', 'examples')
CLK_NS = 16                            # ~60 MHz (the examples assume 60 MHz; only cycles matter here)
HALF = 8                                  # SPI half period in clocks (SCK = clk/16)


class Pins:
    """Drives ui_in/uio_in; bits [4:0] of ui_in are free for the test, [7:5] belong to SPI."""

    def __init__(self, dut):
        self.dut = dut
        self.extra = 0
        self.sck, self.csn, self.mosi = 0, 1, 0

    def apply(self):
        self.dut.ui_in.value = ((self.extra & 0x1F) | (self.sck << 5) | (self.csn << 6)
                                | (self.mosi << 7))


async def spi_transaction(dut, pins, cmd, addr, words=(), nread=0):
    bits = [(cmd >> (7 - i)) & 1 for i in range(8)]
    bits += [(addr >> (15 - i)) & 1 for i in range(16)]
    for w in words:
        bits += [(w >> (31 - i)) & 1 for i in range(32)]
    if nread:
        bits += [0] * (8 + 32 * nread)
    pins.csn = 0
    pins.apply()
    await ClockCycles(dut.clk, 4)
    sampled = []
    for b in bits:
        pins.sck, pins.mosi = 0, b
        pins.apply()
        await ClockCycles(dut.clk, HALF)
        sampled.append((int(dut.uo_out.value) >> 7) & 1)   # just before the rising edge
        pins.sck = 1
        pins.apply()
        await ClockCycles(dut.clk, HALF)
    pins.sck, pins.csn, pins.mosi = 0, 1, 0
    pins.apply()
    await ClockCycles(dut.clk, 4)
    rb = sampled[32:]
    return [int(''.join(map(str, rb[32 * k:32 * (k + 1)])), 2) for k in range(nread)]


async def spi_write(dut, pins, addr, *words):
    await spi_transaction(dut, pins, 0x02, addr, words)


async def spi_read(dut, pins, addr, n=1):
    return await spi_transaction(dut, pins, 0x03, addr, (), n)


async def load(dut, pins, *names):
    """Assemble and load example programs, merging their pad routes, then start the lanes."""
    for lane in range(isa.N_LANES):           # latches: unknown in simulation until written
        await spi_write(dut, pins, isa.wmem_addr(lane, 0), *[0] * isa.WMEM_WORDS)
    pad = {}
    mask = 0
    for nm in names:
        img = assemble_file(os.path.join(EXAMPLES, nm))
        for addr, data in img['writes']:
            if addr == isa.G_CTRL:
                continue
            if isa.G_PADCFG <= addr < isa.G_PADCFG + 4:
                pad[addr] = pad.get(addr, 0) | data
                data = pad[addr]
            await spi_write(dut, pins, addr, data)
        mask |= img['start_mask']
    await spi_write(dut, pins, isa.G_CTRL, mask | (mask << 4))


async def reset(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit='ns').start())
    pins = Pins(dut)
    dut.ena.value = 1
    pins.apply()
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    return pins


def uart_decode(wave, cpb):
    """Decode 8N1 bytes from a per-cycle sample list (idle high)."""
    out, i = [], 0
    while i < len(wave):
        if wave[i] == 0:
            centre = i + cpb // 2
            if centre + 9 * cpb >= len(wave):
                break
            byte = sum(wave[centre + (k + 1) * cpb] << k for k in range(8))
            assert wave[centre + 9 * cpb] == 1, 'framing error'
            out.append(byte)
            i = centre + 9 * cpb
        else:
            i += 1
    return out


@cocotb.test()
async def test_id_register(dut):
    pins = await reset(dut)
    assert dut.uio_oe.value == 0, 'all uio pads must be inputs after reset'
    got = await spi_read(dut, pins, isa.G_ID)
    assert got == [isa.ID_VALUE], f'ID read {got[0]:#010x}'


@cocotb.test()
async def test_uart_tx(dut):
    """Lane 0 runs examples/uart_tx.tla (3 Mbaud = 20 clocks per bit) on uo_out[0]."""
    pins = await reset(dut)
    await load(dut, pins, 'uart_tx.tla')
    data = [0x55, 0xA3, 0x00, 0xFF]
    wave = []

    async def capture():
        while True:
            await RisingEdge(dut.clk)
            wave.append(int(dut.uo_out.value) & 1)

    cocotb.start_soon(capture())
    # Each word starts transmitting as soon as it lands in the FIFO (TXF does not increment).
    await spi_write(dut, pins, isa.lane_addr(0, isa.L_TXF), *data)
    await ClockCycles(dut.clk, 400)
    assert uart_decode(wave, 20) == data


@cocotb.test()
async def test_uart_loopback(dut):
    """uart_tx on uo_out[0] wired back to ui_in[0], received by uart_rx on lane 1 and read
    back through the host port."""
    pins = await reset(dut)

    async def wire():
        while True:
            await FallingEdge(dut.clk)
            pins.extra = int(dut.uo_out.value) & 1
            pins.apply()

    cocotb.start_soon(wire())
    await load(dut, pins, 'uart_tx.tla', 'uart_rx.tla')
    data = [0x00, 0xFF, 0x5A, 0x81]
    await spi_write(dut, pins, isa.lane_addr(0, isa.L_TXF), *data)
    await ClockCycles(dut.clk, 900)
    fstat = (await spi_read(dut, pins, isa.lane_addr(1, isa.L_FSTAT)))[0]
    assert (fstat >> 4) & 7 == len(data), f'RX FIFO level {fstat:#x}'
    got = []
    for _ in data:
        got.append((await spi_read(dut, pins, isa.lane_addr(1, isa.L_RXF)))[0] >> 24)
    assert got == data


@cocotb.test()
async def test_can_frame_repair(dut):
    """A CAN frame with two damaged bits: the trained decoder in lane 0 reads both wrong, and
    frame repair finds them from the CRC (examples/can_rx_repair.tla, 60 clocks per bit)."""
    frame = '000010100101000000110000100100011111011100'        # SOF to the end of the CRC
    line = '00001010010100000101100001001000111110011100'       # the same with stuff bits
    damaged = {40: 38, 41: 39}                                  # position in line: in frame
    pins = await reset(dut)
    pins.extra = 1
    pins.apply()
    await load(dut, pins, 'can_rx_repair.tla')
    await ClockCycles(dut.clk, 200)
    for i, bit in enumerate(line):
        for length, flip in ((25, 0), (27, i in damaged), (8, 0)):
            pins.extra = int(bit) ^ flip
            pins.apply()
            await ClockCycles(dut.clk, length)
    pins.extra = 1
    pins.apply()
    await ClockCycles(dut.clk, 100)
    evt = (await spi_read(dut, pins, isa.G_EVT))[0]
    assert evt & 0x10, f'no frame received, EVT = {evt:#x}'
    head, rest, fix = [(await spi_read(dut, pins, isa.lane_addr(0, isa.L_RXF)))[0] for _ in range(3)]
    got = f'{head:015b}{rest:027b}'
    wrong = [i for i in range(len(frame)) if got[i] != frame[i]]
    assert wrong == sorted(damaged.values()), f'decoder errors at {wrong}'
    fixed = sorted(b for b in fix.to_bytes(4, 'little') if b != 0xFF)
    assert fixed == wrong, f'repair word {fix:#010x}'
