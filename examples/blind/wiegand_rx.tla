; BLIND PROTOCOL 3: Wiegand receiver (access-control card readers).
; Written only from the public description (Wikipedia "Wiegand interface"): two lines, DATA0
; and DATA1, both pulled high when idle. A 0 is a low pulse on DATA0, a 1 a low pulse on
; DATA1; the common 26-bit format is even parity, 8-bit facility code, 16-bit card number,
; odd parity. The lane needs no timing: it reacts to the pulses, so any pulse width and gap
; work.
;
; Host TX word: number of bits in a frame - 1 (25 for the 26-bit format), once per frame.
; Host RX word: the frame bits, first bit in bit N-1, last in bit 0.
.lane 1 wiegand_rx
.tap 0 uio5                ; DATA0
.tap 1 uio6                ; DATA1
.jmp_pin 1                 ; DATA1
.sync_pin 0 fall           ; a falling DATA0 sets the edge flag
.out_shift right
.in_shift left

.wrap_target
    pull block
    out y, 8                   ; bits - 1
    sync clrf
bit:
    jmp !pin, got              ; DATA1 low: a 1
    jmp edge, got              ; DATA0 fell: a 0
    jmp bit
got:
    in pins, 1                 ; DATA0 itself: 0 during a DATA0 pulse, 1 during a DATA1 pulse
    wait 1 pin 0               ; both lines back high
    wait 1 pin 1
    jmp y--, bit
    push
.wrap
