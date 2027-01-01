"""Single source of truth for the TLE v1 instruction set and register map.

Everything that the RTL, the golden model, the assembler and the docs must agree on
lives here. `scripts/gen_vh.py` turns it into src/tle_isa.vh for the RTL.
"""

ISA_VERSION = 1
ID_VALUE = 0x544C4531  # "TLE1"

N_LANES = 3      # lanes built (the register map and encodings keep LANE_SLOTS)
LANE_SLOTS = 4
IMEM_DEPTH = 32
INSTR_BITS = 24
FIFO_DEPTH = 4
N_TAPS = 8          # lane-local input taps
N_LPINS = 8         # lane-local output pins
N_EVT = 8           # shared event flags

# --------------------------------------------------------------------------- word
# [23:20] opcode | [19:18] tick | [17:13] side-set/delay | [12:0] operands
OP_SHIFT, TICK_SHIFT, SD_SHIFT = 20, 18, 13

OP = dict(JMP=0, WAIT=1, IN=2, OUT=3, PUSHPULL=4, MOV=5, SET=6, EVT=7,
          SYNC=8, CRC=9, CMP=10, ADD=11, CFG=12)
OP_NAMES = {v: k for k, v in OP.items()}

TICK = {'': 0, 'b': 1, 's': 2, 'm': 3}          # none, @b boundary, @s sample, @m mid-bit

JMP_COND = {'': 0, '!x': 1, 'x--': 2, '!y': 3, 'y--': 4, 'x!=y': 5, 'pin': 6,
            '!osre': 7, 'match': 8, 'mismatch': 9, 'crc_ok': 10, 'stuff_err': 11,
            'edge': 12, '!txe': 13, '!pin': 14, 'fixed': 15}
# Sticky flags that a JMP test clears whenever the JMP executes:
STICKY_CONDS = ('mismatch', 'stuff_err', 'edge')

WAIT_SRC = {'pin': 0, 'gpio': 1, 'evt': 2, 'edge': 3}
IN_SRC = {'pins': 0, 'x': 1, 'y': 2, 'null': 3, 'dec': 4, 'time': 5, 'isr': 6, 'osr': 7}
OUT_DST = {'pins': 0, 'pindirs': 1, 'x': 2, 'y': 3, 'null': 4, 'enc': 5, 'pc': 6, 'isr': 7}
MOV_DST = {'pins': 0, 'pindirs': 1, 'x': 2, 'y': 3, 'osr': 4, 'isr': 5, 'pc': 6, 'crc': 7}
MOV_OP = {'': 0, '!': 1, '::': 2}
MOV_SRC = {'pins': 0, 'x': 1, 'y': 2, 'null': 3, 'time': 4, 'crc': 5, 'isr': 6, 'osr': 7}
MOV_OP_FIX = 3        # `mov dst, fix`: the repair word (the source field is ignored)
SET_DST = {'pins': 0, 'pindirs': 1, 'x': 2, 'y': 3, 'sym': 4}
EVT_OP = {'set': 0, 'clr': 1, 'wait1': 2, 'wait0': 3}
SYNC_MODE = {'hard': 0, 'arm': 1, 'soft': 2, 'off': 3, 'clrf': 4, 'chain': 5,
             'nostuff': 6, 'stuff': 7}
CRC_OP = {'init': 0, 'hold': 1, 'run': 2, 'fix': 3}

# Source vector seen by taps and `wait gpio`: 32 entries
#  0-7  ui_in[0..7] (synchronised, optionally filtered)
#  8-15 uio_in[0..7]
# 16-23 lane k output pin j (k=0..3, j=0..1) -> 16 + 2k + j
# 24-31 event flags 0..7
SRC_UI, SRC_UIO, SRC_LANE, SRC_EVT = 0, 8, 16, 24

# Fabric pads: 0-7 = uo_out[0..7] (pad 7 is reserved for the host MISO), 8-15 = uio[0..7]
PAD_SRC = {'off': 0, 'lane0': 1, 'lane1': 2, 'lane2': 3, 'lane3': 4, 'hgpio': 5, 'irq': 6}
PAD_MODE = {'pp': 0, 'od': 1, 'os': 2, 'inv': 3}

# --------------------------------------------------------------------------- registers
# Word addresses on the host bus (32-bit data).
G_ID, G_CTRL, G_EVT, G_FILT, G_TIME, G_STEP, G_HGPIO = 0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06
G_PADCFG = 0x08            # 0x08..0x0B, four pads per word
LANE_BASE, LANE_STRIDE = 0x40, 0x20
IMEM_BASE, IMEM_STRIDE = 0x100, 0x20
WMEM_BASE, WMEM_STRIDE = 0x180, 0x20      # trained decoder weights, 8 words per lane (write-only)

# Trained decoder: N_NEURONS neurons with one signed 4-bit weight for each 1/16 of a bit, then a
# table of 64 bits addressed by {signs of the previous bit, signs of this bit}.
#   words 0-5: neuron n, slots 8h..8h+7 in word 2n+h, slot 8h+i in bits [4i+3:4i]
#   words 6-7: the table, entry 0 in bit 0 of word 6
N_NEURONS = 3
WMEM_WORDS = 8
ACC_MAX = 511         # the sums saturate at +-511 (10-bit signed)

# Frame repair: the FIX_K least certain bits under the CRC are remembered with their syndromes.
# Built in lane FIX_LANE only. In other lanes `crc fix` never finds a repair.
FIX_LANE = 0
FIX_K = 4
FIX_MAX_POS = 126     # bits after this position are never repaired
FIX_CYCLES = 16       # clocks from `crc fix` until `jmp fixed` and `mov dst, fix` are valid

L_SHIFTCTL, L_PINCTL, L_TAPS0, L_TAPS1 = 0x00, 0x01, 0x02, 0x03
L_NCO0, L_NCO1, L_NCOSP, L_DPLL = 0x04, 0x05, 0x06, 0x07
L_CHAIN, L_CRCPOLY, L_CRCRES, L_MATCH0, L_MATCH1 = 0x08, 0x09, 0x0A, 0x0B, 0x0C
L_TXF, L_RXF, L_FSTAT, L_PCFLAGS, L_XY = 0x10, 0x11, 0x12, 0x13, 0x14
L_ISR, L_OSR, L_CRC, L_TSTAMP = 0x15, 0x16, 0x17, 0x18

# Bit fields of the lane configuration registers: name -> (reg, lsb, width)
FIELDS = {
    # SHIFTCTL
    'pull_thresh': (L_SHIFTCTL, 0, 5), 'push_thresh': (L_SHIFTCTL, 5, 5),
    'out_right': (L_SHIFTCTL, 10, 1), 'in_right': (L_SHIFTCTL, 11, 1),
    'autopull': (L_SHIFTCTL, 12, 1), 'autopush': (L_SHIFTCTL, 13, 1),
    'side_count': (L_SHIFTCTL, 14, 3), 'side_opt': (L_SHIFTCTL, 17, 1),
    'wrap_top': (L_SHIFTCTL, 18, 5), 'wrap_bottom': (L_SHIFTCTL, 23, 5),
    # PINCTL
    'out_base': (L_PINCTL, 0, 3), 'out_count': (L_PINCTL, 3, 4),
    'set_base': (L_PINCTL, 7, 3), 'set_count': (L_PINCTL, 10, 4),
    'side_base': (L_PINCTL, 14, 3), 'jmp_tap': (L_PINCTL, 17, 3),
    'sync_tap': (L_PINCTL, 20, 3), 'sync_edge': (L_PINCTL, 23, 2),
    # TAPS
    **{f'tap{i}': (L_TAPS0 + i // 4, 8 * (i % 4), 5) for i in range(N_TAPS)},
    # NCO
    'inc0': (L_NCO0, 0, 24), 'inc1': (L_NCO1, 0, 24),
    'sp0': (L_NCOSP, 0, 8), 'sp1': (L_NCOSP, 8, 8), 'hs_preset': (L_NCOSP, 16, 8),
    'sjw': (L_DPLL, 0, 8), 'window': (L_DPLL, 8, 8),
    'fix_thr': (L_DPLL, 16, 6), 'fix_pair': (L_DPLL, 22, 1),
    # CHAIN
    'nn_en': (L_CHAIN, 0, 1),
    'rx_en': (L_CHAIN, 1, 1), 'tx_code': (L_CHAIN, 2, 2),
    'rx_nrzi': (L_CHAIN, 4, 1), 'invert': (L_CHAIN, 5, 1), 'nrzi_one_toggles': (L_CHAIN, 6, 1),
    'diff': (L_CHAIN, 7, 1), 'enc_pin': (L_CHAIN, 8, 3), 'stuff_n': (L_CHAIN, 11, 3),
    'stuff_identical': (L_CHAIN, 14, 1), 'rbk_en': (L_CHAIN, 15, 1),
    'crc_src_rx': (L_CHAIN, 16, 1), 'man_pol': (L_CHAIN, 17, 1),
    'crc_init_ones': (L_CHAIN, 18, 1), 'crc_xor_ones': (L_CHAIN, 19, 1),
    'crc_width': (L_CHAIN, 20, 5),
    'crc_poly': (L_CRCPOLY, 0, 32), 'crc_res': (L_CRCRES, 0, 32),
    'match0': (L_MATCH0, 0, 16), 'mask0': (L_MATCH0, 16, 16),
    'match1': (L_MATCH1, 0, 16), 'mask1': (L_MATCH1, 16, 16),
}
CONFIG_REGS = sorted({r for (r, _, _) in FIELDS.values()})

TX_CODE = {'nrz': 0, 'nrzi': 1, 'manchester': 2}
SYNC_EDGE = {'none': 0, 'rise': 1, 'fall': 2, 'both': 3}


def lane_addr(lane, off):
    return LANE_BASE + LANE_STRIDE * lane + off


def imem_addr(lane, i):
    return IMEM_BASE + IMEM_STRIDE * lane + i


def wmem_addr(lane, i):
    return WMEM_BASE + WMEM_STRIDE * lane + i


def pack_weights(weights, table):
    """3 x 16 weights (-7..7) and a 64-entry table -> the 8 words of a lane's weight memory."""
    if len(weights) != N_NEURONS or any(len(w) != 16 for w in weights) or len(table) != 64:
        raise ValueError('a decoder is 3 x 16 weights and a table of 64 bits')
    words = []
    for w in weights:
        if any(not -7 <= v <= 7 for v in w):
            raise ValueError('weights are -7..7')
        for h in (0, 8):
            words.append(sum((w[h + i] & 0xF) << (4 * i) for i in range(8)))
    bits = sum((int(b) & 1) << i for i, b in enumerate(table))
    return words + [bits & 0xFFFFFFFF, bits >> 32]


def pack_fields(values):
    """dict field->value  ->  dict reg_offset->word (only registers touched)."""
    regs = {}
    for name, val in values.items():
        reg, lsb, w = FIELDS[name]
        if val < 0 or val >= (1 << w):
            raise ValueError(f'{name}={val} does not fit in {w} bits')
        regs[reg] = (regs.get(reg, 0) & ~(((1 << w) - 1) << lsb)) | (val << lsb)
    return regs


def get_field(regs, name):
    reg, lsb, w = FIELDS[name]
    return (regs.get(reg, 0) >> lsb) & ((1 << w) - 1)


def pad_index(name):
    """'uo3' -> 3, 'uio5' -> 13."""
    if name.startswith('uio'):
        return 8 + int(name[3:])
    if name.startswith('uo'):
        return int(name[2:])
    raise ValueError(name)


def src_index(name):
    """Source-vector index for a tap or `wait gpio`: ui3, uio5, lane2.1, evt4, or a number."""
    if name.startswith('uio'):
        return SRC_UIO + int(name[3:])
    if name.startswith('ui'):
        return SRC_UI + int(name[2:])
    if name.startswith('lane'):
        k, j = name[4:].split('.')
        return SRC_LANE + 2 * int(k) + int(j)
    if name.startswith('evt'):
        return SRC_EVT + int(name[3:])
    return int(name, 0)


def encode(op, tick=0, sd=0, args=0):
    assert 0 <= op < 16 and 0 <= tick < 4 and 0 <= sd < 32 and 0 <= args < (1 << 13)
    return (op << OP_SHIFT) | (tick << TICK_SHIFT) | (sd << SD_SHIFT) | args


def fields(word):
    return ((word >> OP_SHIFT) & 0xF, (word >> TICK_SHIFT) & 3,
            (word >> SD_SHIFT) & 0x1F, word & 0x1FFF)
