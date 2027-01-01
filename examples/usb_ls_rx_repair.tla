; USB low-speed data packet receiver with a trained decoder and frame repair, for noisy lines.
; It decides each bit from the whole bit instead of one sample, remembers the four least
; certain bits, and if the CRC16 is wrong looks for the few of them that would make it right.
; Runs in lane 0 (the repair unit). End of packet is SE0, looked for in the middle of each bit.
;
; Host RX words for each packet: the decoded bits after SYNC and PID (data and CRC16), 32 per
; word, first bit in bit 0; a word with the rest at the top ([31:32-r]); the repair word; then
; a status word whose [15:0] = 0xFFFF - (number of bits after the PID).
;   repair word: one byte for each of four candidates: 0xFF = nothing to change, otherwise
;   [6:0] = the number of a wrong bit, counted from 0 after the PID, and [7] = the bit after it
;   is wrong too (in NRZI one wrong level spoils two bits). tle.hostlib.repair() applies it.
; The SYNC and PID go to the first word of the packet as 16 bits at the top. Event flag 0 is
; set after the status word. Event flag 1 = CRC error that could not be repaired.
.lane 0 usb_ls_rx_repair
.tick 1500000
.preset 0%                 ; the hard-sync edge is a bit boundary
.sjw 12%
.window 45%
.decoder neural
; python -m tle.train nrzi --rate 1.5e6 --edge 18.75% --neurons 1
; proven for all data: edges within +-18.8% of a bit, and a false pulse of up to 12 clocks (30.0% of a bit)
; at 40 clocks per bit, .sjw up to 0.0%
.neuron 0  0 -2  3  7  7  7  7  7  7  7  7  7  7  7  0 -7
.neuron 1  0  0  0  0  0  0  0  0  0  0  0  0  0  0  0  0
.neuron 2  0  0  0  0  0  0  0  0  0  0  0  0  0  0  0  0
.table 0xaa55aa55aa55aa55
.repair 17 pair
.stuff 6 ones
.crc poly=0x8005 width=16 init=ones residue=0x800D src=rx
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
    set y, 15
pid:
    in dec, 1                  ; SYNC and PID
    jmp y--, pid
    push
    crc init
    mov y, !null               ; bit counter
bit:
    mov x, pins @m             ; middle of the next bit
    jmp !x, eop                ; SE0: end of packet
    in dec, 1
    jmp y--, bit
eop:
    push                       ; the rest of the bits
    crc fix [16]               ; search for a repair: at most 16 clocks
    jmp fixed, good            ; the CRC was right, or a repair was found
    evt set 1
good:
    mov isr, fix
    push
    mov isr, y
    push                       ; status: 0xFFFF - bits
    evt set 0
.wrap
