source [file join [file dirname [info script]] ../surf/paths.tcl]
measure rf_read $source(array) $sink(snapshot)
measure ctrl_launch $starts $sink(ctrl_tx)
measure ctrl_forward $source(capture) $sink(ctrl_tx)
measure ctrl_pc $source(ctrl_rx) $sink(pc)
measure ctrl_to_regs $source(ctrl_rx) $ends
measure ctrl_tag $source(tags) $sink(ctrl_tx)
measure decode $source(id) $ends
measure decode_ctrl $source(id) $sink(ctrl_tx)
if {$env(CONVENTIONAL)} {
    measure ctrl_adder $source(ctrl_tx) $sink(ctrl_rx)
} else {
    measure ctrl_receiver [get_ports ctrl_stored*] $sink(ctrl_rx)
    set f [open control.tsv w]
    puts $f "pin\tarrival_min_ns\tarrival_max_ns\tslew_min_ns\tslew_max_ns"
    foreach pin $sink(ctrl_tx) {
        set a [expr {min([get_property $pin arrival_min_rise], [get_property $pin arrival_min_fall])}]
        set b [expr {max([get_property $pin arrival_max_rise], [get_property $pin arrival_max_fall])}]
        set m [expr {min([get_property $pin slew_min_rise], [get_property $pin slew_min_fall])}]
        set s [expr {max([get_property $pin slew_max_rise], [get_property $pin slew_max_fall])}]
        puts $f "[get_full_name $pin]\t$a\t$b\t$m\t$s"
    }
    close $f
}
if {$env(OPS)} {
    measure logic_launch $starts $sink(logic_tx)
    measure logic_to_pc $source(logic_rx) $sink(pc)
    measure logic_to_launch $source(logic_rx) $sink(logic_tx)
    measure logic_to_scalar $source(logic_rx) $sink(launch)
    if {$env(CONVENTIONAL)} {
        measure logic_unit $source(logic_tx) $sink(logic_rx)
    } else {
        measure logic_receiver [get_ports logic_stored*] $sink(logic_rx)
        set f [open logic.tsv w]
        puts $f "pin\tarrival_min_ns\tarrival_max_ns\tslew_min_ns\tslew_max_ns"
        foreach pin $sink(logic_tx) {
            set a [expr {min([get_property $pin arrival_min_rise], [get_property $pin arrival_min_fall])}]
            set b [expr {max([get_property $pin arrival_max_rise], [get_property $pin arrival_max_fall])}]
            set m [expr {min([get_property $pin slew_min_rise], [get_property $pin slew_min_fall])}]
            set s [expr {max([get_property $pin slew_max_rise], [get_property $pin slew_max_fall])}]
            puts $f "[get_full_name $pin]\t$a\t$b\t$m\t$s"
        }
        close $f
    }
}
