; UART transmitter, 8N1, LSB first.
; Host: write each byte (in bits [7:0]) to the lane's TX FIFO.
.lane 0 uart_tx
.tick 3000000              ; baud rate (3 Mbaud keeps simulations short; 115200 works the same)
.side_set 1 opt            ; one optional side-set bit drives TX
.side_pins 0
.out_pins 0 1
.out_shift right
.pad uo0 0                 ; lane pin 0 -> uo_out[0]

    set pindirs, 1  side 1
.wrap_target
    pull block      side 1      ; line idles high while waiting for a byte
    set x, 7        side 0 @b   ; start bit, aligned to a bit boundary
bit:
    out pins, 1            @b   ; eight data bits, one per boundary tick
    jmp x--, bit
    nop             side 1 @b   ; stop bit
.wrap
