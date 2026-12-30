read_liberty $env(LIB)
read_verilog ../mapped.v
link_design rv32_core
set_cmd_units -time ns
create_clock -period 10 [get_ports clk]
set_clock_transition 0.1 [all_clocks]
set_clock_uncertainty 0.02 [all_clocks]

# External memories and the reset source have no timing model.
set pins [all_registers -data_pins]
report_checks -from [all_clocks] -to $pins -path_delay min_max -format full_clock_expanded -digits 6 > critical.rpt
report_check_types -max_slew -max_capacitance -max_fanout -violators -no_line_splits > limits.rpt
foreach sense {min max} {
    set paths [find_timing_paths -from [all_clocks] -to $pins -path_delay $sense -group_path_count 1]
    if {[llength $paths] != 1} { error "Missing $sense register path" }
    set slack($sense) [expr {1e12 * [[lindex $paths 0] slack]}]
}
puts "setup_period_ps=[expr {int(ceil(10000 - $slack(max)))}] hold_slack_ps=[expr {int(floor($slack(min)))}]"
