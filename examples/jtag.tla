; JTAG probe (IEEE 1149.1 controller side): TCK, TMS and TDI out, TDO in.
; One TCK period is two ticks: 2 MHz ticks give TCK = 1 MHz.
; TMS and TDI change on the falling edge of TCK; the target samples them on the rising edge
; and changes TDO on the falling edge, so TDO is sampled just after the rising edge.
;
; Host TX word: 16 TCK cycles, two bits per cycle, cycle 0 in bits [1:0]:
;   bit 2i = TDI, bit 2i+1 = TMS of cycle i.
; Host RX word: the TDO bits of the same 16 cycles in [31:16], cycle 0 in bit 16.
; Sequences are whole words: pad them in a stable state (TMS = 0 in Run-Test/Idle, or
; TMS = 1 in Test-Logic-Reset). The host library builds the words.
.lane 0 jtag
.tick 2000000
.side_set 1                ; TCK = side-set (lane pin 0); 4 delay bits remain
.side_pins 0
.out_pins 1 2              ; lane pin 1 = TDI, lane pin 2 = TMS
.tap 0 ui0                 ; TDO
.out_shift right auto 32
.in_shift right auto 16
.pad uo0 0                 ; TCK
.pad uo1 1                 ; TDI
.pad uo2 2                 ; TMS

.wrap_target
    out pins, 2     side 0 @b   ; TCK falls, TDI and TMS change (waits here, TCK low, when idle)
    nop             side 1 @b   ; TCK rises: the target samples TMS and TDI
    in pins, 1      side 1      ; TDO, set by the target at the last falling edge
.wrap
