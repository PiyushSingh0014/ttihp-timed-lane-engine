; USB low-speed packet transmitter (1.5 Mbit/s): NRZI, stuff a 0 after six 1s, differential pair,
; SE0 end-of-packet. Low speed idles in J = D- high, D+ low.
; Host FIFO protocol: word 0 bits [15:0] = number of packet bits (SYNC..CRC) - 1, then the packet
; bits LSB-first per byte as on the wire, packed 32 per word starting at bit 0.
.lane 1 usb_ls_tx
.tick 1500000
.encoder nrzi pin 0 diff   ; lane pin 0 = D-, lane pin 1 = D+ (complement)
.stuff 6 ones
.out_shift right auto 32
.set_pins 0 2
.pad uio0 0                ; D-
.pad uio1 1                ; D+

    set sym, 1                 ; J (D- = 1, D+ = 0) before enabling the drivers: no SE0 glitch
    set pindirs, 3
.wrap_target
    out x, 16                  ; bit count - 1 (right shift: low half first)
    out null, 16
    sync chain
bits:
    out enc, 1
    jmp x--, bits
    set sym, 0                 ; SE0 (after any pending stuff bit)
    set sym, 0                 ; two bit times of SE0
    set sym, 1                 ; J, then idle
.wrap
