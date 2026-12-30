"""Map the target calculator and optionally the complete RV32 execution logic."""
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
import groups
from screen import CHECKS, CORNERS, digest, run


SETTINGS = dict(period_ps=6200, high_ps=380, capture_ps=215, advance_ps=255)


def synthesize(path, lib, ops, rtl):
    files = " ".join(f'"{ROOT / name}"' for name in rtl)
    top = "rv32_surf_ops" if ops else "rv32_surf_control"
    cut = " t:rv32_logic_region" if ops else ""
    extra = """rename operations.region.tx logic_tx
rename operations.region.stored logic_stored""" if ops else ""
    (path / "abc.constr").write_text("set_driving_cell sky130_fd_sc_hd__buf_2\nset_load 0\n")
    (path / "map.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{lib}"
read_verilog -D DRIVE_LAUNCH -sv {files}
hierarchy -check -top {top}
proc
flatten
select -assert-count 2 t:rv32_surf_region
expose -evert t:rv32_surf_region{cut}
rename -top rv32_surf_core
cd rv32_surf_core
rename arithmetic.region.tx macro_tx
rename arithmetic.region.stored macro_stored
rename control.adder.region.tx ctrl_tx
rename control.adder.region.stored ctrl_stored
{extra}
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
    return design, dict(area_um2=stats["area"], sequential_um2=stats["sequential_area"],
                        controller_sha256=digest(path / "mapped.v"))


def pin_bounds(file, width):
    with file.open() as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    if len({row["pin"] for row in rows}) != width:
        raise ValueError(f"missing data pins in {file}")
    return dict(earliest=math.floor(1000 * min(float(r["arrival_min_ns"]) for r in rows)),
                latest=math.ceil(1000 * max(float(r["arrival_max_ns"]) for r in rows)),
                slew_min=math.floor(1000 * min(float(r["slew_min_ns"]) for r in rows)),
                slew_max=math.ceil(1000 * max(float(r["slew_max_ns"]) for r in rows)))


def measure(path, lib, names, fixed, ops):
    path.mkdir()
    log = run(["sta", "-threads", "1", "-no_init", "-exit", str(HERE / "paths.tcl")],
              path, "sta.log", TOP="rv32_surf_core", LIB=str(lib), DRIVE="1", CONVENTIONAL=str(int(fixed)), OPS=str(int(ops)),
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
    if len(groups) != (34 if ops else 29):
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
    pins = {}
    if not fixed:
        pins["target_d_ps"] = pin_bounds(path / "control.tsv", 65)
        if ops:
            pins["logic_d_ps"] = pin_bounds(path / "logic.tsv", 69)
    return dict(paths=groups, violations=violations, memory_budget_ps=budgets,
                register_slack_ps=period - groups["registers"]["setup_ps"],
                worst_pulse=pulse[1], pulse_margin_ps=math.floor(1000 * float(pulse[4])),
                launch_d_ps=pin_bounds(path / "launch.tsv", 65),
                **pins)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ops", action="store_true", help="map the wider execution variant")
    parser.add_argument("--fixed", action="store_true", help="insert conventional target and logic gates")
    args = parser.parse_args()
    libs = [Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{c}.lib" for c in CORNERS]
    build = ROOT / "build" / "timing"
    build.mkdir(parents=True, exist_ok=True)
    variant = ("ops" if args.ops else "target") + ("-fixed" if args.fixed else "")
    out = Path(tempfile.mkdtemp(prefix=f"{variant}.", dir=build))
    print(out, flush=True)
    rtl = ["timing/surf/boundary.sv", "surfing/control/rv32_surf_target.sv"]
    scripts = ["timing/control/map.py", "timing/control/groups.py", "timing/control/paths.tcl",
               "timing/surf/screen.py", "timing/surf/paths.tcl", "surfing/control/core.py"]
    if args.ops:
        scripts.extend(["surfing/ops/core.py", "surfing/ops/execute.svh"])
        rtl.extend(["timing/control/boundary.sv", "rtl/rv32_surf_ops.sv"])
    else:
        rtl.append("rtl/rv32_surf_control.sv")
    if args.fixed:
        scripts.extend(["timing/control/insert.py", "timing/retimed/carry_select.sv"])
        if args.ops:
            scripts.append("surfing/ops/reference.sv")
    for step in (["control", "ops"] if args.ops else ["control"]):
        run([sys.executable, "-B", str(ROOT / f"surfing/{step}/core.py")], out, f"{step}.log")
    result = dict(settings=SETTINGS, libraries={p.name: digest(p) for p in libs},
                  sources={p: digest(ROOT / p) for p in rtl + scripts},
                  yosys=run(["yosys", "-V"], out, "yosys.version").strip(),
                  sta=run(["sta", "-version"], out, "sta.version").strip())
    design, core = synthesize(out, libs[0], args.ops, rtl)
    names, roles = groups.write(out, design, args.fixed, args.ops)
    core.update(flops=sum(roles.values()), storage=roles)
    if args.fixed:
        insert(out, ROOT, libs[0], core, run, digest, args.ops)
    print(f"{variant} flops={core['flops']} area={core['area_um2']:.2f} um^2", flush=True)
    core["corners"] = {corner: measure(out / corner, lib, names, args.fixed, args.ops)
                       for corner, lib in zip(CORNERS, libs)}
    result["core"] = core
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
