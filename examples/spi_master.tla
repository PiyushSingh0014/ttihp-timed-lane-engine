; SPI master, mode 0, MSB first, 8-bit frames, SCK = clk/8 (7.5 MHz at 60 MHz).
; Host: write bytes to the TX FIFO in bits [31:24]; received bytes come back in bits [7:0].
; MISO is sampled at the end of the SCK-high phase: the pad round trip plus the 2-flop
; input synchroniser make an input 3-4 cycles old by the time a lane sees it.
.lane 2 spi_master
.side_set 1                ; SCK on side-set (no delay bits lost: 1 side + 4 delay)
.side_pins 0               ; lane pin 0 = SCK
.out_pins 1 1              ; lane pin 1 = MOSI
.tap 0 ui1                 ; MISO
.out_shift left auto 8
.in_shift left auto 8
.pad uo1 0                 ; SCK
.pad uo2 1                 ; MOSI

.wrap_target
    out pins, 1     side 0 [3]  ; SCK low for 4 cycles, MOSI changes (stalls here when idle)
    nop             side 1 [2]  ; SCK high
    in pins, 1      side 1      ; sample MISO as late as possible in the high phase
.wrap
