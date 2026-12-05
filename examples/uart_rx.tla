; UART receiver, 8N1, with hardware re-synchronisation on every start bit.
; Received bytes appear in bits [31:24] of each RX FIFO word. Event flag 0 = framing error.
.lane 1 uart_rx
.tick 3000000
.sample 50%                ; sample tick in the middle of each bit
.preset 0%                 ; hard sync puts the bit boundary exactly on the start edge
.tap 0 ui0                 ; RX input
.sync_pin 0 fall
.jmp_pin 0
.in_shift right auto 8

.wrap_target
start:
    wait 1 pin 0               ; line must be idle (high)
    sync arm                   ; hard-sync the NCO on the next falling edge
    wait 0 pin 0               ; start bit
    jmp pin, start         @s  ; high again at mid start bit: a glitch, start over
    set x, 7
bit:
    in pins, 1             @s  ; sample each data bit at its centre (autopush after 8)
    jmp x--, bit
    jmp pin, start         @s  ; stop bit is high: frame OK
    evt set 0                  ; framing error
.wrap
