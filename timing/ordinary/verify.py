"""Check the sweep winners against the arithmetic paths in the complete conventional CPU."""

import argparse
import json
from pathlib import Path
import re

from explore import CHECKS, CORNERS, HERE, PARTITIONS, ROOT, SELECTED, digest, generate


def require(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", type=Path, help="also compare the two arithmetic netlists from standard.py")
    parser.add_argument("--run", type=Path, help="also compare a new explore.py run")
    args = parser.parse_args()
    archive = json.loads((HERE / "summary.json").read_text())
    cpu = json.loads((HERE.parent / "control/tuned.json").read_text())
    for path, sha in archive["sources"].items():
        require(sha == digest(ROOT / path), f"source changed: {path}")
    for key in ("libraries", "yosys", "sta"):
        require(cpu[key] == archive[key], f"CPU uses different {key}")
    if args.cpu:
        run = json.loads((args.cpu / "summary.json").read_text())
        require(run["core"] == cpu["core"], "CPU map differs")
    if args.run:
        fresh = json.loads((args.run / "summary.json").read_text())
        for key, value in archive.items():
            if key in SELECTED and "sweep_tt" not in fresh[key]:
                value = {k: v for k, v in value.items() if k != "sweep_tt"}
            require(fresh[key] == value, f"rerun differs in {key}")

    for unit, (source, widths) in SELECTED.items():
        result = archive[unit]
        require(source.read_text() == generate(unit, widths, True), f"{unit} partition changed")
        require(cpu["sources"][str(source.relative_to(ROOT))] == digest(source), "CPU RTL differs")
        area = "scalar_um2" if unit == "scalar" else "ctrl_um2"
        require(result["area_um2"] == cpu["core"][area], f"{unit} cell area differs")
        if args.cpu:
            require(digest(args.cpu / f"{unit}.v") == result["mapped_sha256"], f"{unit} map differs")

        sweep = result["sweep_tt"]
        expected = {family + "-" + "-".join(map(str, w)) for w in PARTITIONS
                    for family in ("parallel", "invert")}
        require(set(sweep) == expected, f"{unit} incomplete sweep")
        winner = sweep["parallel-" + "-".join(map(str, widths))]
        require(winner["setup_ps"] == min(v["setup_ps"] for v in sweep.values()), "slower selection")
        tt = result["corners"][CORNERS[0]]
        require(winner == dict(setup_ps=tt["setup_ps"], hold_ps=tt["hold_ps"],
                               peak_slew_ps=tt["peak_slew_ps"], area_um2=result["area_um2"],
                               mapped_sha256=result["mapped_sha256"]), f"{unit} sweep mismatch")
        buses = ("macro_tx", "capture") if unit == "scalar" else ("ctrl_tx", "ctrl_rx")
        for corner in CORNERS:
            row = result["corners"][corner]
            match = cpu["core"]["corners"][corner]["paths"][unit]
            require(all(row[k] == match[k] for k in ("setup_ps", "hold_ps")),
                    f"{unit} timing differs at {corner}")
            for key, bus in zip(("start", "end"), buses):
                bit = re.fullmatch(r"[lc](\d+)/[QD]", row[key])
                require(bit and match[key] == f"{bus}[{bit[1]}]", f"{unit} critical pin differs")
            require(row["hold_ps"] >= 0 and row["peak_slew_ps"] > 0, "hold or slew check failed")
            require(not any(row["violations"][k] for k in CHECKS if k != "min_pulse_width"),
                    f"{unit} electrical violation at {corner}")
            require((row["pulse_margin_ps"] < 0) == (row["violations"]["min_pulse_width"] > 0)
                    == (corner == CORNERS[2]), f"{unit} clock pulse check changed")
        print(f"{unit} matches all three CPU corners, best TT setup {winner['setup_ps']} ps")


if __name__ == "__main__":
    main()
