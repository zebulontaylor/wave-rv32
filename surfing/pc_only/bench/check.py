"""Compare the complete PC-only slot transcript with the recorded VCS pair."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from run import ROOT, compare, fixtures


ARCHIVE = Path(__file__).with_name("evidence.json")
SOURCES = {
    "tb/rv32_surf.py", "tb/rv32_surf_programs.py", "tb/rv32_tb.sv",
    "surfing/pc_only/bench/run.py", "surfing/pc_only/bench/rv32_pc_only_tb.sv",
    "surfing/pc_only/stress/phases.py", "surfing/pc_only/compile.py",
    "surfing/pc_only/core.sv", "surfing/pc_only/model.sv",
}


def digest(data):
    return sha256(data).hexdigest()


def record(paths, trial):
    stem = "pc_tt" if trial else "pc"
    common = {}
    runs = {}
    for path, mode in zip(paths, ("graph", "pulses"), strict=True):
        project = "wave-rv32-pc-only" + ("-tt" if trial else "") + ("-pulses" if mode == "pulses" else "")
        log = (path / "summary.log").read_text().splitlines()
        if ("Regression exit code 0" not in log or
                log[-1] != "Log transfer exit code 0, validation exit code 0" or
                "PASS rv32_pc_only_tb traces complete" not in log or
                not any(s.startswith(f"PASS {project} ") for s in log)):
            raise ValueError(f"expected a passing {project} log in {path}")
        model = f"pc_only_{mode}.sv"
        meta = (path / "pc_only.json").read_bytes()
        inputs = {}
        for source in ("checks.sha256", "inputs.sha256"):
            for line in (path / source).read_text().splitlines():
                expected, name = line.split()
                if digest((path / Path(name).name).read_bytes()) != expected:
                    raise ValueError(f"snapshot mismatch for {name}")
                inputs[name] = expected
        if inputs.pop(f"build/rv32_surf/{stem}/" + model) != json.loads(meta)["models"][model]:
            raise ValueError(f"{path} was built from another model")
        if inputs.pop(f"build/rv32_surf/{stem}/pc_only.json") != digest(meta):
            raise ValueError(f"{path} missing graph metadata")
        rows = {"graph": json.loads(meta), "image_sha256": inputs.pop(f"build/rv32_surf/{stem}.hex"),
                "log_sha256": digest((path / "pc.log").read_bytes()), "sources": inputs}
        if common and rows != common:
            raise ValueError("the two runs must have identical inputs and event logs")
        common = rows
        runs[project] = path.name
    return dict(common, runs=runs)


def verify(data, trial):
    files = SOURCES | ({"surfing/pc_only/trial.py"} if trial else set())
    sources = {name: digest((ROOT / name).read_bytes()) for name in files}
    if sources != data["sources"]:
        raise ValueError("PC-only source changed, regenerate both VCS runs")
    windows = {"receive": [11500, 12200], "write_window": [31800, 32650]} if trial else {}
    if data["graph"].get("windows_ps", {}) != windows:
        raise ValueError("slot timings differ from the selected protocol")
    image, events, stats = fixtures(trial)
    if digest(image.encode()) != data["image_sha256"] or digest(events.encode()) != data["log_sha256"]:
        raise ValueError("reference stimulus or expected events differ from the saved VCS pair")
    # Mutations exercise rejection of a lost decision, RF drift, repeated
    # transfer, extra launch during a hold and missing final reset.
    store = next(line for line in events.splitlines(True) if " M 1 " in line)
    for bad in (events.replace("11111", "11000", 1),
                events.replace("01 00000001 0", "01 00000002 0", 1),
                events.replace(store, store + store, 1),
                events.replace(" 00000 1 ", " 10000 1 ", 1),
                events.replace("2 X 3499\n", "", 1)):
        try:
            compare(events, bad)
        except ValueError:
            continue
        raise ValueError("a mutated transcript passed the slot checker")
    return dict(stats)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--record", type=Path, nargs=2, metavar=("GRAPH", "PULSES"))
    p.add_argument("--tt", action="store_true", help="use the earlier receive and wider write windows")
    args = p.parse_args()
    archive = ARCHIVE.with_name("trial.json") if args.tt else ARCHIVE
    saved = record(args.record, args.tt) if args.record else json.loads(archive.read_text())
    counts = verify(saved, args.tt)
    if args.record:
        archive.write_text(json.dumps(dict(saved, counts=counts), indent=2, sort_keys=True) + "\n")
    elif counts != saved["counts"]:
        raise ValueError("incorrect slot counts")
    print(f"PASS PC-only reference, {counts['slots']} slots, {counts['retires']} retirements, five mutations")
