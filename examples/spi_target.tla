; SPI target (slave), mode 0, MSB first, 8-bit frames. An external controller drives SCK,
; CS_n and MOSI; the lane answers on MISO. The lane takes MOSI as soon as it sees SCK rise
; and puts out the next MISO bit straight after (the controller sampled the previous bit on
; that same edge), so each MISO bit is stable for most of an SCK period before the rising
; edge that samples it. SCK up to about clk/16 (3.75 MHz at 60 MHz); the controller should
; wait one SCK period after pulling CS_n low before the first edge.
;
; Host TX word: the reply byte in [31:24], sent while the next byte comes in. If none is
;   queued the lane sends 0x00. When a byte ends with CS_n still low the lane fetches the
;   next reply at once, so queue the replies of one transaction at a time.
; Host RX word: the received byte in [7:0]. Raising CS_n in the middle of a byte drops it.
.lane 2 spi_target
.tap 0 ui4                 ; MOSI
.tap 1 ui2                 ; SCK
.tap 2 ui3                 ; CS_n
.jmp_pin 2                 ; CS_n
.sync_pin 1 rise           ; SCK rising edges set the edge flag
.out_pins 0 1              ; lane pin 0 = MISO
.out_shift left
.in_shift left auto 8
.pad uo5 0                 ; MISO

.wrap_target
idle:
    mov isr, null              ; drop any partial byte
    wait 0 pin 2               ; selected
    sync clrf                  ; forget SCK edges seen while not selected
byte:
    pull noblock               ; next reply (X = 0 when the host queued none)
    set y, 7
bit:
    out pins, 1                ; MISO
poll:
    jmp pin, idle              ; CS_n high: the transaction is over
    jmp edge, rise             ; SCK rose
    jmp poll
rise:
    in pins, 1                 ; MOSI (autopush every 8 bits)
    jmp y--, bit
    jmp byte
.wrap
