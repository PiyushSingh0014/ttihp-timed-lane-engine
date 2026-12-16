; BLIND PROTOCOL 2: SENT (SAE J2716), the automotive sensor-to-ECU protocol.
; Written only from public descriptions (Wikipedia "SENT (protocol)" and Microchip's SENT
; peripheral documentation): every pulse starts with a falling edge and is low for 5 ticks,
; then high; the falling-edge-to-falling-edge period carries the information. A frame is a
; 56-tick sync pulse, a status nibble, 6 data nibbles and a CRC nibble (each nibble = value
; + 12 ticks, 12..27), optionally followed by a pause pulse. CRC: x^4+x^3+x^2+1, seed 0101,
; over the 6 data nibbles, then one extra 0 nibble.
; The lane only knows "pulse of N ticks"; the host library builds the frame. 3 us ticks.
;
; Host TX word: four pulse periods in ticks, one per byte, byte 0 first (12..255).
; Keep the FIFO fed: a pulse ends at the next pulse's falling edge, so a gap in the data
; stretches the last pulse (use a pause pulse at the end of each frame).
.lane 2 sent_tx
.tick 333333.33            ; 3 us tick
.set_pins 0 1
.out_shift right auto 32
.pad uo4 0                 ; to the open-drain SENT line driver

    set pins, 1
.wrap_target
    out x, 8                   ; period in ticks (waits here, line high, if none is queued)
    add x, -7
    set pins, 0     @b         ; tick 0: falling edge
    set y, 4
low:
    jmp y--, low    @b         ; ticks 1-5
    set pins, 1                ; rising edge after 5 ticks low
high:
    jmp x--, high   @b         ; ticks 6 .. N-1; the next falling edge is at tick N
.wrap
