read_liberty $env(LIB)
read_verilog ../$env(UNIT).v
link_design rv32_surf_dual
set_cmd_units -time ns -capacitance pF
source ../groups.tcl
set pulse [expr {$env(UNIT) eq "pulse"}]
set inputs [get_ports {reset dmem_rdata* imem_rdata*}]

# Put all source edges at zero to measure each leg. The burst offset
# applies only to saved Q and macro Q paths, not to the CPU flops.
if {$pulse} {
    create_clock -name clk -period 6.200 -waveform {0 0.380} [get_ports {clk fast}]
    set inputs [concat $inputs [get_ports {select_second macro_q*}]]
    set_load 0.0197 [get_ports macro_tx*]
    set fast_clk [get_pins arithmetic.receive*.save/CLK]
    set fast_d [get_pins arithmetic.receive*.save/D]
    if {[llength $fast_clk] != 32 || [llength $fast_d] != 32} {error "missing capture bank"}
} else {
    create_clock -name clk -period 6.200 [get_ports clk]
}
if {[llength [all_registers -clock_pins]] != [llength $slow_clk] + 32*$pulse} {
    error "OpenSTA and Yosys register counts differ"
}
set_clock_transition 0.100 [all_clocks]
set_clock_uncertainty 0.020 [all_clocks]
set_input_transition 0.100 $inputs
set_input_delay -clock clk 0 $inputs
if {$pulse} {set_input_transition 0.053 [get_ports select_second]}
set_output_delay -clock clk 0 [all_outputs]
set_load 0.006 [get_ports {imem_addr* dmem_addr* dmem_read dmem_write dmem_wdata*}]

proc measure {name from to {opt -from}} {
    report_checks $opt $from -to $to -path_delay min_max -format full_clock_expanded \
        -fields {slew capacitance fanout} -digits 6 > $name.rpt
    set count 1
    if {[string match input_* $name] || $name in {select recover}} {set count 65}
    if {[string match *_return $name] || $name eq "handoff" || [string match adder_* $name]} {
        set count 32
    }
    foreach sense {min max} {
        set paths [find_timing_paths $opt $from -to $to -path_delay $sense -group_path_count $count -endpoint_path_count 1]
        set pins {}
        foreach path $paths {lappend pins [get_full_name [get_property $path endpoint]]}
        if {[llength [lsort -unique $pins]] != $count} {error "missing $sense path in $name"}
        set p [lindex $paths 0]
        set slack($sense) [expr {1e12 * [$p slack]}]
    }
    set start [get_full_name [get_property $p startpoint]]
    set end [get_full_name [get_property $p endpoint]]
    puts "PATH $name [expr {int(ceil(6200 - $slack(max)))}] [expr {int(floor($slack(min)))}] $start $end"
}

measure registers $slow_clk $slow_d
measure pc $slow_clk $pc_d
measure target $slow_clk $target_d
if {!$pulse && $env(DUAL) && [info exists env(CORNER)] && $env(CORNER) eq "tt"} {
    measure matches $slow_clk $matches_d
    measure snapshot $slow_clk $snapshot_d
    if {[info exists scores_clk]} {
        measure score_read $scores_clk $slow_d
        measure score_write $slow_clk $scores_d
    }
}
measure fetch $slow_clk [get_ports imem_addr*]
set words {}
for {set i 0} {$i < 32} {incr i} {lappend words [format {imem_rdata[%d]} $i]}
measure instruction [get_ports $words] $slow_d
if {$env(DUAL)} {measure instruction2 [get_ports imem_rdata2*] $slow_d}
measure request $slow_clk [get_ports {dmem_addr* dmem_read}]
measure response [get_ports dmem_rdata*] $slow_d
measure store $slow_clk [get_ports {dmem_addr* dmem_write dmem_wdata*}]
measure reset [get_ports reset] $slow_d
foreach lane $lanes {
    measure launch_$lane $slow_clk $tx_d($lane)
    if {$pulse} {
        measure input_$lane $tx_clk($lane) [get_ports macro_tx*]
    } else {
        measure adder_$lane $tx_clk($lane) $slow_d
    }
}
if {$pulse} {
    measure select [get_ports select_second] [get_ports macro_tx*] -rise_from
    measure recover [get_ports select_second] [get_ports macro_tx*] -fall_from
    measure handoff [get_ports macro_q*] $fast_d
    measure first_return $fast_clk $slow_d
    if {$env(DUAL)} {measure second_return [get_ports macro_q*] $slow_d}

    # At a 1 -> 1 handoff the newer operand must reach the combining
    # NAND before the old operand is disconnected.
    foreach {name branch} {new b old a} {
        set outputs [get_pins arithmetic.drive*.$branch/Y]
        if {[llength $outputs] != 65} {error "missing selector legs"}
        if {$env(DUAL)} {
            report_checks -rise_from [get_ports select_second] -through $outputs \
                -to [get_ports macro_tx*] -group_path_count 65 -endpoint_path_count 1 -path_delay min_max -format full_clock_expanded \
                -fields {slew capacitance fanout} -digits 6 > $name.rpt
        }
    }
    create_clock -name burst -period 0.760 -waveform {0 0.380} [get_ports fast]
    set_clock_transition 0.100 [get_clocks burst]
}
report_check_types -min_pulse_width -digits 6 -no_line_splits > widths.rpt
foreach kind {max_slew max_capacitance max_fanout min_period min_pulse_width} {
    report_check_types -$kind -violators -digits 6 -no_line_splits > $kind.rpt
}
