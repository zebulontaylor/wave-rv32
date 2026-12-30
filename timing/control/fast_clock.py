"""Retest the archived fast controller at 4,600 ps without changing its cells."""
import argparse
import json
import os
from pathlib import Path
import tempfile

from map import CORNERS, HERE, SETTINGS, digest, groups, measure


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="fast.py mapping output")
    args = parser.parse_args()
    path = args.directory.resolve()
    reference = json.loads((HERE / "fast.json").read_text())
    if reference["core"]["controller_sha256"] != digest(path / "mapped.v"):
        parser.error("expected a matching fast map")
    lib = Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{CORNERS[0]}.lib"
    if digest(lib) != reference["libraries"][lib.name]:
        parser.error("different TT library")
    out = Path(tempfile.mkdtemp(prefix="fast-clock.", dir=path.parent))
    print(out, flush=True)
    (out / "mapped.v").symlink_to(path / "mapped.v")
    design = json.loads((path / "mapped.json").read_text())["modules"]["rv32_surf_core"]
    names, roles = groups.write(out, design, False, True)
    if roles != reference["core"]["storage"]:
        raise ValueError("register banks changed")
    SETTINGS["period_ps"] = 4600
    result = dict(tt=measure(out / CORNERS[0], lib, names, False, True))
    result.update(settings=SETTINGS, script_sha256=digest(Path(__file__)),
                  map_sha256=digest(path / "mapped.v"))
    print(result["tt"]["register_slack_ps"], "ps register slack")
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
