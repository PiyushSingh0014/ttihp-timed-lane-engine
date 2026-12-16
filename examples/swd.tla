; ARM Serial Wire Debug probe: SWCLK out, SWDIO bidirectional (push-pull with direction).
; One SWCLK period is two ticks: 4 MHz ticks give SWCLK = 2 MHz. SWCLK idles low.
; Written bits change while SWCLK is low and the target samples them on the rising edge.
; The target changes SWDIO after a rising edge, so read bits are sampled as the next rising
; edge starts.
;
; The lane moves raw bit strings; the host library builds SWD transfers from them
; (request, turnaround, ACK, data, parity), and line resets from runs of ones.
; Host TX word: [4:0] = number of bits - 1 (1..32), [5] = 1 to read, 0 to write.
;   A write is followed by one data word, sent LSB first.
; Host RX word, one per read: the bits read, first bit in bit 32-n, last bit in bit 31
;   (shift the word right by 32-n). A read leaves SWDIO released, so the first bit of a
;   read is the turnaround cycle.
.lane 1 swd
.tick 4000000
.side_set 1 opt            ; SWCLK on the optional side-set bit
.side_pins 0               ; lane pin 0 = SWCLK
.out_pins 1 1              ; lane pin 1 = SWDIO
.set_pins 1 1
.tap 0 uio2                ; SWDIO as seen on the pin
.out_shift right
.in_shift right
.pad uo3 0                 ; SWCLK
.pad uio2 1                ; SWDIO

    set pindirs, 1             ; drive SWDIO low (idle)
.wrap_target
cmd:
    pull block
    out x, 5                   ; number of bits - 1
    out y, 1                   ; 1 = read
    jmp !y, write
    set pindirs, 0             ; release SWDIO
rbit:
    in pins, 1      side 1 @b  ; sample, and SWCLK rises
    jmp x--, rbit   side 0 @b  ; SWCLK falls
    push
    jmp cmd
write:
    pull block                 ; the bits to send, LSB first
    set pindirs, 1
wbit:
    out pins, 1     side 0 @b  ; SWCLK low, SWDIO changes
    jmp x--, wbit   side 1 @b  ; SWCLK rises: the target samples
    nop             side 0 @b  ; SWCLK low again
.wrap
