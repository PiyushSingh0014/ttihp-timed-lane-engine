; FPGA self-test: a light running back and forth over uo_out[6:0] (the ZedBoard LEDs LD0-LD6),
; about 7 steps per second. The FPGA loads this program into the chip through the chip's own
; SPI host port right after reset (fpga/gen_selftest.py turns it into fpga/selftest_rom.mem),
; so a moving light proves the host port, the register map, IMEM, the NCO and the pad fabric.
.lane 0 selftest
.tick 8                    ; 8 Hz tick (the NCO's slowest rates are coarse: ~7 Hz at 60 MHz)
.set_pins 0 7
.pad uo0 0
.pad uo1 1
.pad uo2 2
.pad uo3 3
.pad uo4 4
.pad uo5 5
.pad uo6 6

.wrap_target
    set pins, 0x01  @b
    set pins, 0x02  @b
    set pins, 0x04  @b
    set pins, 0x08  @b
    set pins, 0x10  @b
    set pins, 0x20  @b
    set pins, 0x40  @b
    set pins, 0x20  @b
    set pins, 0x10  @b
    set pins, 0x08  @b
    set pins, 0x04  @b
    set pins, 0x02  @b
.wrap
