# Blind protocol exercise (Phase D5)

The question this answers: can the Timed-Lane Engine speak a protocol that nobody had in mind
when the instruction set was frozen (5 December 2026), using only the public documentation
and no change to the chip? Three protocols from three different fields were picked on
16 December 2026, after ISA v1 and the RTL were frozen and none of them appears in the
approach report or the ISA:

| Protocol | Field | Direction | Program | Instructions | Source used |
|---|---|---|---|---|---|
| DShot600 | drone motor controllers | send | [`examples/blind/dshot600.tla`](../examples/blind/dshot600.tla) | 13 | [Betaflight DShot page](https://betaflight.com/docs/development/Dshot) |
| SENT (SAE J2716) | automotive sensors | send | [`examples/blind/sent_tx.tla`](../examples/blind/sent_tx.tla) | 8 | [Wikipedia: SENT](https://en.wikipedia.org/wiki/SENT_(protocol)), [Microchip SENT peripheral docs](https://onlinedocs.microchip.com/oxy/GUID-D6315DA4-4399-4D39-80F4-F1F66A173640-en-US-4/GUID-79285F85-F266-4CB4-95E2-A8EE7485EACC.html) |
| Wiegand | access-control card readers | receive | [`examples/blind/wiegand_rx.tla`](../examples/blind/wiegand_rx.tla) | 11 | [Wikipedia: Wiegand interface](https://en.wikipedia.org/wiki/Wiegand_interface) |

Rules followed: the program and its reference decoder (in `model/tests/buses.py`) were both
written from the pages above only; the tests (`model/tests/test_blind.py`, and the
`blind_dshot_wiegand` lockstep scenario on the RTL) decide pass or fail. No instruction,
register or RTL line was added for them.

## What each one needed

**DShot600.** Each bit is cut into 8 slots of 208 ns with the NCO (4.8 MHz ticks): high for
3 slots for a 0 (625 ns) and 6 slots for a 1 (1250 ns), period 1.67 us, then 16 slots low
between frames. It is the WS2812 pattern with different slot counts and an explicit frame
gap, written in minutes. The 4-bit checksum (XOR of the nibbles) is computed by the host.

**SENT.** Every pulse is 5 ticks low and the falling-edge-to-falling-edge period carries a
nibble as 12-27 ticks (56 for the sync pulse). The lane is a generic "pulse of N ticks"
engine: it reads N from the FIFO and uses `add x, -7` so one counted loop produces the
remaining high time. The host builds the frame: sync, status, six data nibbles, CRC-4
(x^4+x^3+x^2+1, seed 0101, J2716 2010 method) and a pause pulse.

**Wiegand.** No timing at all: a 0 is a low pulse on DATA0, a 1 a low pulse on DATA1. The
lane uses the jump pin for DATA1 and the sticky edge flag (sync tap on DATA0) for DATA0, so
one polling loop watches both lines, and the bit value is simply DATA0's level during the
pulse. Any pulse width and spacing works.

## What the exercise found (limits of ISA v1)

1. **The CRC unit only sees bits that go through the line coder.** DShot's nibble XOR is a
   CRC with polynomial x^4 + 1 and SENT's checksum is a CRC-4, both of which the CRC block
   can compute, but it is fed only by `out enc` (NRZ/NRZI/Manchester at bit boundaries) or
   the RX decoder, not by bits that a program shapes itself with `set`/`mov`. So these
   checksums are computed by the host. A `crc` feed from `out null` would have covered it.
2. **No timeout.** A Wiegand frame ends with silence, and the lane cannot wait for "an edge
   or N ticks, whichever comes first" without a counted polling loop. The program asks the
   host for the frame length (26 bits) instead. The global-time `WAIT` that was dropped
   from v1 (docs/isa.md section 10) would have solved this.
3. **8-bit pulse lengths.** SENT allows pause pulses up to 768 ticks; one FIFO byte holds
   up to 255. Longer pauses can be sent as a pause of up to 255 ticks plus a host-side
   delay, or by making the tick longer.

None of these stopped the protocol from working; each moved a small job to the host.

## Results

The tests ran in R2 on the person's PC on 2026-12-16 (commit a0210c8):
`model/tests/test_blind.py` on the golden model and the `blind_dshot_wiegand` lockstep
scenario, which checks the RTL against the model on every pad, every clock.

| Protocol | Model test | RTL lockstep | Notes |
|---|---|---|---|
| DShot600 | pass, first run | pass, first run | no change needed after writing from the docs |
| SENT | pass, first run | (model only) | no change needed |
| Wiegand 26 | pass, first run | pass, first run | no change needed |

All three programs worked the first time they ran, with no fixes. The 3 failures in the
same R2 run were in other Phase D tests (an I2C host-driver race, an SPI test set-up and a
CAN test start-up pulse), not in the blind programs.
