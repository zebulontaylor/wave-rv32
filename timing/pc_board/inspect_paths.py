"""Measure the two-slot admission path and local gate arrival times at TT."""
import re
from screen import run
from waveforms import FIELDS

# Inputs come from the two public VCS schedules. Keep the data arrival
# assumptions separate from the clock and from decoded admission.
PROFILES = {
    "overlap": dict(period=5000, imem=450, offer=(500, 700), send=850, drop=(300, 420),
                    receive=(2400, 2750), decision=2940, write_window=(4250, 4670)),
    "service": dict(period=6350, imem=2800, offer=(2850, 3300), send=3500, drop=(700, 1150),
                    receive=(3700, 4150), decision=4300, write_window=(5800, 6250)),
}


def measure(out, lib, banks, name, profile):
    out.mkdir()
    period = profile["period"]
    script = f"""read_liberty {{{lib}}}
read_verilog ../mapped.v
link_design rv32_pc_board_core
set_cmd_units -time ns -capacitance pF
create_clock -name clk -period {period/1000} [get_ports clk]
set_input_transition 0.1 [all_inputs]
set_clock_transition 0.1 [all_clocks]
set_input_delay -clock clk 0 [all_inputs -no_clock]
set_clock_uncertainty 0.020 [all_clocks]
set_load 0.006 [all_outputs]
set_output_delay -clock clk 0 [all_outputs]
"""
    paths = {}

    def report(key, source, target, sense="max", edge=""):
        nonlocal script
        paths[key] = f"{key}.rpt"
        script += (f"report_checks -from {source} -{edge}to {target} -unconstrained "
                   f"-path_delay {sense} {FIELDS} > {key}.rpt\n")

    imem = "[get_ports imem_rdata*]"
    report("fetch", "[get_clocks clk]", "[get_ports imem_addr*]")
    report("pc", "[get_clocks clk]", "[get_pins {" +
           " ".join(x + "/D" for x in banks["execute_pc"]) + "}]")
    report("admission", imem, "[get_pins keep_armed/D]")
    report("start", "[get_ports send]", "[get_ports execute_launch]", edge="rise_")
    for key, source in [("tag0", "offer"), ("tag1", "offer"), ("effects0", "receive"),
                        ("effects1", "receive"), ("execute_regs", "write_window")]:
        end = f"[get_pins {{{banks[key][0]}/GATE}}]"
        report(key + "_open", f"[get_ports {source}]", end, "max", "rise_")
        report(key + "_close", f"[get_ports {source}]", end, "min", "fall_")
    # Only the two direct strobes are promoted to latch clocks.
    # The trial explicitly charges 20 ps uncertainty and real setup.
    rise, fall = profile["offer"]
    script += f"""create_clock -name arm -period {period/1000} -waveform {{{rise/1000} {fall/1000}}} [get_pins keep_armed/GATE]
create_clock -name head -period {period/1000} -waveform {{{profile['drop'][0]/1000} {profile['drop'][1]/1000}}} [get_pins keep_head/GATE]
set_clock_uncertainty 0.020 [all_clocks]
set_clock_transition 0.1 [all_clocks]
set_input_delay -clock clk -max {profile['imem']/1000} {imem}
report_checks -from {imem} -to [get_pins keep_armed/D] -path_delay max {FIELDS} > arm.rpt
report_check_types -min_pulse_width -digits 6 > width.rpt
report_check_types -max_slew -max_capacitance -violators -digits 6 > drive.rpt
"""
    (out / "measure.tcl").write_text(script)
    log = run(["sta", "-threads", "1", "-no_init", "-exit", "measure.tcl"], out, "sta.log")
    if re.search(r"^(Error|Warning):", log, re.M):
        raise ValueError(f"OpenSTA diagnostics in {out}")
    timings = {}
    for key, file in paths.items():
        report = (out / file).read_text()
        arrival = re.search(r"([.\d]+) +data arrival time", report)
        if not arrival:
            raise ValueError(f"missing {name} {key} path")
        timings[key] = round(1000 * float(arrival[1]), 3)
    for key in ("arm", "pc"):
        body = (out / f"{key}.rpt").read_text()
        slack = re.search(r"([-.\d]+) +slack \(", body)
        timings[key + "_slack"] = round(1000 * float(slack[1]), 3)
    width = re.search(r"(\S+)\s+\((high|low)\)\s+[.\d]+\s+[.\d]+\s+([-.\d]+)",
                      (out / "width.rpt").read_text())
    timings["pulse_slack"] = round(1000 * float(width[3]), 3)
    timings["fetch_budget"] = round(profile["imem"] - timings["fetch"], 3)
    timings["imem_2500_admission_arrival"] = round(timings["fetch"] + 2500 + timings["admission"], 3)
    return dict(inputs_ps=profile, paths_ps=timings, worst_pulse_pin=width[1],
                drive_violations=(out / "drive.rpt").read_text().count("(VIOLATED)"))
