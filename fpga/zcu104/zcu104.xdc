## ZCU104 pin constraints for tle_zcu104 (pins from the Xilinx ZCU104 Rev 1.0 board XDC).
## Pmods (bank 87), LEDs (bank 88) and CPU_RESET are 3.3 V; CLK_125 is LVDS in bank 28.

set_property -dict {PACKAGE_PIN F23 IOSTANDARD LVDS} [get_ports CLK_125_P]
set_property -dict {PACKAGE_PIN E23 IOSTANDARD LVDS} [get_ports CLK_125_N]
create_clock -name clk125 -period 8.000 [get_ports CLK_125_P]

set_property -dict {PACKAGE_PIN M11 IOSTANDARD LVCMOS33} [get_ports CPU_RESET]

# PMOD0 (J55) = ui_in
set_property -dict {PACKAGE_PIN G8 IOSTANDARD LVCMOS33} [get_ports {PMOD0[0]}]
set_property -dict {PACKAGE_PIN H8 IOSTANDARD LVCMOS33} [get_ports {PMOD0[1]}]
set_property -dict {PACKAGE_PIN G7 IOSTANDARD LVCMOS33} [get_ports {PMOD0[2]}]
set_property -dict {PACKAGE_PIN H7 IOSTANDARD LVCMOS33} [get_ports {PMOD0[3]}]
set_property -dict {PACKAGE_PIN G6 IOSTANDARD LVCMOS33} [get_ports {PMOD0[4]}]
set_property -dict {PACKAGE_PIN H6 IOSTANDARD LVCMOS33} [get_ports {PMOD0[5]}]
set_property -dict {PACKAGE_PIN J6 IOSTANDARD LVCMOS33} [get_ports {PMOD0[6]}]
set_property -dict {PACKAGE_PIN J7 IOSTANDARD LVCMOS33} [get_ports {PMOD0[7]}]
set_property PULLDOWN true [get_ports {PMOD0[0] PMOD0[1] PMOD0[2] PMOD0[3] PMOD0[4] PMOD0[5] PMOD0[7]}]
set_property PULLUP true [get_ports {PMOD0[6]}]

# PMOD1 (J87) = uo_out
set_property -dict {PACKAGE_PIN J9  IOSTANDARD LVCMOS33} [get_ports {PMOD1[0]}]
set_property -dict {PACKAGE_PIN K9  IOSTANDARD LVCMOS33} [get_ports {PMOD1[1]}]
set_property -dict {PACKAGE_PIN K8  IOSTANDARD LVCMOS33} [get_ports {PMOD1[2]}]
set_property -dict {PACKAGE_PIN L8  IOSTANDARD LVCMOS33} [get_ports {PMOD1[3]}]
set_property -dict {PACKAGE_PIN L10 IOSTANDARD LVCMOS33} [get_ports {PMOD1[4]}]
set_property -dict {PACKAGE_PIN M10 IOSTANDARD LVCMOS33} [get_ports {PMOD1[5]}]
set_property -dict {PACKAGE_PIN M8  IOSTANDARD LVCMOS33} [get_ports {PMOD1[6]}]
set_property -dict {PACKAGE_PIN M9  IOSTANDARD LVCMOS33} [get_ports {PMOD1[7]}]

# LEDs
set_property -dict {PACKAGE_PIN D5 IOSTANDARD LVCMOS33} [get_ports {LED[0]}]
set_property -dict {PACKAGE_PIN D6 IOSTANDARD LVCMOS33} [get_ports {LED[1]}]
set_property -dict {PACKAGE_PIN A5 IOSTANDARD LVCMOS33} [get_ports {LED[2]}]
set_property -dict {PACKAGE_PIN B5 IOSTANDARD LVCMOS33} [get_ports {LED[3]}]

set_false_path -from [get_ports {PMOD0[*] CPU_RESET}]
set_false_path -to [get_ports {PMOD1[*] LED[*]}]
