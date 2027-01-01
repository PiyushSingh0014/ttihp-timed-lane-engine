; CAN 2.0A listener with a trained decoder and frame repair, for noisy lines. It decides each
; bit from the whole bit instead of one sample, remembers the four least certain bits, and if
; the CRC is wrong looks for the few of them that would make it right. It never acknowledges a
; frame, so a repaired one is never confirmed to its sender. Runs in lane 0 (the repair unit).
;
; Host RX words for each frame:
;   word 0: [14:0] SOF, ID[10:0], RTR, IDE, r0 (SOF in bit 14)
;   then the DLC (4 bits), the data bytes and the 15 CRC bits as one bit string, MSB first,
;   32 per word; the last of these holds the rest in its low bits
;   last word: the repair. One byte for each of four candidates: 0xFF = nothing to change,
;   otherwise the number of a wrong bit, counted from SOF = 0. tle.hostlib.repair() applies it.
; Event flag 4 = frame received (perhaps repaired). Frames that could not be repaired set no flag.
; Uses 32 of the 32 instruction slots.
.lane 0 can_rx_repair
.tick 1000000              ; 1 Mbit/s
.preset 0%
.sjw 15%
.window 49%
.decoder neural
; python -m tle.train nrz --rate 1e6 --edge 25% --one-edge --neurons 1
; proven for all data: edges within +-25.0% of a bit, and a false pulse of up to 14 clocks (23.3% of a bit)
; at 60 clocks per bit, .sjw up to 0.0%
.neuron 0  0 -4 -2  6  7  7  7  7  7  7  7  7  6  6 -6 -6
.neuron 1  0  0  0  0  0  0  0  0  0  0  0  0  0  0  0  0
.neuron 2  0  0  0  0  0  0  0  0  0  0  0  0  0  0  0  0
.table 0xaaaaaaaaaaaaaaaa
.repair 26
.stuff 5 identical
.crc poly=0x4599 width=15 init=zeros residue=0 src=rx
.tap 0 ui0                 ; CAN RX (from the transceiver)
.sync_pin 0 fall
.in_shift left auto 32

    sync soft
.wrap_target
idle:
    wait 1 pin 0
    sync arm
    wait 0 pin 0               ; start of frame: hard sync
    sync chain
    crc init
    in dec, 1                  ; SOF must be dominant over the whole bit: if it is not, the
    mov x, isr                 ; edge was a false pulse
    jmp x--, drop
    set y, 13
hdr:
    in dec, 1                  ; 11-bit ID, RTR, IDE, r0
    jmp y--, hdr
    push
    set y, 3
dlc:
    in dec, 1
    jmp y--, dlc
    mov x, isr                 ; X = DLC
byte:                          ; DLC + 1 times 8 bits: the data and half of the CRC
    set y, 7
dbit:
    in dec, 1
    jmp y--, dbit
    jmp x--, byte
    set y, 6
cbit:
    in dec, 1                  ; the other 7 bits of the CRC
    jmp y--, cbit
    push
    crc fix [16]               ; search for a repair: at most 16 clocks
    mov isr, fix
    push
    jmp fixed, good            ; the CRC was right, or a repair was found
drop:
    mov isr, null
    jmp idle
good:
    evt set 4
.wrap
