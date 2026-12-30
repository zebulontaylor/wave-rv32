#!/usr/bin/env bash
# Compare the two cores with the same mapping and ideal-clock constraints.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${SKY130HD:?Set SKY130HD to the SKY130 HD Liberty directory}"
SKY130HD=$(realpath "$SKY130HD")
corners=(tt_025C_1v80 ff_n40C_1v95 ss_n40C_1v40)
tt=$SKY130HD/sky130_fd_sc_hd__${corners[0]}.lib
for pipe in 0 1; do
    out=build/timing/pipe$pipe
    mkdir -p "$out"
    (
        cd "$out"
        yosys -V > versions.log
        sta -version >> versions.log
        cat > map.ys <<YS
read_verilog -sv ../../../rtl/sll.sv ../../../rtl/rv32_core.sv
chparam -set PIPELINED_SLL $pipe rv32_core
synth -top rv32_core -flatten -noabc
dfflibmap -liberty "$tt"
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "$tt" -constr abc.constr
clean -purge
rename -enumerate
write_verilog -noattr -noexpr mapped.v
read_liberty -lib -ignore_miss_func "$tt"
check -assert
tee -o stats.json stat -json -liberty "$tt"
YS
        printf 'set_driving_cell sky130_fd_sc_hd__buf_2\nset_load 0\n' > abc.constr
        yosys -s map.ys > yosys.log
        sha256sum ../../../rtl/{sll,rv32_core}.sv mapped.v map.ys abc.constr \
            ../../../timing/{measure.tcl,screen.sh} > inputs.sha256
        echo "PIPELINED_SLL=$pipe"
        grep -m2 -E '"(sequential_)?area":' stats.json
        for corner in "${corners[@]}"; do
            lib=$SKY130HD/sky130_fd_sc_hd__${corner}.lib
            sha256sum "$lib" >> inputs.sha256
            mkdir -p "$corner"
            (
                cd "$corner"
                LIB="$lib" sta -no_init -exit ../../../../timing/measure.tcl > sta.log 2>&1
                if grep -E '^(Warning|Error):' sta.log; then exit 1; fi
                result=$(grep '^setup_period_ps=' sta.log)
                violations=$(awk '/VIOLATED/ {count++} END {print count+0}' limits.rpt)
                echo "$corner $result violations=$violations"
            )
        done
    )
done
