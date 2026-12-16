; PS/2 host-to-device transmitter: sends a command byte to a keyboard or mouse (set LEDs,
; reset, sample rate). The device always drives the clock. The host asks to send by holding
; CLK low for at least 100 us, then pulling DATA low (the start bit) and releasing CLK. The
; device then clocks: the host changes DATA after each falling edge and the device reads it
; on the rising edge. After the stop bit the device acknowledges by pulling DATA low during
; the 11th clock. Same pads as ps2_rx.tla, so one lane can listen while another sends.
;
; Host TX word: [7:0] data, [8] odd parity (the host library computes it).
; Host RX word: [31] = 0 if the device acknowledged, 1 if it did not.
.lane 0 ps2_host_tx
.tick 10000                ; 100 us ticks, for the inhibit time
.set_pins 0 2              ; lane pin 0 = DATA, lane pin 1 = CLK
.out_pins 0 1
.tap 0 uio3                ; DATA
.tap 1 uio2                ; CLK
.out_shift right
.in_shift right
.pad uio3 0 od             ; DATA
.pad uio2 1 od             ; CLK

    set pins, 3                ; release both lines before enabling the drivers
    set pindirs, 3
.wrap_target
    pull block
    set pins, 1                ; CLK low (inhibit), DATA released
    nop             @b         ; up to one tick, then
    nop             @b         ; one whole tick: at least 100 us
    set pins, 0                ; DATA low as well: start bit
    set pins, 2                ; release CLK: request to send
    wait 1 pin 1               ; CLK really high again
    set x, 8                   ; 8 data bits and parity
bit:
    wait 0 pin 1               ; device pulls CLK low
    out pins, 1                ; next bit, LSB first
    wait 1 pin 1               ; device reads it on the rising edge
    jmp x--, bit
    wait 0 pin 1               ; 10th clock
    set pins, 3                ; release DATA: stop bit
    wait 1 pin 1
    wait 0 pin 1               ; 11th clock: the device holds DATA low to acknowledge
    in pins, 1
    push
    wait 1 pin 1
    wait 1 pin 0               ; device releases DATA
.wrap
