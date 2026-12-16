; CAN 2.0A receiver node: classic frames with an 11-bit ID and 0-8 data bytes. Removal of
; stuffed bits and the CRC-15 check are done by the coding chain; the NCO hard-syncs on the
; start-of-frame edge and resynchronises (SJW) on every recessive-to-dominant edge after it.
; When the CRC is right the lane acknowledges the frame by driving the ACK slot dominant.
;
; Host RX words for each frame:
;   word 0: [14:0] SOF, ID[10:0], RTR, IDE, r0 (SOF in bit 14)
;   then the DLC (4 bits), the data bytes and the 15 CRC bits as one bit string, MSB first,
;   32 per word; the last word holds the rest in its low bits (19 + 8*DLC bits in all).
; Event flag 4 = frame received and acknowledged, 5 = CRC error (no ACK).
; Uses 32 of the 32 instruction slots.
.lane 1 can_rx
.tick 1000000              ; 1 Mbit/s
.sample 75%
.preset 0%
.sjw 15%
.window 49%
.encoder nrz pin 0         ; lane pin 0 = CAN TX, used only for the ACK
.decoder nrz
.stuff 5 identical
.crc poly=0x4599 width=15 init=zeros residue=0 src=rx
.tap 0 ui0                 ; CAN RX (from the transceiver)
.sync_pin 0 fall
.set_pins 0 1
.in_shift left auto 32
.pad uo1 0                 ; CAN TX (to the transceiver)

    set pins, 1                ; recessive
    sync soft
.wrap_target
idle:
    wait 1 pin 0
    sync arm
    wait 0 pin 0               ; start of frame: hard sync
    sync chain
    crc init
    set y, 14
hdr:
    in dec, 1                  ; SOF, 11-bit ID, RTR, IDE, r0
    jmp y--, hdr
    push
    set y, 3
dlc:
    in dec, 1
    jmp y--, dlc
    mov x, isr                 ; X = DLC
    jmp !x, crcf
    add x, -1
byte:
    set y, 7
dbit:
    in dec, 1
    jmp y--, dbit
    jmp x--, byte
crcf:
    set y, 14
cbit:
    in dec, 1
    jmp y--, cbit
    push
    jmp crc_ok, ack
    evt set 5                  ; CRC error
    jmp idle
ack:
    set sym, 1                 ; CRC delimiter
    set sym, 0                 ; ACK slot: dominant
    set sym, 1                 ; ACK delimiter
    evt set 4
.wrap
