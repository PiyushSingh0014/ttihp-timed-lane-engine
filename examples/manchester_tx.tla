; Manchester (IEEE 802.3 convention: 0 = high->low, 1 = low->high at mid-bit) at 10 Mbit/s.
; This is the 10BASE-T line code; the rest of Ethernet is a stretch goal.
.lane 2 manchester_tx
.tick 10000000
.encoder manchester pin 0 man_pol
.out_shift right auto 32
.pad uo4 0
.wrap_target
    out enc, 1
.wrap
