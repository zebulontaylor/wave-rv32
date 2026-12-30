"""Insert conventional scalar arithmetic into the fixed target and logic map."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import tempfile

from map import CHECKS, CORNERS, HERE, ROOT, digest, groups, run


def component(out, lib, rtl, module, name):
    (out / f"{name}.ys").write_text(f"""read_verilog -sv "{rtl}"
synth -top {module} -flatten -noabc
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{lib}" -constr abc.constr
clean -purge
write_verilog -noattr -noexpr {name}.v
read_liberty -lib -ignore_miss_func "{lib}"
check -assert
tee -o {name}.json stat -json -liberty "{lib}"
""")
    run(["yosys", "-s", f"{name}.ys"], out, f"{name}.log")
    stats = json.loads((out / f"{name}.json").read_text())["design"]
    if stats.get("sequential_area", 0) != 0:
        raise ValueError("arithmetic comparison must be combinational")
    return stats["area"]


def complete_map(src, out, lib, rtl, module, target):
    core = json.loads((src / "summary.json").read_text())["core"]
    expected = json.loads((HERE / "fast-fixed.json").read_text())["core"]
    if digest(src / "mapped.v") != expected["mapped_sha256"] or core != expected:
        raise ValueError("expected the archived fast.py --fixed map")
    (out / "abc.constr").write_bytes((src / "abc.constr").read_bytes())
    core["scalar_um2"] = component(out, lib, rtl, module, "scalar")
    core["area_um2"] += core["scalar_um2"]
    text = (src / "mapped.v").read_text()
    if target:
        old = core["ctrl_um2"]
        core["ctrl_um2"] = component(out, lib, target, "conventional_target", "target")
        core["area_um2"] += core["ctrl_um2"] - old
        text, count = re.subn(r"module conventional_target\(.*?endmodule",
                              lambda _: (out / "target.v").read_text(), text, flags=re.S)
        if count != 1:
            raise ValueError("missing unique conventional target")
    for pattern, replacement in [
        ("module rv32_surf_core", "module standard_cpu"),
        (r",\s*macro_stored\s*,\s*macro_tx\s*\);", ");"),
        (r"  input \[31:0\] macro_stored;\n", ""),
        (r"  output \[64:0\] macro_tx;\n", ""),
        (r"endmodule\s*$", f"  {module} scalar_unit (.tx(macro_tx), .stored(macro_stored));\nendmodule\n"),
    ]:
        text, count = re.subn(pattern, replacement, text)
        if count != 1:
            raise ValueError(f"expected one match for {pattern}")
    (out / "mapped.v").write_text((out / "scalar.v").read_text() + "\n" + text)
    core["fixed_sha256"] = core["mapped_sha256"]
    core["mapped_sha256"] = digest(out / "mapped.v")
    design = json.loads((src / "mapped.json").read_text())["modules"]["rv32_surf_core"]
    names, roles = groups.write(out, design, True, True)
    if roles != core["storage"]:
        raise ValueError("storage changed")
    return names, core


def measure(path, lib, names):
    path.mkdir()
    log = run(["sta", "-threads", "1", "-no_init", "-exit", str(HERE / "standard.tcl")],
              path, "sta.log", TOP="standard_cpu", LIB=str(lib), PERIOD_PS="4600", HIGH_PS="380")
    if re.search(r"^(Error|Warning):", log, re.M):
        raise ValueError(f"OpenSTA diagnostics in {path}")
    paths = {}
    for line in log.splitlines():
        if not line.startswith("PATH "):
            continue
        _, key, setup, hold, start, end = line.split()
        paths[key] = dict(setup_ps=int(setup), hold_ps=int(hold),
                          start=names.get(start.split("/")[0], start),
                          end=names.get(end.split("/")[0], end))
    if len(paths) != 18:
        raise ValueError(f"incomplete path groups in {path}")
    violations = {key: (path / f"{key}.rpt").read_text().count("(VIOLATED)") for key in CHECKS}
    pulse = re.search(r"\((high|low)\)\s+([.\d]+)\s+([.\d]+)\s+([-\d.]+)",
                      (path / "margins.rpt").read_text())
    budgets = {bus: 4600 - sum(paths[p]["setup_ps"] for p in parts) for bus, parts in
               [("imem", ("fetch", "instruction")), ("dmem", ("request", "response")),
                ("store", ("store",))]}
    print(path.name, {k: paths[k]["setup_ps"] for k in
          ("registers", "scalar", "target", "operations", "decode", "ctrl_launch")}, flush=True)
    return dict(paths=paths, violations=violations, memory_budget_ps=budgets,
                register_slack_ps=4600 - paths["registers"]["setup_ps"],
                worst_pulse=pulse[1], pulse_margin_ps=math.floor(1000 * float(pulse[4])))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="output directory of fast.py --fixed")
    parser.add_argument("--rtl", type=Path, default=ROOT / "timing/retimed/carry_select.sv")
    parser.add_argument("--module", default="carry_select")
    parser.add_argument("--target", type=Path, help="alternate conventional_target RTL")
    parser.add_argument("--tt", action="store_true", help="screen an alternative at TT only")
    args = parser.parse_args()
    src = args.directory.resolve()
    out = Path(tempfile.mkdtemp(prefix="standard.", dir=src.parent))
    print(out, flush=True)
    libs = [Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{c}.lib"
            for c in (CORNERS[:1] if args.tt else CORNERS)]
    rtl = args.rtl.resolve()
    sources = [Path(__file__), HERE / "standard.tcl", HERE / "groups.py",
               HERE.parent / "surf/paths.tcl", HERE.parent / "surf/screen.py", HERE / "map.py", rtl]
    target = args.target.resolve() if args.target else None
    if target:
        sources.append(target)
    result = dict(settings=dict(period_ps=4600, high_ps=380, scalar=args.module, tuned_target=bool(target)),
                  sources={os.path.relpath(p, ROOT): digest(p) for p in sources},
                  libraries={p.name: digest(p) for p in libs},
                  yosys=run(["yosys", "-V"], out, "yosys.version").strip(),
                  sta=run(["sta", "-version"], out, "sta.version").strip())
    names, core = complete_map(src, out, libs[0], rtl, args.module, target)
    core["corners"] = {corner: measure(out / corner, lib, names)
                       for corner, lib in zip(CORNERS, libs)}
    result["core"] = core
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
