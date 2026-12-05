"""Independent protocol reference code for tests.

Deliberately written without using anything from the TLE model, so that a bug in the
model's coding chain cannot hide by being mirrored here.
"""


def uart_frame(byte):
    return [0] + [(byte >> i) & 1 for i in range(8)] + [1]


def uart_waveform(data, cycles_per_bit, idle=40):
    wave = [1] * idle
    acc = 0.0
    for b in data:
        for bit in uart_frame(b):
            acc += cycles_per_bit
            n = int(round(acc))
            acc -= n
            wave += [bit] * n
        wave += [1] * idle
    return wave


def uart_decode(wave, cycles_per_bit):
    out, i = [], 1
    while i < len(wave):
        if wave[i - 1] == 1 and wave[i] == 0:
            centre = i + cycles_per_bit / 2
            bits = []
            for k in range(10):
                j = int(centre + k * cycles_per_bit)
                if j >= len(wave):
                    return out
                bits.append(wave[j])
            assert bits[0] == 0 and bits[9] == 1, f'bad frame at {i}: {bits}'
            out.append(sum(b << k for k, b in enumerate(bits[1:9])))
            i = int(centre + 9.5 * cycles_per_bit) - 1
        i += 1
    return out


def crc_bits(bits, poly, width, init=0):
    """Bit-serial MSB-first CRC, the textbook way (polynomial division)."""
    reg = init
    top = 1 << (width - 1)
    for b in bits:
        fb = bool(reg & top) ^ b
        reg = (reg << 1) & ((1 << width) - 1)
        if fb:
            reg ^= poly
    return reg


def can_frame_bits(ident, data):
    """Standard data frame bits from SOF to end of data (unstuffed)."""
    bits = [0]                                             # SOF
    bits += [(ident >> (10 - i)) & 1 for i in range(11)]   # ID, MSB first
    bits += [0, 0, 0]                                      # RTR, IDE, r0
    bits += [(len(data) >> (3 - i)) & 1 for i in range(4)]
    for byte in data:
        bits += [(byte >> (7 - i)) & 1 for i in range(8)]
    return bits


def stuff(bits, n, identical):
    out, run, last = [], 0, None
    for b in bits:
        out.append(b)
        if identical:
            run = run + 1 if b == last else 1
        else:
            run = run + 1 if b == 1 else 0
        last = b
        if run == n:
            s = (1 - b) if identical else 0
            out.append(s)
            run, last = (1, s) if identical else (0, s)
    return out


def can_wire_bits(ident, data):
    """Bits on the wire from SOF through CRC (stuffed), as a transmitter sends them."""
    body = can_frame_bits(ident, data)
    crc = crc_bits(body, 0x4599, 15)
    body += [(crc >> (14 - i)) & 1 for i in range(15)]
    return stuff(body, 5, True), crc


def usb_crc16(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def usb_crc5(value, nbits):
    crc = 0x1F
    for i in range(nbits):
        b = (value >> i) & 1
        if (crc & 1) ^ b:
            crc = (crc >> 1) ^ 0x14
        else:
            crc >>= 1
    return crc ^ 0x1F


def lsb_bits(data):
    return [(byte >> i) & 1 for byte in data for i in range(8)]


def nrzi_decode(levels, start_level):
    out, prev = [], start_level
    for lv in levels:
        out.append(1 if lv == prev else 0)
        prev = lv
    return out


def destuff_ones(bits, n):
    out, run, skip = [], 0, False
    for b in bits:
        if skip:
            assert b == 0, 'stuff bit must be 0'
            skip, run = False, 0
            continue
        out.append(b)
        run = run + 1 if b else 0
        if run == n:
            skip = True
    return out
