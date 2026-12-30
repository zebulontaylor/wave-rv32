read_liberty $env(LIB)
read_verilog ../mapped.v
read_verilog ../banks.v
link_design banks
set_cmd_units -time ns -capacitance pF
create_clock -period 4.600 -waveform {0 0.380} [get_ports clk]
set_clock_transition 0.100 [all_clocks]
set_clock_uncertainty 0.020 [all_clocks]

set starts [get_pins l*/CLK]
set ends [get_pins c*/D]
if {[llength $starts] != 65 || [llength $ends] != $env(CAPTURES)} {error "wrong register count"}
report_checks -from $starts -to $ends -path_delay min_max -format full_clock_expanded \
    -fields {slew capacitance fanout} -digits 6 > critical.rpt
foreach sense {min max} {
    set paths [find_timing_paths -from $starts -to $ends -path_delay $sense \
        -endpoint_path_count 1 -group_path_count $env(CAPTURES)]
    if {[llength $paths] != $env(CAPTURES)} {error "missing $sense timing paths"}
    set path [lindex $paths 0]
    set start [get_full_name [get_property $path startpoint]]
    set end [get_full_name [get_property $path endpoint]]
    set slack [expr {int(floor(1e12 * [$path slack]))}]
    puts "PATH $sense $slack $start $end"
}

# Include the launch Qs and every internal driver in the slew screen.
set peak 0
foreach pin [get_pins -hierarchical *] {
    if {[get_property $pin direction] != "output"} {continue}
    set slew [expr {max([get_property $pin slew_max_rise], [get_property $pin slew_max_fall])}]
    if {$slew > $peak} {
        set peak $slew
        set worst [get_full_name $pin]
    }
}
puts "SLEW [expr {int(ceil(1000 * $peak))}] $worst"
report_check_types -max_slew -max_capacitance -max_fanout -min_period -min_pulse_width \
    -digits 6 -no_line_splits > margins.rpt
foreach kind {max_slew max_capacitance max_fanout min_period min_pulse_width} {
    report_check_types -$kind -violators -digits 6 -no_line_splits > $kind.rpt
}
