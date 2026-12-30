"""Rebuild or verify the execution models used by a control regression."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def build(project, check):
    timed = project.endswith("-pulses")
    out = Path("build/rv32_surf")
    flags = ["--check"] if check else []

    def run(script, *args):
        subprocess.run([sys.executable, "-B", script, *args], check=True)

    if project.startswith("wave-rv32-state"):
        run("surfing/state_cut/compile.py", "--out", out / "state", *flags)
        return
    if project.startswith("wave-rv32-burst"):
        generator = "surfing/control_burst/generate.py"
        if timed:
            model = out / "rv32_surf_burst_pulses.sv"
            with TemporaryDirectory() as tmp:
                artifact = Path(tmp) / model.name if check else model
                run(generator, "--pulses", artifact)
                if check and artifact.read_bytes() != model.read_bytes():
                    raise ValueError("stale pulse model")
        else:
            run(generator)
        return
    if timed:
        run("surfing/exec/pulses.py", "--variant", "target_clock", *flags)
    if project.startswith(("wave-rv32-ops", "wave-rv32-fast")):
        recipe = json.loads(Path("surfing/exec/profiles/target_clock.json").read_text())
        period = recipe["single_clock"][0]
        profile = Path("../wave-eda/surfing/transfer/backannotate") / f"logic{period}_profile.json"
        run("surfing/cones/emit.py", "surfing/ops/logic.sv", "--mapper", "generic",
            "--scheduler", "relay", "--duplicate", "--out", out / "cones", "--profile", profile, *flags)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    build(args.project, args.check)
