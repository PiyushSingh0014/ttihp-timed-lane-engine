; 1-Wire bus master, standard speed (Maxim AN126 timings), one open-drain pin with a pull-up.
; Two NCO banks: 3 us ticks for the bit slots, 8 us ticks for reset and presence.
; Write-1 and read slots are the same: pull low 6 us, release, sample at 15 us. A write-0
; slot holds the line low for 60 us. Every slot lasts 66 us, so a byte write and a byte
; read are the same operation: send 0xFF to read a byte.
;
; Host TX word: [0] = 1: reset pulse (480 us) and presence detect, nothing else.
;               [0] = 0: one byte in [8:1], sent LSB first.
; Host RX word: after a reset, [31] = 0 if a device answered with a presence pulse.
;               after a byte, the 8 bits seen on the line in [31:24] (the byte read).
.lane 1 onewire
.tick 333333.33            ; bank 0: 3 us
.tick 125000 bank 1        ; bank 1: 8 us
.set_pins 0 1
.out_pins 0 1
.tap 0 uio4
.out_shift right
.in_shift right
.pad uio4 0 od

    set pins, 1                ; release the line before enabling the driver
    set pindirs, 1
.wrap_target
cmd:
    pull block
    out x, 1                   ; [0] reset
    jmp !x, byte
    cfg 1                      ; 8 us ticks
    set pins, 0        @b
    set y, 59
r1: jmp y--, r1        @b      ; 60 ticks = 480 us low
    set pins, 1                ; release
    set y, 8
r2: jmp y--, r2        @b      ; 72 us
    in pins, 1                 ; presence: 0 = a device is there
    push
    set y, 50
r3: jmp y--, r3        @b      ; the rest of the 480 us recovery
    cfg 0
    jmp cmd
byte:
    set x, 7
bit:
    set pins, 0        @b      ; t = 0: start the slot
    nop                @b      ; t = 3 us
    out pins, 1        @b      ; t = 6 us: release for a 1 (or a read), stay low for a 0
    set y, 2
s1: jmp y--, s1        @b      ; t = 15 us
    in pins, 1                 ; sample
    set y, 14
s2: jmp y--, s2        @b      ; t = 60 us
    set pins, 1                ; release
    jmp x--, bit       @b      ; recovery; the next slot starts 6 us after the release
    push
.wrap
