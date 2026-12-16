; NEC infrared remote-control transmitter, driving an IR LED directly with the 38 kHz
; carrier (no external modulator). One tick is half a carrier period (76 kHz). The NEC unit
; of 562.5 us is 21 carrier periods here (552.6 us, -1.8%).
; Frame: 9 ms burst, 4.5 ms space, 32 bits LSB first (address, ~address, command,
; ~command), each a 1-unit burst then a 1-unit space (0) or 3-unit space (1), and a final
; 1-unit burst.
;
; Host TX word: the 32 frame bits, bit 0 first: address | ~address << 8 | command << 16 |
;   ~command << 24 (the host library builds it; extended NEC puts a 16-bit address there).
.lane 2 nec_ir_tx
.tick 76000
.set_pins 0 1
.out_shift right
.pad uo6 0                 ; IR LED (through a transistor)

.wrap_target
    pull block
    set x, 15                  ; leader burst: 16 units
lead:
    set y, 20                  ; 21 carrier periods per unit
lcar:
    set pins, 1        @b
    set pins, 0        @b
    jmp y--, lcar
    jmp x--, lead
    set x, 7                   ; leader space: 8 units
lsp:
    set y, 41                  ; 42 ticks per unit
lspt:
    jmp y--, lspt      @b
    jmp x--, lsp
bits:
    set y, 20                  ; 1-unit burst
bcar:
    set pins, 1        @b
    set pins, 0        @b
    jmp y--, bcar
    out x, 1
    jmp !x, space
    set x, 2                   ; a 1: 3 units of space
space:
    set y, 41
spt:
    jmp y--, spt       @b
    jmp x--, space
    jmp !osre, bits            ; until all 32 bits are out
    set y, 20                  ; final burst
fcar:
    set pins, 1        @b
    set pins, 0        @b
    jmp y--, fcar
.wrap
