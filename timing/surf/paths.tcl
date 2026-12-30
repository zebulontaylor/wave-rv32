read_liberty $env(LIB)
read_verilog ../mapped.v
link_design $env(TOP)
set_cmd_units -time ns -capacitance pF
set period [expr {$env(PERIOD_PS) / 1000.0}]
set high [expr {$env(HIGH_PS) / 1000.0}]
create_clock -period $period -waveform [list 0 $high] [get_ports clk]
set_clock_transition 0.100 [all_clocks]
set_clock_uncertainty 0.020 [all_clocks]

source ../groups.tcl
set starts [all_registers -clock_pins]
set ends [all_registers -data_pins]
if {[llength $starts] != $flops} {error "OpenSTA and Yosys disagree about the register count"}

# Use a 6 fF port load and a 100 ps incoming ramp. Zero external delays
# measure the two memory legs separately and expose the remaining budget.
set inputs [get_ports {reset dmem_rdata* imem_rdata*}]
set loads [get_ports {imem_addr* dmem_addr* dmem_read dmem_write dmem_wdata*}]
if {$env(TOP) == "rv32_surf_core"} {
    set inputs [concat $inputs [get_ports macro_stored*]]
    set loads [concat $loads [get_ports macro_tx*]]
    if {$env(DRIVE)} {
        set data_nets [get_nets -of_objects $sink(launch)]
        if {[llength $data_nets] != 65} {error "Missing launch pin"}
        # Include the macro input capacitance and local wire estimate.
        # The output buffer input adds about 1.7 fF to the capture Q load.
        set_load 0.018 $data_nets
        set_load 0.0044 [get_nets -of_objects $result(capture)]
    }
    set_clock_latency [expr {-$env(ADVANCE_PS) / 1000.0}] $source(launch)
    set_clock_latency [expr {$env(CAPTURE_PS) / 1000.0}] $source(capture)
}
set_input_transition 0.100 $inputs
set_input_delay -clock clk 0 $inputs
set_output_delay -clock clk 0 [all_outputs]
set_load 0.006 $loads

proc measure {name from to} {
    report_checks -from $from -to $to -path_delay min_max -format full_clock_expanded \
        -fields {slew capacitance fanout} -digits 6 > $name.rpt
    foreach sense {min max} {
        set paths [find_timing_paths -from $from -to $to -path_delay $sense -group_path_count 1]
        if {[llength $paths] != 1} {error "Missing $sense path in $name"}
        set p [lindex $paths 0]
        set slack($sense) [expr {1e12 * [$p slack]}]
    }
    set start [get_full_name [get_property $p startpoint]]
    set end [get_full_name [get_property $p endpoint]]
    set cost [expr {int(ceil($::env(PERIOD_PS) - $slack(max)))}]
    set hold [expr {int(floor($slack(min)))}]
    puts "PATH $name $cost $hold $start $end"
}

measure registers $starts $ends
measure redirect $starts $sink(pc)
measure wb_feedback $source(wb) $ends
measure fetch $starts [get_ports imem_addr*]
measure instruction [get_ports imem_rdata*] $ends
measure request $starts [get_ports {dmem_addr* dmem_read}]
measure response [get_ports dmem_rdata*] $ends
measure store $starts [get_ports {dmem_addr* dmem_write dmem_wdata*}]
measure reset [get_ports reset] $ends
if {$env(TOP) == "rv32_surf_core"} {
    measure launch $starts $sink(launch)
    measure feedback $source(capture) $sink(launch)
    measure data_feedback $source(upper) $sink(launch)
    measure tag_feedback $source(tags) $sink(launch)
    measure wb_launch $source(wb) $sink(launch)
    measure rf_launch $source(rf) $sink(launch)
    measure issue $starts $sink(first)
    measure capture_redirect $source(capture) $sink(pc)
    measure capture_wb $source(capture) $sink(wb)
    set f [open launch.tsv w]
    puts $f "pin\tarrival_min_ns\tarrival_max_ns\tslew_min_ns\tslew_max_ns"
    foreach pin $sink(launch) {
        set a [expr {min([get_property $pin arrival_min_rise], [get_property $pin arrival_min_fall])}]
        set b [expr {max([get_property $pin arrival_max_rise], [get_property $pin arrival_max_fall])}]
        set m [expr {min([get_property $pin slew_min_rise], [get_property $pin slew_min_fall])}]
        set s [expr {max([get_property $pin slew_max_rise], [get_property $pin slew_max_fall])}]
        puts $f "[get_full_name $pin]\t$a\t$b\t$m\t$s"
    }
    close $f
    measure transmitter $source(launch) [get_ports macro_tx*]
    measure receiver [get_ports macro_stored*] $sink(capture)
}
report_check_types -max_slew -max_capacitance -max_fanout -min_period -min_pulse_width \
    -digits 6 -no_line_splits > margins.rpt
foreach kind {max_slew max_capacitance max_fanout min_period min_pulse_width} {
    report_check_types -$kind -violators -digits 6 -no_line_splits > $kind.rpt
}
