; I2C controller (master): open-drain SDA and SCL, ACK/NACK, repeated START, STOP and
; clock stretching. Each bit is four quarter-bit ticks, and the quarter clock restarts from
; the moment SCL is really seen high, so a target that stretches SCL never gets a short
; high phase. 1.5 MHz ticks give SCL of about 360 kHz (fast mode: 2 quarters low = 1.33 us,
; above the 1.3 us minimum). Use 400 kHz ticks for 100 kHz standard mode.
;
; Host TX word, one per byte:
;   [31]    START (or repeated START) before the byte
;   [30]    STOP after the byte
;   [29]    no byte: only the START and/or STOP
;   [28:21] byte to send; 0xFF to read a byte (SDA released)
;   [20]    ACK bit to send: 1 when writing (releases SDA for the target's ACK),
;           0 to ACK a byte being read, 1 to NACK the last byte being read
; Host RX word, one per byte: [8:1] the byte seen on SDA, [0] the ACK bit seen
;   (0 = acknowledged). When writing, [8:1] echoes the byte; a difference means another
;   controller won arbitration.
; Between commands the lane holds SCL low (the bus stays ours) until the next word.
.lane 0 i2c
.tick 1500000              ; quarter-bit ticks
.side_set 1 opt            ; SCL on the optional side-set bit
.side_pins 1               ; lane pin 1 = SCL
.out_pins 0 1              ; lane pin 0 = SDA
.set_pins 0 2              ; both pins, for the first two instructions
.tap 0 uio0                ; SDA as seen on the bus
.tap 1 uio1                ; SCL as seen on the bus (clock stretching)
.out_shift left
.in_shift left auto 9
.pad uio0 0 od             ; SDA
.pad uio1 1 od             ; SCL

    set pins, 3                ; release both lines before enabling the drivers
    set pindirs, 3
.wrap_target
cmd:
    pull block
    out x, 1                   ; [31] START
    jmp !x, data
    mov pins, !null    @b      ; release SDA (SCL is low inside a transfer, high when idle)
    nop        side 1  @b      ; release SCL
    wait 1 pin 1               ; until SCL is really high (a target may hold it low)
    sync hard                  ; restart the quarter-bit clock at the real rising edge
    mov pins, null     @b      ; START: SDA falls while SCL is high
    nop        side 0  @b      ; SCL low
data:
    out y, 1                   ; [30] STOP afterwards
    out x, 1                   ; [29] no byte
    jmp x--, stop
    set x, 8                   ; 8 data bits and the ACK bit
bit:
    out pins, 1        @b      ; SDA changes a quarter bit after SCL fell
    nop        side 1  @b      ; release SCL
    wait 1 pin 1               ; clock stretching
    sync hard
    in pins, 1         @b      ; sample SDA in the middle of the high phase
    jmp x--, bit  side 0 @b    ; SCL low
stop:
    jmp !y, cmd                ; no STOP: keep SCL low until the next command
    mov pins, null     @b      ; SDA low
    nop        side 1  @b      ; release SCL
    wait 1 pin 1
    sync hard
    mov pins, !null    @b      ; STOP: SDA rises while SCL is high
.wrap
