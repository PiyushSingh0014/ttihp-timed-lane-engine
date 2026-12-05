; N64 / GameCube Joybus transmitter (a protocol the design did not target).
; 4 us per bit on an open-drain line: '0' = 3 us low + 1 us high, '1' = 1 us low + 3 us high.
.lane 0 joybus_tx
.tick 1000000              ; 1 us slots
.set_pins 0 1
.out_pins 0 1
.out_shift left auto 8
.pad uio0 0 od             ; open drain: pin 1 releases the line, pin 0 pulls it low

    set pins, 1                ; release first, then enable the driver (no glitch)
    set pindirs, 1
.wrap_target
    out x, 1                   ; next bit (line released while waiting)
    set pins, 0     @b         ; 1 us low
    mov pins, x     @b         ; 2 us of data
    nop             @b
    set pins, 1     @b         ; 1 us released
.wrap
