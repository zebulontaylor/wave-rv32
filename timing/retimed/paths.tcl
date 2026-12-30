# Keep all path constraints identical to the original screen. The retimed
# register file ends at a snapshot flop, so its new launch path starts there.
source [file join [file dirname [info script]] ../surf/paths.tcl]
measure rf_read $source(array) $sink(snapshot)
if {$env(TOP) == "rv32_surf_retimed"} {
    measure launch $starts $sink(launch)
    measure feedback $source(capture) $sink(launch)
    measure data_feedback $source(upper) $sink(launch)
    measure tag_feedback $source(tags) $sink(launch)
    measure wb_launch $source(wb) $sink(launch)
    measure rf_launch $source(snapshot) $sink(launch)
    measure issue $starts $sink(first)
    measure capture_redirect $source(capture) $sink(pc)
    measure capture_wb $source(capture) $sink(wb)
    measure adder $source(launch) $sink(capture)
}
