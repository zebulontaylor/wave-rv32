# The top has only CPU ports. No surrogate loads or local clock offsets
# remain. Time every registered path across the three ordinary functions.
source [file join [file dirname [info script]] ../surf/paths.tcl]
measure scalar $source(launch) $sink(capture)
measure target $source(ctrl_tx) $sink(ctrl_rx)
measure operations $source(logic_tx) $sink(logic_rx)
measure ctrl_launch $starts $sink(ctrl_tx)
measure ctrl_forward $source(capture) $sink(ctrl_tx)
measure logic_launch $starts $sink(logic_tx)
measure launch $starts $sink(launch)
measure decode $source(id) $ends
measure rf_read $source(array) $sink(snapshot)
