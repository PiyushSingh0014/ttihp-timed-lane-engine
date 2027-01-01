# Vivado batch build of the Timed-Lane Engine FPGA prototype (non-project mode).
#
#   vivado -mode batch -source fpga/build.tcl -tclargs <board> <out_dir> [clk_mhz] [rom_file] [program]
#     board    zedboard | zcu104
#     clk_mhz  chip clock: 60 (default), 50, 40 or 30
#     rom_file self-test ROM made for that clock; - = fpga/selftest_rom.mem (made for 60 MHz)
#     program  1 = also program the board over JTAG after the build
#
# Run from the repository root. Writes the bitstream, timing/utilisation reports and a one-line
# summary (FPGA_RESULT ...) to <out_dir>.
set board   [lindex $argv 0]
set out     [lindex $argv 1]
set mhz     [expr {[llength $argv] > 2 ? [lindex $argv 2] : 60}]
set rom     [expr {[llength $argv] > 3 && [lindex $argv 3] ni {"" "-"} ? [lindex $argv 3] : "fpga/selftest_rom.mem"}]
set program [expr {[llength $argv] > 4 ? [lindex $argv 4] : 0}]

switch $board {
  zedboard { set part xc7z020clg484-1;      set top tle_zedboard; set vco 1200 }
  zcu104   { set part xczu7ev-ffvc1156-2-e; set top tle_zcu104;   set vco 1200 }
  default  { puts "FPGA_RESULT FAIL unknown board $board"; exit 1 }
}
set div [expr {$vco / $mhz}]
file mkdir $out
puts "Board $board ($part), chip clock $mhz MHz (MMCM divide $div), ROM $rom"

read_verilog src/tt_um_piyushsingh0014_tle.v src/tle_lane.v src/tle_neural.v src/tle_repair.v fpga/tle_fpga_core.v fpga/$board/$top.v
read_xdc fpga/$board/$board.xdc
file copy -force $rom $out/selftest_rom.mem
add_files -norecurse $out/selftest_rom.mem
set_property file_type {Memory Initialization Files} [get_files $out/selftest_rom.mem]

synth_design -top $top -part $part -include_dirs src -verilog_define TLE_FLOP_IMEM \
  -generic CLK_DIV=$div
opt_design
place_design
phys_opt_design
route_design

report_utilization -file $out/utilization.txt
report_timing_summary -max_paths 10 -file $out/timing.txt
set wns [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -setup]]
set whs [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -hold]]
set luts [llength [get_cells -hier -filter {PRIMITIVE_GROUP == LUT}]]
set ffs  [llength [get_cells -hier -filter {PRIMITIVE_GROUP == FLOP_LATCH}]]
write_bitstream -force $out/tle_$board.bit

set ok [expr {$wns >= 0 && $whs >= 0}]
set line "FPGA_RESULT [expr {$ok ? "PASS" : "FAIL"}] board=$board clk=${mhz}MHz wns=$wns whs=$whs luts=$luts ffs=$ffs"
puts $line
set fh [open $out/summary.txt w]; puts $fh $line; close $fh

if {$program && $ok} {
  open_hw_manager
  connect_hw_server
  open_hw_target
  set dev [lindex [get_hw_devices -filter {NAME =~ xc7z* || NAME =~ xczu*}] 0]
  current_hw_device $dev
  set_property PROGRAM.FILE $out/tle_$board.bit $dev
  program_hw_devices $dev
  puts "FPGA_PROGRAMMED $dev"
  close_hw_manager
}
if {!$ok} { exit 1 }
