# Timing constraints for tt_um_piyushsingh0014_tle.
#
# Lines up to the IMEM section are LibreLane 3.1.0.dev8's generic scripts/base.sdc, unchanged,
# so the IO delays, uncertainty and derates match every other Tiny Tapeout project.

set clock_name __VIRTUAL_CLK__
set port_args ""
if { [info exists ::env(CLOCK_PORT)] && $::env(CLOCK_PORT) ne "" } {
    set port_count [llength $::env(CLOCK_PORT)]

    if { $port_count == "0" } {
        puts "\[WARNING] No CLOCK_PORT found. A dummy clock will be used."
    } elseif { $port_count != "1" } {
        puts "\[WARNING] Multi-clock files are not currently supported by the base SDC file. Only the first clock will be constrained."
    }

    if { $port_count > "0" } {
        set ::clock_name [lindex $::env(CLOCK_PORT) 0]
    }
    
    set port_args [get_ports $clock_name]
    puts "\[INFO] Using clock $clock_name"
    
    set clk_input [get_port $clock_name]
    set clk_indx [lsearch [all_inputs] $clk_input]
    set all_inputs_wo_clk [lreplace [all_inputs] $clk_indx $clk_indx ""]

    # For now, LibreLane doesn't know what port the reset is
    #set rst_input [get_port resetn]
    #set rst_indx [lsearch [all_inputs] $rst_input]
    #set all_inputs_wo_clk_rst [lreplace $all_inputs_wo_clk $rst_indx $rst_indx ""]
    set all_inputs_wo_clk_rst $all_inputs_wo_clk

    if { ![info exists ::env(SYNTH_CLK_DRIVING_CELL)] } {
        set ::env(SYNTH_CLK_DRIVING_CELL) $::env(SYNTH_DRIVING_CELL)
    }

    set_driving_cell \
      -lib_cell [lindex [split $::env(SYNTH_CLK_DRIVING_CELL) "/"] 0] \
      -pin [lindex [split $::env(SYNTH_CLK_DRIVING_CELL) "/"] 1] \
      $clk_input
} else {
    set all_inputs_wo_clk [all_inputs]
    set all_inputs_wo_clk_rst $all_inputs_wo_clk
}
create_clock {*}$port_args -name $clock_name -period $::env(CLOCK_PERIOD)

set input_delay_value [expr $::env(CLOCK_PERIOD) * $::env(IO_DELAY_CONSTRAINT) / 100]
set output_delay_value [expr $::env(CLOCK_PERIOD) * $::env(IO_DELAY_CONSTRAINT) / 100]
puts "\[INFO] Setting output delay to: $output_delay_value"
puts "\[INFO] Setting input delay to: $input_delay_value"

set_max_fanout $::env(MAX_FANOUT_CONSTRAINT) [current_design]
if { [info exists ::env(MAX_TRANSITION_CONSTRAINT)] } {
    set_max_transition $::env(MAX_TRANSITION_CONSTRAINT) [current_design]
}
if { [info exists ::env(MAX_CAPACITANCE_CONSTRAINT)] } {
    set_max_capacitance $::env(MAX_CAPACITANCE_CONSTRAINT) [current_design]
} 

# correct resetn
set clocks [get_clocks $clock_name]

set_input_delay $input_delay_value -clock $clocks $all_inputs_wo_clk_rst
set_output_delay $output_delay_value -clock $clocks [all_outputs]

set_driving_cell \
    -lib_cell [lindex [split $::env(SYNTH_DRIVING_CELL) "/"] 0] \
    -pin [lindex [split $::env(SYNTH_DRIVING_CELL) "/"] 1] \
    $all_inputs_wo_clk_rst

set cap_load [expr $::env(OUTPUT_CAP_LOAD) / 1000.0]
puts "\[INFO] Setting load to: $cap_load"
set_load $cap_load [all_outputs]

puts "\[INFO] Setting clock uncertainty to: $::env(CLOCK_UNCERTAINTY_CONSTRAINT)"
set_clock_uncertainty $::env(CLOCK_UNCERTAINTY_CONSTRAINT) $clocks

puts "\[INFO] Setting clock transition to: $::env(CLOCK_TRANSITION_CONSTRAINT)"
set_clock_transition $::env(CLOCK_TRANSITION_CONSTRAINT) $clocks

puts "\[INFO] Setting timing derate to: $::env(TIME_DERATING_CONSTRAINT)%"
set_timing_derate -early [expr 1-[expr $::env(TIME_DERATING_CONSTRAINT) / 100.0]]
set_timing_derate -late [expr 1+[expr $::env(TIME_DERATING_CONSTRAINT) / 100.0]]

if { [info exists ::env(OPENLANE_SDC_IDEAL_CLOCKS)] && $::env(OPENLANE_SDC_IDEAL_CLOCKS) } {
    unset_propagated_clock [all_clocks]
} else {
    set_propagated_clock [all_clocks]
}


# ---------------------------------------------------------------------------------------------
# Timed-Lane Engine: instruction memory latches
#
# Each lane's IMEM is an array of sg13cmos5l_dlhq_1 latches. Every row has its own clock gate
# (sg13cmos5l_lgcp_1) whose enable, imem_row_q, is a one-cycle pulse. A host write loads the
# word into imem_wd_q at clock edge k and sets imem_row_q for cycle k, so the row's latches are
# transparent only in the high phase of cycle k+1. imem_wd_q then holds until the next host
# write, which is at least one 32-bit SPI word later (more than 190 cycles at clk/6 SCK).
#
# So a latch D input never changes while its latch is open, and the stored instruction leaves
# only through the GATE->Q arc, which stays fully timed into the lane. STA cannot know this:
# it would time imem_wd_q -> D -> Q -> decode -> lane state as one cycle with time borrowing,
# and the resizer then spends hours on latch D pins whose borrowed slack is exactly zero.
# The two lines below remove only those impossible paths.
# ---------------------------------------------------------------------------------------------
set tle_imem_d [all_registers -level_sensitive -data_pins]
if { [llength $tle_imem_d] > 0 } {
    puts "\[INFO] TLE: [llength $tle_imem_d] IMEM latch data pins: D checks and D->Q paths are false"
    set_false_path -to $tle_imem_d
    set tle_latch_cells [get_lib_cells -quiet */sg13cmos5l_dlhq_1]
    if { [llength $tle_latch_cells] > 0 } {
        set_disable_timing -from D -to Q $tle_latch_cells
    }
}

# ---------------------------------------------------------------------------------------------
# Timed-Lane Engine: hold
#
# The generic file asks for 0.25 ns of clock uncertainty in hold checks too. In run 53133799682
# that made the resizer add 6,105 delay cells, 5 to 7 of them (3 to 5 ns in the slow corner) in
# series with every path that starts at a program counter. Re-timing that layout without any of
# them leaves 20 slow-corner setup misses instead of 648, and the smallest hold slack is then
# +0.05 ns before uncertainty, in the fast corner and with the 5% derate.
#
# A hold check launches and captures on the same clock edge, so jitter does not count, and the
# skew of the real clock tree and the derate are already in the numbers. About 90% of the endpoints
# that asked for a delay cell are registers that hold their own value, where the two ends share
# one clock pin. So 0.05 ns is enough for registers. The clock gates of the latch rows sit on an
# earlier branch of the clock tree than the registers that drive them, so they keep 0.25 ns.
# The resizer still adds its own margin of 0.2 ns on top (src/config.json).
# ---------------------------------------------------------------------------------------------
set_clock_uncertainty -hold 0.05 $clocks
set tle_icg [get_pins -quiet -of_objects [get_cells -quiet -hierarchical *u_icg] -filter "name==CLK"]
if { [llength $tle_icg] > 0 } {
    puts "\[INFO] TLE: [llength $tle_icg] clock gates keep the 0.25 ns hold uncertainty"
    set_clock_uncertainty -hold $::env(CLOCK_UNCERTAINTY_CONSTRAINT) $tle_icg
}

# A latch output changes only in the clock after the host wrote its row. That can reach a register
# too early only if the lane is executing that very word at that moment, which docs/isa.md rules
# out. Setup from the latches stays timed.
set tle_latch_g [all_registers -level_sensitive -clock_pins]
if { [llength $tle_latch_g] > 0 } {
    puts "\[INFO] TLE: hold from [llength $tle_latch_g] latch outputs is a false path"
    set_false_path -hold -from $tle_latch_g
}

# Signal edges: the library allows 2.5 ns. Single small gates on 2 to 3 mm wires met that on
# estimated wires and then took 5 to 10 ns in the slow corner. Place and route works to 1 ns. In
# that run 295 gates missed this at typical and 818 in the slow corner, so it costs about that many
# buffers. Sign-off reports against the library's own limit.
if { ![info exists ::env(STEP_ID)] || $::env(STEP_ID) ne "OpenROAD.STAPostPNR" } {
    set_max_transition 1.0 [current_design]
}
