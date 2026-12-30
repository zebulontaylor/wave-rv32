"""Regenerate the RF write-strobe measurements or check the preserved results."""

import argparse
from pathlib import Path
import json
import subprocess
import tempfile

from bench import CORNERS, HERE, PHYSICAL, hd, library, stage
from cases import COMMON, TYPICAL, simulate
from measure import GUARD, analyze


def sources():
    names = [HERE / name for name in ("bench.py", "cases.py", "check.py", "measure.py",
                                      "replay.py", "tt.tsv")]
    names.extend(PHYSICAL / "surfing" / name for name in
                 ("reference/hd.py", "reference/models.sha256", "models.sha256",
                  "tile/shared.py", "tile/trace.py"))
    return {str(p.relative_to(PHYSICAL.parent)): hd.digest(p) for p in names}


def collect(root, reuse):
    results = dict(sources=sources(), guard_ps=GUARD, corners={})
    for corner in CORNERS:
        folder = root / corner
        if not reuse:
            stage(folder, corner)
        loads, cells = library(corner)
        trials = {}
        for name, settings in (COMMON | (TYPICAL if corner == "tt" else {})).items():
            path = folder / name
            times, waves = simulate(path, corner, loads, settings, reuse)
            metrics = analyze(corner, cells, settings, times, waves)
            print(corner, name, metrics["faults"], flush=True)
            trials[name] = dict(settings=settings, deck_sha256=hd.digest(path / "run.sp"), **metrics)
        version = next(line.strip() for line in subprocess.check_output(["ngspice", "-v"], text=True).splitlines()
                       if "ngspice-" in line)
        results["corners"][corner] = dict(loads=loads, models={f: hd.digest(folder / f) for f in
                                              ("models.spice", "hd.spice", "extra.spice")},
                                         ngspice=version, trials=trials)
    return results


def check(data):
    if data["sources"] != sources() or data["guard_ps"] != GUARD:
        raise ValueError("write-strobe inputs changed")
    for corner in CORNERS:
        trials = data["corners"][corner]["trials"]
        expected = COMMON | (TYPICAL if corner == "tt" else {})
        if {name: row["settings"] for name, row in trials.items()} != expected:
            raise ValueError("incomplete case matrix")
        for name, row in trials.items():
            if not row["clear_ok"] or row["inactive_peak_v"] >= CORNERS[corner][1] / 10:
                raise ValueError(f"clear or neighbor error in {corner}/{name}")
            for key, value in row["checks_ps"].items():
                if (value < GUARD) != (key in row["faults"]):
                    raise ValueError(f"incorrect {key} guard in {name}")
        if "selected word" not in trials["short"]["faults"]:
            raise ValueError("missing short-pulse rejection")
        if bool(trials["generated"]["faults"]) != (corner == "ss"):
            raise ValueError("generated strobe corner outcome changed")
    tt = data["corners"]["tt"]["trials"]
    if tt["timer"]["reads"] != ["0x55555555", "0xaaaaaaaa"] or tt["timer"]["faults"]:
        raise ValueError("PC timer replay changed")
    if tt["consecutive"]["reads"] != ["0x55555555", "0xaaaaaaaa", "0xaaaaaaaa", "0x55555555"]:
        raise ValueError("feedback or disabled-slot mismatch")
    for name in ("consecutive", "data_-80", "data_600", "slow_data", "fast_data"):
        if tt[name]["faults"]:
            raise ValueError(f"{name} failed")
    for name, reason in [("nominal", "cg_hold"), ("reset_500", "cg_pulse"),
                         ("data_-200", "commit value"), ("data_800", "selected word")]:
        if reason not in tt[name]["faults"]:
            raise ValueError(f"{name} lost {reason}")
    print("Checked TT, FF and SS, including short writes and disabled slots")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--run", action="store_true")
    modes.add_argument("--reuse", type=Path, help="reanalyze an existing run directory")
    args = parser.parse_args()
    if args.run or args.reuse:
        root = args.reuse or Path(tempfile.mkdtemp(prefix="pcwrite."))
        print(root, flush=True)
        data = collect(root, bool(args.reuse))
        (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    else:
        data = json.loads((HERE / "results.json").read_text())
    check(data)
