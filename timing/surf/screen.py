"""Map the reference core and the controller surrounding a registered pulse region."""

import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CORNERS = ("tt_025C_1v80", "ff_n40C_1v95", "ss_n40C_1v40")
CHECKS = ("max_slew", "max_capacitance", "max_fanout", "min_period", "min_pulse_width")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(command, path, log, **env):
    with (path / log).open("w") as out:
        subprocess.run(command, cwd=path, stdout=out, stderr=subprocess.STDOUT,
                       env={**os.environ, **env}, check=True)
    return (path / log).read_text()


def map_controller(path, top, tt, args):
    surf = top == "rv32_surf_core"
    rtl = ["timing/surf/boundary.sv", "rtl/rv32_surf_core.sv"] if surf else [
        "rtl/sll.sv", "rtl/rv32_core.sv"]
    cut = f"""chparam -set LATENCY {args.latency} rv32_surf_core
hierarchy -check -top rv32_surf_core
proc
flatten
select -assert-count 1 t:rv32_surf_region
expose -evert t:rv32_surf_region
rename -top rv32_surf_core
cd rv32_surf_core
rename arithmetic.region.tx macro_tx
rename arithmetic.region.stored macro_stored
cd ..""" if surf else "chparam -set PIPELINED_SLL 0 rv32_core"
    (path / "abc.constr").write_text("set_driving_cell sky130_fd_sc_hd__buf_2\nset_load 0\n")
    dff = "-dont_use sky130_fd_sc_hd__edf*" if args.plain_dff else ""
    files = " ".join(f'"{ROOT / src}"' for src in rtl)
    lib = f'read_liberty -lib -ignore_miss_func "{tt}"'
    drivers = args.drive and surf
    start = f"{lib}\nread_verilog -D DRIVE_LAUNCH" if drivers else "read_verilog"
    (path / "map.ys").write_text(f"""{start} -sv {files}
{cut}
synth -top {top} -flatten -noabc
dfflibmap {dff} -liberty "{tt}"
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{tt}" -constr abc.constr
clean -purge
rename -enumerate
write_verilog -noattr -noexpr mapped.v
{" " if drivers else lib}
check -assert
tee -o stats.json stat -json -liberty "{tt}"
write_json mapped.json
""")
    run(["yosys", "-s", "map.ys"], path, "yosys.log")
    stats = json.loads((path / "stats.json").read_text())["design"]
    if args.plain_dff and any("__edf" in cell for cell in stats["num_cells_by_type"]):
        raise ValueError("Unexpected enabled flop in plain-DFF map")
    design = json.loads((path / "mapped.json").read_text())["modules"][top]
    if drivers:
        instances = [v for k, v in design["cells"].items() if k.startswith("arithmetic.drive[")]
        if len(instances) != 65 or any(v["type"] != "sky130_fd_sc_hd__buf_12" for v in instances):
            raise ValueError("Launch drivers missing from mapped design")
        buffers = [v for k, v in design["cells"].items() if k.startswith("arithmetic.isolate[")]
        if len(buffers) != 32 or any(v["type"] != "sky130_fd_sc_hd__buf_2" for v in buffers):
            raise ValueError("Capture buffers missing from mapped design")
    names, flops = register_groups(path, design, surf, args.latency)
    inputs = {name: digest(ROOT / name) for name in rtl}
    inputs["mapped.v"] = digest(path / "mapped.v")
    return names, dict(inputs=inputs, flops=flops, area_um2=stats["area"],
                       sequential_um2=stats["sequential_area"])


def register_groups(path, design, surf, latency):
    # Trace actual mapped Q bits. Instance numbers change when ABC remaps.
    nets = design["netnames"]
    names = {}
    for name, net in nets.items():
        if not name.startswith("_"):
            for i, bit in enumerate(net["bits"]):
                names[bit] = f"{name}[{i}]" if len(net["bits"]) > 1 else name
    q = {}
    instances = {}
    for name, cell in design["cells"].items():
        ports = cell["connections"]
        if "Q" in ports:
            bit, = ports["Q"]
            if bit in q or "CLK" not in ports or "D" not in ports:
                raise ValueError(f"Unexpected sequential cell {name}")
            q[bit] = name
            instances[name] = names.get(bit, name)
    groups = {
        "pc": nets["imem_addr"]["bits"],
        "wb": [b for k, v in nets.items() if k.startswith("commit_") for b in v["bits"]],
    }
    if surf:
        groups["launch"] = nets["macro_tx"]["bits"]
        data_pins = {design["cells"][cell]["connections"]["D"][0]: bit for bit, cell in q.items()}
        groups["capture"] = [data_pins[b] for b in nets["macro_stored"]["bits"]]
        groups["upper"] = groups["capture"][2:]
        groups["rf"] = [b for k, v in nets.items() if k.startswith("regs[") for b in v["bits"]]
        tags = [v["bits"] for k, v in nets.items() if re.fullmatch(r"bypass\[\d+\]\.slot", k)]
        groups["tags"] = [b for slot in tags for b in slot]
        groups["first"] = nets["bypass[0].slot"]["bits"]
        expected = {"launch": 65, "capture": 32, "rf": 1024, "tags": (latency + 1) * 106, "first": 106}
        for name, count in expected.items():
            if len(set(groups[name])) != count:
                raise ValueError(f"Unexpected {name} width")
        for i, bit in enumerate(groups["capture"]):
            instances[q[bit]] = f"capture_q[{i}]"
    with (path / "groups.tcl").open("w") as out:
        print(f"set flops {len(q)}", file=out)
        for key, bits in groups.items():
            if not bits:
                raise ValueError(f"Missing {key} group")
            for label, pin in [("source", "CLK"), ("sink", "D"), ("result", "Q")]:
                pins = " ".join(f"{q[b]}/{pin}" for b in bits)
                print(f"set {label}({key}) [get_pins {{{pins}}}]", file=out)
    return instances, len(q)


def measure(path, top, names, lib, args):
    path.mkdir()
    log = run(["sta", "-no_init", "-exit", str(HERE / "paths.tcl")], path, "sta.log",
              TOP=top, LIB=str(lib), DRIVE=str(int(args.drive)), CAPTURE_PS=str(args.capture_ps),
              ADVANCE_PS=str(args.advance_ps), PERIOD_PS=str(args.period_ps), HIGH_PS=str(args.high_ps))
    if re.search(r"^(Error|Warning):", log, re.M):
        raise ValueError(f"OpenSTA diagnostics in {path / 'sta.log'}")
    groups = {}
    for line in log.splitlines():
        if line.startswith("PATH "):
            _, key, cost, hold, start, end = line.split()
            groups[key] = dict(setup_ps=int(cost), hold_ps=int(hold),
                               start=names.get(start.split("/")[0], start),
                               end=names.get(end.split("/")[0], end))
    if len(groups) != (20 if top == "rv32_surf_core" else 9):
        raise ValueError("Path coverage incomplete")
    violations = {key: (path / f"{key}.rpt").read_text().count("(VIOLATED)") for key in CHECKS}
    budgets = {}
    for kind, start, end in [("imem", "fetch", "instruction"), ("dmem", "request", "response")]:
        budgets[kind] = args.period_ps - sum(
            groups[g]["setup_ps"] for g in (start, end))
    # The narrow-high experiment can be pulse-limited even with positive setup slack.
    margins = (path / "margins.rpt").read_text()
    pulse = re.search(r"\((high|low)\)\s+([.\d]+)\s+([.\d]+)\s+([-\d.]+)", margins)
    if not pulse:
        raise ValueError(f"Missing clock pulse limit in {path}")
    extra = dict(worst_pulse=pulse[1], pulse_margin_ps=math.floor(1000 * float(pulse[4])))
    if top == "rv32_surf_core":
        with (path / "launch.tsv").open() as f:
            pins = list(csv.DictReader(f, delimiter="\t"))
        if len({row["pin"] for row in pins}) != 65:
            raise ValueError("Need arrival and slew for all launch bits")
        extra["launch_d_ps"] = dict(
            earliest=math.floor(1000 * min(float(row["arrival_min_ns"]) for row in pins)),
            latest=math.ceil(1000 * max(float(row["arrival_max_ns"]) for row in pins)),
            slew_min=math.floor(1000 * min(float(row["slew_min_ns"]) for row in pins)),
            slew_max=math.ceil(1000 * max(float(row["slew_max_ns"]) for row in pins)))
        # Remove capture-clock latency, clock-to-Q and launch advance to estimate
        # the downstream path from an already valid, correctly driven result.
        text = (path / "data_feedback.rpt").read_text().split("Path Type: max")[-1]
        start = re.search(r"([-\d.]+)\s+[v^]\s+\S+/Q\s+\(", text)
        if not start:
            raise ValueError(f"Missing starting Q in {path}")
        extra["data_after_q_ps"] = (groups["data_feedback"]["setup_ps"] - args.advance_ps
                                    - math.ceil(1000 * float(start[1])))
    print(f"  {lib.stem.split('__')[1]} setup={groups['registers']['setup_ps']} ps "
          f"hold={groups['registers']['hold_ps']} ps violations={sum(violations.values())}")
    return dict(paths=groups, violations=violations, memory_budget_ps=budgets,
                register_slack_ps=args.period_ps - groups["registers"]["setup_ps"], **extra)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-ps", type=int, default=200, help="extra capture clock latency")
    parser.add_argument("--plain-dff", action="store_true",
                        help="let ABC see enable logic by expanding it into D feedback")
    parser.add_argument("--drive", action="store_true", help="buffer the launch and capture pins")
    parser.add_argument("--advance-ps", type=int, default=0, help="advance the launch bank")
    parser.add_argument("--latency", type=int, default=3)
    parser.add_argument("--period-ps", type=int, default=10000)
    parser.add_argument("--high-ps", type=int)
    args = parser.parse_args()
    if args.high_ps is None:
        args.high_ps = args.period_ps // 2
    if not 0 <= args.capture_ps < args.period_ps or not 0 <= args.advance_ps < args.period_ps:
        parser.error("model capture and launch offsets inside one cycle")
    if args.latency < 1 or not 0 < args.high_ps < args.period_ps:
        parser.error("need LATENCY >= 1 and 0 < high < period")
    if not os.environ.get("SKY130HD"):
        parser.error("set SKY130HD to the directory containing the three Liberty files")
    libs = [Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{c}.lib" for c in CORNERS]
    build = ROOT / "build" / "timing"
    build.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="controller.", dir=build))
    print(out, flush=True)
    result = dict(settings=vars(args),
                  libraries={p.name: digest(p) for p in libs},
                  scripts={p.name: digest(p) for p in [Path(__file__), HERE / "paths.tcl"]},
                  yosys=run(["yosys", "-V"], out, "yosys.version").strip(),
                  sta=run(["sta", "-version"], out, "sta.version").strip())
    for top in ("rv32_core", "rv32_surf_core"):
        path = out / top
        path.mkdir()
        names, core = map_controller(path, top, libs[0], args)
        print(f"{top} flops={core['flops']} cell area={core['area_um2']:.2f} um^2")
        core["corners"] = {corner: measure(path / corner, top, names, lib, args)
                           for corner, lib in zip(CORNERS, libs)}
        result[top] = core
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
