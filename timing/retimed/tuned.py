"""Measure the tuned scalar adder in the earlier retimed controller."""
import argparse
import json
import os
import tempfile

from testmap import CORNERS, HERE, ROOT, Path, digest, measure, register_groups, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("retimed", type=Path, help="retimed/insert.py output")
    parser.add_argument("tuned", type=Path, help="control/standard.py output with both adders tuned")
    args = parser.parse_args()
    fixed = json.loads((HERE / "fixed.json").read_text())
    tuned = json.loads((HERE.parent / "control/tuned.json").read_text())
    core = fixed["core"]
    expected = core["inputs"]["mapped.v"]
    if (digest(args.retimed / "mapped.v") != expected or
            digest(args.tuned / "mapped.v") != tuned["core"]["mapped_sha256"]):
        parser.error("expected archived fixed and tuned maps")
    libs = [Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{c}.lib" for c in CORNERS]
    if {p.name: digest(p) for p in libs} != fixed["libraries"]:
        parser.error("Liberty files differ from fixed comparison")
    out = Path(tempfile.mkdtemp(prefix="retimed-tuned.", dir=ROOT / "build/timing"))
    print(out, flush=True)
    net = json.loads((args.retimed / "mapped.json").read_text())["modules"]["rv32_surf_core"]
    names, count = register_groups(out, net, True, 1)
    if count != core["flops"]:
        raise ValueError("different flop count")
    (out / "groups.tcl").write_bytes((args.retimed / "groups.tcl").read_bytes())
    original = (args.retimed / "mapped.v").read_text()
    adder = (args.tuned / "scalar.v").read_text()
    if not (args.tuned / "mapped.v").read_text().startswith(adder) or original.count("  carry_select alu ") != 1:
        raise ValueError("expected exactly one arithmetic module")
    controller = original[original.index("module rv32_surf_retimed("):]
    mapped = out / "mapped.v"
    mapped.write_text(adder + "\n" + controller.replace("  carry_select alu ", "  ordinary_add alu "))
    core["area_um2"] += tuned["core"]["scalar_um2"] - core["adder_um2"]
    core["adder_um2"] = tuned["core"]["scalar_um2"]
    core["inputs"] = {"fixed.v": expected, "tuned.v": tuned["core"]["mapped_sha256"],
                      "mapped.v": digest(mapped), "groups.tcl": digest(out / "groups.tcl")}
    fixed["scripts"]["timing/retimed/tuned.py"] = digest(Path(__file__))
    fixed["sta"] = run(["sta", "-version"], out, "sta.version").strip()
    core["corners"] = {corner: measure(out / corner, "rv32_surf_retimed", names, lib, fixed["settings"])
                       for corner, lib in zip(CORNERS, libs)}
    for c, data in core["corners"].items():
        print(c, data["paths"]["registers"]["setup_ps"], data["paths"]["adder"]["setup_ps"])
    (out / "summary.json").write_text(json.dumps(fixed, indent=2) + "\n")


if __name__ == "__main__":
    main()
