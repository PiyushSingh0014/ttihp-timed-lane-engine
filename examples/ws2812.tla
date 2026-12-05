; WS2812 / NeoPixel driver: 800 kbit/s, each bit is three 417 ns slots: high, data, low.
; Host: write 24-bit GRB colours in bits [31:8] of each TX FIFO word.
.lane 3 ws2812
.tick 2400000              ; one slot per tick
.set_pins 0 1
.out_pins 0 1
.out_shift left auto 24
.pad uo3 0

.wrap_target
    out x, 1                   ; next bit; stalls with the line low when the FIFO is empty
    set pins, 1     @b         ; slot 1: always high
    mov pins, x     @b         ; slot 2: the data bit
    set pins, 0     @b         ; slot 3: always low
.wrap
