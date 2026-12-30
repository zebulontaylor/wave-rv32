read_liberty $env(LIB)
read_verilog mapped.v
link_design rv32_surf_burst
set_cmd_units -time ns -capacitance pF
source groups.tcl

# Use the CPU edge as time zero for every path. The saved bank's
# last clock is 4590 ps later. Check its inputs and outputs against
# the fast timing windows in Python.
create_clock -name clk -period 6.200 -waveform {0 0.380} [get_ports {clk fast}]
set_clock_transition 0.100 [all_clocks]
set_clock_uncertainty 0.020 [all_clocks]
set_input_transition 0.100 [all_inputs]
set_input_delay -clock clk 0 [get_ports {reset dmem_rdata* imem_rdata* select_second macro_q*}]
set_input_transition 0.053 [get_ports select_second]
set_output_delay -clock clk 0 [all_outputs]
set_load 0.006 [get_ports {imem_addr* dmem_addr* dmem_read dmem_write dmem_wdata*}]
set_load 0.0197 [get_ports macro_tx*]

proc measure {name from to {opt -from}} {
    report_checks $opt $from -to $to -path_delay min_max -format full_clock_expanded \
        -fields {slew capacitance fanout} -digits 6 > $name.rpt
    foreach sense {min max} {
        set paths [find_timing_paths $opt $from -to $to -path_delay $sense -group_path_count 1]
        if {[llength $paths] != 1} {error "missing $sense path in $name"}
        set p [lindex $paths 0]
        set slack($sense) [expr {1e12 * [$p slack]}]
    }
    set start [get_full_name [get_property $p startpoint]]
    set end [get_full_name [get_property $p endpoint]]
    puts "PATH $name [expr {int(ceil(6200 - $slack(max)))}] [expr {int(floor($slack(min)))}] $start $end"
}

measure registers $slow_clk $slow_d
measure to_second $slow_clk $second_d
measure first_input $slow_clk [get_ports macro_tx*]
measure to_pc $slow_clk $pc_d
measure select [get_ports select_second] [get_ports macro_tx*] -rise_from
measure recover [get_ports select_second] [get_ports macro_tx*] -fall_from
measure second_to_pc [get_ports macro_q*] $pc_d
measure second_to_mem [get_ports macro_q*] $mem_d
measure first_to_pc $fast_clk $pc_d
measure first_to_mem $fast_clk $mem_d
measure handoff [get_ports macro_q*] $fast_d
measure fetch $slow_clk [get_ports imem_addr*]
measure instruction [get_ports imem_rdata*] $slow_d
measure request $slow_clk [get_ports {dmem_addr* dmem_read}]
measure response [get_ports dmem_rdata*] $slow_d
measure store $slow_clk [get_ports {dmem_addr* dmem_write dmem_wdata*}]
measure reset [get_ports reset] $slow_d
foreach kind {max_slew max_capacitance max_fanout min_period min_pulse_width} {
    report_check_types -$kind -violators -digits 6 -no_line_splits > $kind.rpt
}

# Check the make-before-break interval at the combining NAND. If both
# operands are high, the low B pin must reach it before A rises.
foreach {name branch} {new b old a} {
    set branch_outputs [get_pins arithmetic.drive*.$branch/Y]
    if {[llength $branch_outputs] != 65} {error "missing selector legs"}
    report_checks -rise_from [get_ports select_second] -through $branch_outputs \
        -to [get_ports macro_tx*] -path_delay min_max -format full_clock_expanded \
        -fields {slew capacitance fanout} -digits 6 > $name.rpt
}

# Unlike the setup decomposition, the minimum pulse check needs the
# actual 380 ps low phase at the bank clock.
create_clock -name burst -period 0.760 -waveform {0 0.380} [get_ports fast]
set_clock_transition 0.100 [get_clocks burst]
report_check_types -min_pulse_width -digits 6 -no_line_splits > widths.rpt
report_check_types -min_pulse_width -violators -digits 6 -no_line_splits > min_pulse_width.rpt
