source [file join [file dirname [info script]] ../surf/paths.tcl]
measure rf_read $source(array) $sink(snapshot)
measure word $starts $sink(operands)
if {$env(PARALLEL)} {
    measure parallel $source(operands) $sink(partials)
} else {
    measure dot_pins $source(operands) [get_ports dot_word*]
    measure dot_request $starts [get_ports dot_request]
    measure dot_reset [get_ports reset] [get_ports dot_request]
    measure dot_return [get_ports dot_halves*] $sink(partials)
}
measure fold $source(partials) $sink(wb)
set f [open operand.tsv w]
puts $f "pin\tarrival_min_ns\tarrival_max_ns\tslew_min_ns\tslew_max_ns"
foreach pin $sink(operands) {
    set a [expr {min([get_property $pin arrival_min_rise], [get_property $pin arrival_min_fall])}]
    set b [expr {max([get_property $pin arrival_max_rise], [get_property $pin arrival_max_fall])}]
    set m [expr {min([get_property $pin slew_min_rise], [get_property $pin slew_min_fall])}]
    set s [expr {max([get_property $pin slew_max_rise], [get_property $pin slew_max_fall])}]
    puts $f "[get_full_name $pin]\t$a\t$b\t$m\t$s"
}
close $f
