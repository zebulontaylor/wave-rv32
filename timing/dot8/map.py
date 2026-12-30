"""Time the two arithmetic interfaces and the final 11-bit reduction."""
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
from insert import insert
from screen import CHECKS, CORNERS, digest, register_groups, run


RTL = ["timing/surf/boundary.sv", "timing/dot8/boundary.sv", "rtl/rv32_surf_dot8.sv"]
SCRIPTS = ["timing/dot8/map.py", "timing/dot8/paths.tcl",
           "timing/surf/screen.py", "timing/surf/paths.tcl", "surfing/dot8/core.py"]
SETTINGS = dict(period_ps=6200, high_ps=380, capture_ps=215, advance_ps=255)


def synthesize(path, lib, parallel):
    files = " ".join(f'"{ROOT / name}"' for name in RTL)
    (path / "abc.constr").write_text("set_driving_cell sky130_fd_sc_hd__buf_2\nset_load 0\n")
    (path / "map.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{lib}"
read_verilog -D DRIVE_LAUNCH -sv {files}
hierarchy -check -top rv32_surf_dot8
proc
flatten
select -assert-count 1 t:rv32_surf_region
select -assert-count 1 t:rv32_dot_region
expose -evert t:rv32_surf_region t:rv32_dot_region
rename -top rv32_surf_core
cd rv32_surf_core
rename arithmetic.region.tx macro_tx
rename arithmetic.region.stored macro_stored
rename dot.region.word dot_word
rename dot.region.request dot_request
rename dot.region.halves dot_halves
cd ..
synth -top rv32_surf_core -flatten -noabc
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
    design = json.loads((path / "mapped.json").read_text())["modules"]["rv32_surf_core"]
    names, flops = register_groups(path, design, True, 1)
    cells = design["cells"]
    for prefix, kind, count in [("drive", "buf_12", 65), ("isolate", "buf_2", 32)]:
        buf = [c["type"] for n, c in cells.items() if n.startswith(f"arithmetic.{prefix}[")]
        if buf != [f"sky130_fd_sc_hd__{kind}"] * count:
            raise ValueError(f"missing {prefix} drivers")
    q = {c["connections"]["Q"][0]: n for n, c in cells.items() if "Q" in c["connections"]}
    d = {c["connections"]["D"][0]: n for n, c in cells.items() if "Q" in c["connections"]}
    groups = {
        "snapshot": [c for c, name in names.items() if re.fullmatch(r"src_[ab]\.snapshot\[\d+\]", name)],
        "operands": [q[b] for b in design["ports"]["dot_word"]["bits"]],
        "partials": [d[b] for b in design["ports"]["dot_halves"]["bits"]],
    }
    if [len(set(g)) for g in groups.values()] != [64, 64, 20]:
        raise ValueError("incorrect DOT register widths")
    with (path / "groups.tcl").open("a") as f:
        for key, group in groups.items():
            for what, pin in [("source", "CLK"), ("sink", "D")]:
                pins = " ".join(f"{c}/{pin}" for c in group)
                print(f"set {what}({key}) [get_pins {{{pins}}}]", file=f)
        print("set source(array) $source(rf)", file=f)
        print("set source(rf) $source(snapshot)", file=f)
        if not parallel:
            print("set_load 0.006 [get_ports {dot_word* dot_request}]", file=f)
            print("set_input_transition 0.100 [get_ports dot_halves*]", file=f)
            print("set_input_delay -clock clk 0 [get_ports dot_halves*]", file=f)
    return names, dict(flops=flops, area_um2=stats["area"], sequential_um2=stats["sequential_area"],
                       mapped_sha256=digest(path / "mapped.v"))


def pin_bounds(file, width):
    with file.open() as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    if len({row["pin"] for row in rows}) != width:
        raise ValueError(f"missing data pins in {file}")
    return dict(earliest=math.floor(1000 * min(float(r["arrival_min_ns"]) for r in rows)),
                latest=math.ceil(1000 * max(float(r["arrival_max_ns"]) for r in rows)),
                slew_min=math.floor(1000 * min(float(r["slew_min_ns"]) for r in rows)),
                slew_max=math.ceil(1000 * max(float(r["slew_max_ns"]) for r in rows)))


def measure(path, lib, names, parallel):
    path.mkdir()
    log = run(["sta", "-threads", "1", "-no_init", "-exit", str(HERE / "paths.tcl")],
              path, "sta.log", TOP="rv32_surf_core", LIB=str(lib), DRIVE="1", PARALLEL=str(int(parallel)),
              **{key.upper(): str(v) for key, v in SETTINGS.items()})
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
    if len(groups) != (24 if parallel else 27):
        raise ValueError(f"Path coverage incomplete in {path}")
    violations = {key: (path / f"{key}.rpt").read_text().count("(VIOLATED)") for key in CHECKS}
    period = SETTINGS["period_ps"]
    pulse = re.search(r"\((high|low)\)\s+([.\d]+)\s+([.\d]+)\s+([-\d.]+)",
                      (path / "margins.rpt").read_text())
    budgets = {}
    for key, legs in [("imem", ["fetch", "instruction"]), ("dmem", ["request", "response"]),
                      ("store", ["store"])]:
        budgets[key] = period - sum(groups[g]["setup_ps"] for g in legs)
    print(f"  {lib.stem.split('__')[1]} setup={groups['registers']['setup_ps']} ps "
          f"hold={groups['registers']['hold_ps']} ps violations={sum(violations.values())}", flush=True)
    return dict(paths=groups, violations=violations, memory_budget_ps=budgets,
                register_slack_ps=period - groups["registers"]["setup_ps"],
                worst_pulse=pulse[1], pulse_margin_ps=math.floor(1000 * float(pulse[4])),
                launch_d_ps=pin_bounds(path / "launch.tsv", 65),
                operand_d_ps=pin_bounds(path / "operand.tsv", 64))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parallel", action="store_true", help="insert a conventional DOT8 control")
    args = parser.parse_args()
    libs = [Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{c}.lib" for c in CORNERS]
    build = ROOT / "build" / "timing"
    build.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="dot8-parallel." if args.parallel else "dot8.", dir=build))
    print(out, flush=True)
    run([sys.executable, "-B", str(ROOT / "surfing/dot8/core.py")], out, "generated.log")
    extra = ["timing/dot8/insert.py", "timing/dot8/parallel.sv"] if args.parallel else []
    result = dict(settings=SETTINGS, libraries={p.name: digest(p) for p in libs},
                  sources={p: digest(ROOT / p) for p in RTL + SCRIPTS + extra},
                  yosys=run(["yosys", "-V"], out, "yosys.version").strip(),
                  sta=run(["sta", "-version"], out, "sta.version").strip())
    names, core = synthesize(out, libs[0], args.parallel)
    if args.parallel:
        insert(out, HERE / "parallel.sv", libs[0], core, run, digest)
    print(f"DOT8 flops={core['flops']} area={core['area_um2']:.2f} um^2", flush=True)
    core["corners"] = {corner: measure(out / corner, lib, names, args.parallel)
                       for corner, lib in zip(CORNERS, libs)}
    result["core"] = core
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
