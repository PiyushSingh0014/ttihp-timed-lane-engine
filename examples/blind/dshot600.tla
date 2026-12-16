; BLIND PROTOCOL 1: DShot600, the digital throttle protocol for drone motor controllers (ESCs).
; Written only from the public description (betaflight.com/docs/development/Dshot):
;   16-bit frames, MSB first: 11-bit throttle, 1 telemetry-request bit, 4-bit checksum
;   (XOR of the three other nibbles). Bit period 1.67 us; a 0 is 625 ns high, a 1 is
;   1250 ns high; at least 2 us low between frames.
; Each bit is 8 slots of 208 ns (4.8 MHz ticks): a 0 is high for 3 slots (37.5%), a 1 for 6
; slots (75%).
;
; Host TX word: the 16-bit frame in [31:16] (the host library computes the checksum).
.lane 0 dshot600
.tick 4800000
.set_pins 0 1
.out_pins 0 1
.out_shift left 16         ; 16 bits per frame (no autopull: one word per frame)
.pad uo0 0                 ; to the ESC signal input

.wrap_target
    pull block                 ; next frame; the line stays low while waiting
bit:
    out x, 1
    set pins, 1     @b         ; slots 0-2: high
    nop             @b
    nop             @b
    mov pins, x     @b         ; slots 3-5: the bit
    nop             @b
    nop             @b
    set pins, 0     @b         ; slots 6-7: low
    nop             @b
    jmp !osre, bit
    set y, 15                  ; 16 slots (3.3 us) of low between frames
gap:
    jmp y--, gap    @b
.wrap
