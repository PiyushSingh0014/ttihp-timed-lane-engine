; USB low-speed packet receiver (1.5 Mbit/s): NRZI decoding and removal of stuffed bits are
; done by the coding chain, and the DPLL tracks the sender's clock (USB allows +/-1.5%).
; The NCO hard-syncs on the first edge of SYNC (J to K); every edge after that nudges it.
; End of packet is SE0 (both lines low), seen through the taps: taps 2-7 read a constant 0,
; so `mov x, pins` is 0 only for SE0. Same pads as usb_ls_tx.tla, so one lane can listen
; while another sends.
;
; Host RX words for each packet: the decoded bits from SYNC to the CRC, 32 per word, first
; bit in bit 0; then a word holding the rest at the top ([31:32-r]); then a status word
; whose [15:0] = 0xFFFF - (number of bits). The last data word also carries one extra bit
; (the SE0 sample), so r = (bits + 1) % 32. Event flag 0 is set after the status word.
.lane 0 usb_ls_rx
.tick 1500000
.sample 50%                ; sample in the middle of each bit
.preset 0%                 ; the hard-sync edge is a bit boundary
.sjw 12%
.window 45%
.decoder nrzi
.stuff 6 ones
.tap 0 uio0                ; D-
.tap 1 uio1                ; D+
.tap 2 22                  ; taps 2-7: a source that always reads 0
.tap 3 22
.tap 4 22
.tap 5 22
.tap 6 22
.tap 7 22
.sync_pin 0 both
.in_shift right auto 32

    sync soft
.wrap_target
idle:
    wait 1 pin 0               ; idle J (D- high)
    sync arm                   ; hard sync on the next edge
    wait 0 pin 0               ; first K of SYNC
    sync chain                 ; forget the bits decoded while idle
    mov y, !null               ; bit counter
bit:
    in dec, 1
    mov x, pins
    jmp !x, eop                ; SE0: end of packet
    jmp y--, bit
eop:
    push                       ; the rest of the bits
    mov isr, y
    push                       ; status: 0xFFFF - bits
    evt set 0
.wrap
