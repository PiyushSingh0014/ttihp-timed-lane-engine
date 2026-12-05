; PS/2 device-to-host receiver: the device drives the clock; data is valid on its falling edge.
; Frame: start(0), 8 data bits LSB first, odd parity, stop(1). The whole 11-bit frame is pushed:
; start = bit 21, data = bits [29:22], parity = bit 30, stop = bit 31 of the RX FIFO word.
.lane 3 ps2_rx
.tap 0 uio3                ; DATA
.tap 1 uio2                ; CLK
.in_shift right auto 11
.wrap_target
    wait 0 edge 1              ; falling edge of CLK
    in pins, 1                 ; DATA
.wrap
