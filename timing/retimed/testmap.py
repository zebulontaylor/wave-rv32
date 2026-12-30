"""Time retimed read ports with a registered pulse macro or synchronous adder."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "surf"))
from screen import CHECKS, CORNERS, digest, register_groups, run


RTL = "rtl/rv32_surf_retimed.sv"
BOUNDARY = "timing/surf/boundary.sv"
ADDER = "timing/retimed/registered.sv"


def map_core(path, conventional, latency, lib):
    top = "rv32_surf_retimed" if conventional else "rv32_surf_core"
    bound = ADDER if conventional else BOUNDARY
    cut = "rename -top rv32_surf_retimed" if conventional else """select -assert-count 1 t:rv32_surf_region
expose -evert t:rv32_surf_region
rename -top rv32_surf_core
cd rv32_surf_core
rename arithmetic.region.tx macro_tx
rename arithmetic.region.stored macro_stored
cd .."""
    (path / "abc.constr").write_text("set_driving_cell sky130_fd_sc_hd__buf_2\nset_load 0\n")
    (path / "map.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{lib}"
read_verilog -D DRIVE_LAUNCH -sv "{ROOT / bound}" "{ROOT / RTL}"
chparam -set LATENCY {latency} rv32_surf_retimed
hierarchy -check -top rv32_surf_retimed
proc
flatten
{cut}
synth -top {top} -flatten -noabc
dfflibmap -dont_use sky130_fd_sc_hd__edf* -liberty "{lib}"
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{lib}" -constr abc.constr
clean -purge
rename -enumerate
write_verilog -noattr -noexpr mapped.v
check -assert
tee -o stats.json stat -json -liberty "{lib}"
write_json mapped.json
""")
    run(["yosys", "-s", "map.ys"], path, "yosys.log")
    stats = json.loads((path / "stats.json").read_text())["design"]
    cells = stats["num_cells_by_type"]
    if any("__edf" in cell for cell in cells):
        raise ValueError("Unexpected enabled flop")
    design = json.loads((path / "mapped.json").read_text())["modules"][top]
    nets = design["netnames"]
    if conventional:
        # Present the same groups to the shared Q-pin tracer.
        nets["macro_tx"] = nets["arithmetic.tx"]
        d = {cell["connections"]["Q"][0]: cell["connections"]["D"][0]
             for cell in design["cells"].values() if "Q" in cell["connections"]}
        nets["macro_stored"] = dict(bits=[d[b] for b in nets["arithmetic.captured"]["bits"]])
    else:
        for key, name, count in [("drive", "buf_12", 65), ("isolate", "buf_2", 32)]:
            buffers = [c["type"] for n, c in design["cells"].items()
                       if n.startswith(f"arithmetic.{key}[")]
            if buffers != [f"sky130_fd_sc_hd__{name}"] * count:
                raise ValueError(f"Missing {key} buffers")

    names, flops = register_groups(path, design, True, latency)
    snaps = [c for c, name in names.items() if re.fullmatch(r"src_[ab]\.snapshot\[\d+\]", name)]
    if len(snaps) != 64:
        raise ValueError("Expected two 32-bit operand snapshots")
    with (path / "groups.tcl").open("a") as f:
        for what, pin in [("source", "CLK"), ("sink", "D")]:
            pins = " ".join(f"{c}/{pin}" for c in snaps)
            print(f"set {what}(snapshot) [get_pins {{{pins}}}]", file=f)
        print("set source(array) $source(rf)", file=f)
        print("set source(rf) $source(snapshot)", file=f)
    inputs = {k: digest(ROOT / k) for k in [RTL, bound]}
    inputs["mapped.v"] = digest(path / "mapped.v")
    return top, names, dict(inputs=inputs, flops=flops, area_um2=stats["area"],
                            sequential_um2=stats["sequential_area"])


def measure(path, top, names, lib, settings):
    path.mkdir()
    log = run(["sta", "-threads", "1", "-no_init", "-exit", str(HERE / "paths.tcl")],
              path, "sta.log", TOP=top, LIB=str(lib), DRIVE="1",
              **{k.upper(): str(v) for k, v in settings.items() if k.endswith("_ps")})
    if re.search(r"^(Error|Warning):", log, re.M):
        raise ValueError(f"OpenSTA diagnostics in {path / 'sta.log'}")
    groups = {}
    for line in log.splitlines():
        if not line.startswith("PATH "):
            continue
        _, key, cost, hold, start, end = line.split()
        key = "snapshot_launch" if key == "rf_launch" else key
        groups[key] = dict(setup_ps=int(cost), hold_ps=int(hold),
                           start=names.get(start.split("/")[0], start),
                           end=names.get(end.split("/")[0], end))
    if len(groups) != (20 if settings["conventional"] else 21):
        raise ValueError(f"Path coverage incomplete in {path}")
    violations = {key: (path / f"{key}.rpt").read_text().count("(VIOLATED)") for key in CHECKS}
    period = settings["period_ps"]
    budgets = {}
    for kind, legs in [("imem", ["fetch", "instruction"]), ("dmem", ["request", "response"]),
                       ("store", ["store"])]:
        budgets[kind] = period - sum(groups[g]["setup_ps"] for g in legs)
    pulse = re.search(r"\((high|low)\)\s+([.\d]+)\s+([.\d]+)\s+([-\d.]+)",
                      (path / "margins.rpt").read_text())
    extra = dict(worst_pulse=pulse[1], pulse_margin_ps=math.floor(1000 * float(pulse[4])))
    if not settings["conventional"]:
        with (path / "launch.tsv").open() as f:
            pins = list(csv.DictReader(f, delimiter="\t"))
        if len({row["pin"] for row in pins}) != 65:
            raise ValueError("Missing launch bits")
        extra["launch_d_ps"] = dict(
            earliest=math.floor(1000 * min(float(row["arrival_min_ns"]) for row in pins)),
            latest=math.ceil(1000 * max(float(row["arrival_max_ns"]) for row in pins)),
            slew_min=math.floor(1000 * min(float(row["slew_min_ns"]) for row in pins)),
            slew_max=math.ceil(1000 * max(float(row["slew_max_ns"]) for row in pins)))
    print(f"  {lib.stem.split('__')[1]} setup={groups['registers']['setup_ps']} ps "
          f"hold={groups['registers']['hold_ps']} ps violations={sum(violations.values())}", flush=True)
    return dict(paths=groups, violations=violations, memory_budget_ps=budgets,
                register_slack_ps=period - groups["registers"]["setup_ps"], **extra)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=("l1", "l3", "conventional"))
    args = parser.parse_args()
    conventional = args.variant == "conventional"
    latency = 3 if args.variant == "l3" else 1
    if not os.environ.get("SKY130HD"):
        parser.error("set SKY130HD to the directory containing the three Liberty files")
    libs = [Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{c}.lib" for c in CORNERS]
    build = ROOT / "build" / "timing"
    build.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=f"retimed-{args.variant}.", dir=build))
    print(out, flush=True)
    settings = dict(latency=latency, conventional=conventional,
                    period_ps=6200 if latency == 1 else 760, high_ps=380,
                    capture_ps=0 if conventional else 215, advance_ps=0 if conventional else 255)
    scripts = ["timing/surf/screen.py", "timing/surf/paths.tcl",
               "timing/retimed/testmap.py", "timing/retimed/paths.tcl"]
    result = dict(settings=settings, libraries={p.name: digest(p) for p in libs},
                  scripts={p: digest(ROOT / p) for p in scripts},
                  yosys=run(["yosys", "-V"], out, "yosys.version").strip(),
                  sta=run(["sta", "-version"], out, "sta.version").strip())
    top, names, core = map_core(out, conventional, latency, libs[0])
    print(f"{args.variant} flops={core['flops']} area={core['area_um2']:.2f} um^2", flush=True)
    core["corners"] = {corner: measure(out / corner, top, names, lib, settings)
                       for corner, lib in zip(CORNERS, libs)}
    result["core"] = core
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
