## ZedBoard pin constraints for tle_zedboard (pins from the Digilent ZedBoard master XDC).
## Banks 13 (Pmods, GCLK) and 33 (LEDs) are fixed at 3.3 V; BTNC is in bank 34 (VADJ, 1.8 V
## by default in the master XDC; an input works at any VADJ jumper setting).

set_property -dict {PACKAGE_PIN Y9  IOSTANDARD LVCMOS33} [get_ports GCLK]
create_clock -name gclk -period 10.000 [get_ports GCLK]

set_property -dict {PACKAGE_PIN P16 IOSTANDARD LVCMOS18} [get_ports BTNC]

# Pmod JA = ui_in (pins 1-4 = bits 0-3, pins 7-10 = bits 4-7)
set_property -dict {PACKAGE_PIN Y11  IOSTANDARD LVCMOS33} [get_ports {JA[0]}]
set_property -dict {PACKAGE_PIN AA11 IOSTANDARD LVCMOS33} [get_ports {JA[1]}]
set_property -dict {PACKAGE_PIN Y10  IOSTANDARD LVCMOS33} [get_ports {JA[2]}]
set_property -dict {PACKAGE_PIN AA9  IOSTANDARD LVCMOS33} [get_ports {JA[3]}]
set_property -dict {PACKAGE_PIN AB11 IOSTANDARD LVCMOS33} [get_ports {JA[4]}]
set_property -dict {PACKAGE_PIN AB10 IOSTANDARD LVCMOS33} [get_ports {JA[5]}]
set_property -dict {PACKAGE_PIN AB9  IOSTANDARD LVCMOS33} [get_ports {JA[6]}]
set_property -dict {PACKAGE_PIN AA8  IOSTANDARD LVCMOS33} [get_ports {JA[7]}]
# unconnected inputs: CS_n (ui_in[6]) idles high so a floating header never starts an SPI access
set_property PULLDOWN true [get_ports {JA[0] JA[1] JA[2] JA[3] JA[4] JA[5] JA[7]}]
set_property PULLUP true [get_ports {JA[6]}]

# Pmod JB = uo_out
set_property -dict {PACKAGE_PIN W12 IOSTANDARD LVCMOS33} [get_ports {JB[0]}]
set_property -dict {PACKAGE_PIN W11 IOSTANDARD LVCMOS33} [get_ports {JB[1]}]
set_property -dict {PACKAGE_PIN V10 IOSTANDARD LVCMOS33} [get_ports {JB[2]}]
set_property -dict {PACKAGE_PIN W8  IOSTANDARD LVCMOS33} [get_ports {JB[3]}]
set_property -dict {PACKAGE_PIN V12 IOSTANDARD LVCMOS33} [get_ports {JB[4]}]
set_property -dict {PACKAGE_PIN W10 IOSTANDARD LVCMOS33} [get_ports {JB[5]}]
set_property -dict {PACKAGE_PIN V9  IOSTANDARD LVCMOS33} [get_ports {JB[6]}]
set_property -dict {PACKAGE_PIN V8  IOSTANDARD LVCMOS33} [get_ports {JB[7]}]

# Pmod JC = uio (weak pull-ups, so open-drain programs work without external resistors)
set_property -dict {PACKAGE_PIN AB7 IOSTANDARD LVCMOS33 PULLUP true} [get_ports {JC[0]}]
set_property -dict {PACKAGE_PIN AB6 IOSTANDARD LVCMOS33 PULLUP true} [get_ports {JC[1]}]
set_property -dict {PACKAGE_PIN Y4  IOSTANDARD LVCMOS33 PULLUP true} [get_ports {JC[2]}]
set_property -dict {PACKAGE_PIN AA4 IOSTANDARD LVCMOS33 PULLUP true} [get_ports {JC[3]}]
set_property -dict {PACKAGE_PIN R6  IOSTANDARD LVCMOS33 PULLUP true} [get_ports {JC[4]}]
set_property -dict {PACKAGE_PIN T6  IOSTANDARD LVCMOS33 PULLUP true} [get_ports {JC[5]}]
set_property -dict {PACKAGE_PIN T4  IOSTANDARD LVCMOS33 PULLUP true} [get_ports {JC[6]}]
set_property -dict {PACKAGE_PIN U4  IOSTANDARD LVCMOS33 PULLUP true} [get_ports {JC[7]}]

# LEDs
set_property -dict {PACKAGE_PIN T22 IOSTANDARD LVCMOS33} [get_ports {LD[0]}]
set_property -dict {PACKAGE_PIN T21 IOSTANDARD LVCMOS33} [get_ports {LD[1]}]
set_property -dict {PACKAGE_PIN U22 IOSTANDARD LVCMOS33} [get_ports {LD[2]}]
set_property -dict {PACKAGE_PIN U21 IOSTANDARD LVCMOS33} [get_ports {LD[3]}]
set_property -dict {PACKAGE_PIN V22 IOSTANDARD LVCMOS33} [get_ports {LD[4]}]
set_property -dict {PACKAGE_PIN W22 IOSTANDARD LVCMOS33} [get_ports {LD[5]}]
set_property -dict {PACKAGE_PIN U19 IOSTANDARD LVCMOS33} [get_ports {LD[6]}]
set_property -dict {PACKAGE_PIN U14 IOSTANDARD LVCMOS33} [get_ports {LD[7]}]

# Pad inputs are asynchronous (the chip synchronises them) and outputs feed slow external
# devices from registers: no I/O timing paths.
set_false_path -from [get_ports {JA[*] JC[*] BTNC}]
set_false_path -to [get_ports {JB[*] JC[*] LD[*]}]
