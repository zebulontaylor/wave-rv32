"""Time the global PC and each local latch against its propagated control window."""
import math
import re

from screen import run

# (window offset, high time) in ps from the rising edge of clk.
NOMINAL = dict(offer=(3500, 700), receive=(11700, 700), write_window=(32100, 700),
               imem=(3000, 4200), decide=(30000, 700), ready=(29000, 30700),
               send=(5000, 1400), return_word=(31000, 1400), response=(30900, 32400))
TRIAL = dict(NOMINAL, receive=(11500, 700), write_window=(31800, 850),
             imem=(3000, 4800), control=(2900, 4800), ready=(29000, 31200), response=(30500, 32800))
SOURCES = {"commit_insn": "offer", "effects": "receive", "done": "receive",
           "commit_data": "write_window", "execute_regs": "write_window",
           "execute_launch": "send", "writeback_launch": "return_word"}
FIELDS = "-fields {fanout cap slew} -digits 6 -format full_clock_expanded"


def base(lib, measured):
    script = f"""read_liberty {{{lib}}}
read_verilog ../mapped.v
link_design rv32_pc_only_core
set_cmd_units -time ns -capacitance pF
create_clock -name clk -period 40 [get_ports clk]
set_input_transition 0.1 [all_inputs]
set_clock_transition 0.1 [all_clocks]
set_input_delay -clock clk 0 [all_inputs -no_clock]
set_load 0.006 [all_outputs]
set_output_delay -clock clk 0 [all_outputs]
"""


    if measured:
        script += "set_clock_transition 0.060 [get_clocks clk]\n"
        for port, source in measured.items():
            for sense in ("rise", "fall"):
                slew = source[sense + "_slew_ps"] / 1000
                script += f"set_input_transition -{sense} {slew} [get_ports {port}]\n"
    return script


def invoke(out, tcl):
    (out / "measure.tcl").write_text(tcl)
    log = run(["sta", "-threads", "1", "-no_init", "-exit", "measure.tcl"], out, "sta.log")
    if re.search(r"^(Error|Warning):", log, re.M):
        raise ValueError(f"OpenSTA diagnostics in {out}")


def delays(out, lib, banks, measured=None):
    script = base(lib, measured)
    for name, port in SOURCES.items():
        endpoint = (f"[get_pins {{{banks[name][0]}/GATE}}]" if name in banks
                    else f"[get_ports {name}]")
        for sense, analysis in (("rise", "max"), ("fall", "min")):
            script += (f"report_checks -from [get_ports {port}] -{sense}_to {endpoint} "
                       f"-unconstrained -path_delay {analysis} {FIELDS} > {name}_{sense}.rpt\n")
    for key, source, sink in (("response", "[get_ports dmem_rdata*]", "writeback_response*"),
                              ("fetch", "[get_clocks clk]", "imem_addr*")):
        for sense in ("min", "max"):
            script += (f"report_checks -from {source} -to [get_ports {sink}] "
                       f"-path_delay {sense} {FIELDS} > {key}_{sense}.rpt\n")
    for key in ("max_slew", "max_capacitance"):
        script += f"report_check_types -{key} -violators -digits 6 > {key}.rpt\n"
    invoke(out, script)
    result = {}
    for name in SOURCES:
        row = {}
        for sense in ("rise", "fall"):
            report = (out / f"{name}_{sense}.rpt").read_text()
            end = re.search(r"([.\d]+)\s+[.\d]+\s+([.\d]+) [\^v] [^\n]+\n\s+[.\d]+ +data arrival", report)
            if not end:
                raise ValueError(f"missing {name} {sense} delay")
            row[sense] = round(1000 * float(end[2]), 3)
            row[f"{sense}_slew"] = round(1000 * float(end[1]), 3)
        result[name] = row
    for key in ("response", "fetch"):
        result[key] = {}
        for sense in ("min", "max"):
            body = (out / f"{key}_{sense}.rpt").read_text()
            value = re.search(r"([.\d]+) +data arrival time", body)
            result[key][sense] = round(1000 * float(value[1]), 3)
    result["violations"] = {k: (out / f"{k}.rpt").read_text().count("(VIOLATED)")
                            for k in ("max_slew", "max_capacitance")}
    return result


def pins(bank, role):
    return "[get_pins {" + " ".join(f"{k}/{role}" for k in bank) + "}]"


def launch(edges, key, phase, depth):
    # The graph model uses 112 ps per level and clips the fall after
    # 1,400 ps. A late external falling edge cannot extend that model.
    gate = edges[key]
    phase, width = phase
    start = phase + gate["rise"] + depth * 112
    end = min(start + 1400, phase + gate["fall"] + depth * 112 + width)
    return round(start, 3), round(end, 3)


def window(out, lib, banks, edge, timing, measured=None):
    script = base(lib, measured)
    if measured:
        timing = dict(timing, **{k: (v["rise_ps"], round(v["fall_ps"] - v["rise_ps"], 3))
                                for k, v in measured.items()})
    windows = {}
    for name, group in banks.items():
        if name == "execute_pc":
            continue
        source = SOURCES.get(name, {"accepted": "decide", "armed": "offer"}.get(name))
        start, width = timing[source]
        source_slew = measured[source] if measured else {"rise_slew_ps": 100, "fall_slew_ps": 100}
        pin = edge.get(name, dict(rise=0, fall=0, rise_slew=source_slew["rise_slew_ps"],
                                  fall_slew=source_slew["fall_slew_ps"]))
        rise, fall = start + pin["rise"], start + width + pin["fall"]
        windows[name] = [round(rise, 3), round(fall, 3)]
        if fall <= rise:
            raise ValueError(f"missing propagated {name} pulse")
        script += (f"create_clock -name {name} -period 40 -waveform {{{rise/1000} {fall/1000}}} "
                   f"{pins(group, 'GATE')}\n")
        for sense in ("rise", "fall"):
            script += f"set_clock_transition -{sense} {pin[sense + '_slew']/1000} [get_clocks {name}]\n"
    script += "set_clock_uncertainty 0.020 [all_clocks]\n"
    # A minimum input delay relative to the next root edge checks the
    # first permissible change after this window, including a spacer.
    def apply(port, interval):
        a, b = interval
        return (f"set_input_delay -clock clk -max {a/1000} [get_ports {{{port}}}]\n"
                f"set_input_delay -clock clk -min {b/1000 - 40} [get_ports {{{port}}}]\n")

    primary = launch(edge, "execute_launch", timing["send"], 57)
    result = launch(edge, "writeback_launch", timing["return_word"], 7)
    script += apply("execute_one*", primary)
    script += apply("writeback_one*", result)
    script += apply("imem_rdata*", timing["imem"])
    script += apply("stall imem_valid", timing.get("control", timing["imem"]))
    cases = {}

    def check(name, source, dest, senses=("max", "min")):
        nonlocal script
        cases[name] = senses
        for sense in senses:
            script += (f"report_checks -from {source} -to {pins(banks[dest], 'D')} "
                       f"-path_delay {sense} {FIELDS} > {name}_{sense}.rpt\n")

    check("instruction", "[get_ports imem_rdata*]", "commit_insn")
    check("arm", "[get_ports {imem_valid stall}]", "armed")
    check("receive", "[get_ports execute_one*]", "effects")
    check("commit", "[get_ports writeback_one*]", "commit_data")
    check("row", pins(banks["commit_data"], "GATE"), "execute_regs")
    check("feedback", pins(banks["execute_pc"], "CLK"), "execute_pc")
    check("target", pins(banks["effects"], "GATE"), "execute_pc")
    check("grant", pins(banks["accepted"], "GATE"), "execute_pc")
    script += apply("stall dmem_ready", timing["ready"])
    check("decision", "[get_ports {stall dmem_ready}]", "accepted")
    script += "report_check_types -min_pulse_width -digits 6 > pulse.rpt\n"
    invoke(out, script)
    checks = {}
    for key, senses in cases.items():
        paths = {}
        for sense in senses:
            report = (out / f"{key}_{sense}.rpt").read_text()
            slack = re.search(r"([-.\d]+) +slack \(", report)
            if not slack:
                raise ValueError(f"missing {key} {sense} check")
            margin = float(slack[1])
            if key == "row" and sense == "max":
                # STA spends available borrow first and reports zero slack
                # when a path crosses the opening edge but meets close.
                budget = re.search(r"max time borrow +([-.\d]+)", report)
                used = re.search(r"actual time borrow +([-.\d]+)", report)
                margin += float(budget[1]) - float(used[1])
            paths["setup" if sense == "max" else "hold"] = math.floor(1000 * margin)
        checks[key] = paths
    pulse = re.search(r"(\S+)\s+\((high|low)\)\s+[.\d]+\s+[.\d]+\s+([-.\d]+)",
                      (out / "pulse.rpt").read_text())
    # External memory response must settle before the writeback launch
    # pin and remain valid while the transmitter is active.
    start, width = timing["return_word"]
    settle, change = timing["response"]
    response = dict(before=math.floor(start + edge["writeback_launch"]["rise"] - settle - edge["response"]["max"]),
                    after=math.floor(change + edge["response"]["min"] - start - width - edge["writeback_launch"]["fall"]))
    return dict(inputs=timing, primary_ps=primary, return_ps=result, gates_ps=windows, slack_ps=checks,
                response_window_margin_ps=response, fetch_budget_ps=math.floor(timing["imem"][0] - edge["fetch"]["max"]),
                pulse_pin=pulse[1], pulse_margin_ps=math.floor(1000 * float(pulse[3])))
