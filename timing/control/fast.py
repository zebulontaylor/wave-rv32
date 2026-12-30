"""Apply the existing three-bank mapping script to the staged memory variant."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

from map import CORNERS, ROOT, SETTINGS, digest, groups, insert, measure, run, synthesize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixed", action="store_true", help="insert conventional target and logic gates")
    args = parser.parse_args()
    libs = [Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{c}.lib" for c in CORNERS]
    build = ROOT / "build" / "timing"
    build.mkdir(parents=True, exist_ok=True)
    variant = "fast-fixed" if args.fixed else "fast"
    out = Path(tempfile.mkdtemp(prefix=f"{variant}.", dir=build))
    print(out, flush=True)
    rtl = ["timing/surf/boundary.sv", "surfing/control/rv32_surf_target.sv", "timing/control/boundary.sv"]
    scripts = ["timing/control/map.py", "timing/control/groups.py", "timing/control/paths.tcl",
               "timing/control/fast.py", "timing/surf/screen.py", "timing/surf/paths.tcl",
               "surfing/ops/fast.py", "rtl/rv32_surf_fast.sv"]
    if args.fixed:
        scripts.extend(["timing/control/insert.py", "timing/retimed/carry_select.sv", "surfing/ops/reference.sv"])
    for stage in ("control/core", "ops/core", "ops/fast"):
        run([sys.executable, "-B", str(ROOT / f"surfing/{stage}.py")], out, stage.replace("/", "-") + ".log")
    result = dict(settings=SETTINGS, libraries={p.name: digest(p) for p in libs},
                  sources={p: digest(ROOT / p) for p in rtl + scripts},
                  yosys=run(["yosys", "-V"], out, "yosys.version").strip(),
                  sta=run(["sta", "-version"], out, "sta.version").strip())
    # Alias only the top module name expected by the common mapping script.
    alias = out / "controller.sv"
    source = (ROOT / "rtl/rv32_surf_fast.sv").read_text()
    alias.write_text(source.replace("module rv32_surf_fast (", "module rv32_surf_ops ("))
    design, core = synthesize(out, libs[0], True, rtl + [alias])
    names, roles = groups.write(out, design, args.fixed, True)
    core.update(flops=sum(roles.values()), storage=roles)
    if args.fixed:
        insert(out, ROOT, libs[0], core, run, digest, True)
    print(f"{variant} flops={core['flops']} area={core['area_um2']:.2f} um^2", flush=True)
    core["corners"] = {corner: measure(out / corner, lib, names, args.fixed, True)
                       for corner, lib in zip(CORNERS, libs)}
    result["core"] = core
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
