; CAN 2.0 transmitter: bit stuffing, CRC-15 and arbitration readback are done by the coding chain.
; Host FIFO protocol: word 0 bits [31:16] = (number of frame bits from SOF to end of data) - 1,
; then the frame bits MSB first, packed 32 per word. The lane appends CRC, delimiters, ACK slot
; and EOF. Event flags: 1 = arbitration lost, 2 = frame sent, 3 = no ACK.
; After a lost arbitration the lane parks; restarting it flushes the FIFO for a retry.
.lane 0 can_tx
.tick 1000000              ; 1 Mbit/s
.sample 75%                ; sample point
.encoder nrz pin 0         ; CAN TX = lane pin 0
.decoder nrz               ; readback comes through the sync tap
.readback
.stuff 5 identical
.crc poly=0x4599 width=15 init=zeros src=tx
.tap 0 ui0                 ; CAN RX (from the transceiver)
.sync_pin 0 fall
.out_shift left auto 32
.set_pins 0 1
.pad uo0 0

    set pins, 1                ; recessive
    set pindirs, 1
.wrap_target
start:
    out x, 16                  ; frame bit count - 1
    out null, 16
    sync chain                 ; reset stuffing state
    sync clrf
    crc init
bits:
    out enc, 1                 ; SOF, arbitration, control, data (stuff bits added by hardware)
    jmp mismatch, lost         ; readback differs: arbitration lost (or a bit error)
    jmp x--, bits
    crc hold
    mov osr, crc               ; CRC-15 in bits [14:0]
    out null, 17
    set x, 14
crcbits:
    out enc, 1
    jmp x--, crcbits
    set sym, 1                 ; CRC delimiter (a pending stuff bit goes out first)
    sync nostuff
    sync clrf
    set sym, 1                 ; ACK slot: we send recessive, a receiver answers dominant
    set sym, 1                 ; ACK delimiter; the ACK slot was read back at its sample point
    jmp mismatch, acked
    evt set 3                  ; nobody acknowledged
acked:
    set x, 6
eof:
    set sym, 1                 ; 7 recessive end-of-frame bits
    jmp x--, eof
    evt set 2
.wrap
lost:
    evt set 1
    set sym, 1                 ; stop driving dominant
hang:
    jmp hang                   ; the host restarts the lane (which flushes the FIFO) to retry
