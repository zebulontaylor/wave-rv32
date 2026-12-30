"""Compare the retimed, target, shared and wide cores on identical instructions."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import lzma
from pathlib import Path

from rv32_surf import compare, execute, image, metrics, schedule
from rv32_surf_control import targets


ROOT = Path(__file__).resolve().parents[1]
REPORT = Path(__file__).with_suffix(".json")
IMAGE = ROOT / "surfing/control_burst/programs.hex.xz"
VARIANTS = ("control", "ops", "fast", "burst")


def require(condition, error):
    if not condition:
        raise ValueError(error)


def digest(data):
    return sha256(data).hexdigest()


def unpack(data):
    rows = iter(data.decode().splitlines())
    suite = {}
    for _ in range(int(next(rows))):
        name, count, _ = next(rows).split()
        suite[name] = [int(next(rows), 16) for _ in range(int(count))]
    require(image(suite).encode() == data, "corrupt control images")
    return suite


def simulate(suite, variant, run=None):
    """Hash events in cycle and kind order, independent of same-edge log ordering."""
    wide = variant in ("ops", "fast")
    rows, classes = {}, {}
    fingerprint = sha256()
    stream = None if run is None else (run / ("retimed.log" if variant == "retimed" else "target.log"))
    trace = stream.open() if stream else None
    try:
        for name, rom in suite.items():
            steps = list(execute(rom))
            if variant == "retimed":
                events, classes[name] = schedule(steps, 1), {}
            else:
                events, _, classes[name] = targets(steps, wide, variant == "burst")
            if trace:
                events = compare(trace, name, events)
            items = sorted((n, k, *values) for (n, k), values in events.items())
            fingerprint.update(json.dumps([name, items]).encode())
            counts = metrics(events, 1)
            rows[name] = {k: counts[k] for k in ("cycles", "stalls", "commits", "requests",
                                                "redirects", "faults", "launches")}
            rows[name]["logic"] = sum(k == "O" for n, k in events)
            rows[name]["target"] = sum(k == "C" for n, k in events)
            rows[name]["paired"] = sum(k == "C" and ((n, "L") in events or (n, "O") in events)
                                       for n, k in events)
        require(not trace or not trace.read(), "trailing events")
    finally:
        if trace:
            trace.close()
    return rows, classes, fingerprint.hexdigest()


def compare_all(suite, paths=None):
    paths = paths or {}
    results, hashes, coverage = {}, {}, {}
    for v in ("retimed", "control", "ops", "burst"):
        run = paths.get("control" if v == "retimed" else v)
        results[v], classes, hashes[v] = simulate(suite, v, run)
        if v == "ops":
            coverage = classes
    summary = {}
    for name in suite:
        wide = results["ops"][name]
        summary[name] = dict(cycles={v: rows[name]["cycles"] for v, rows in results.items()},
                             stalls={v: results[v][name]["stalls"] for v in ("retimed", "ops")},
                             commits=wide["commits"], requests=wide["requests"], faults=wide["faults"],
                             redirects=wide["redirects"], scalar=wide["launches"], logic=wide["logic"],
                             targets=wide["target"], target_with_data=wide["paired"],
                             useful_classes=coverage[name])
    return dict(events_sha256=hashes, programs=summary)


def record(directories):
    paths, sources, generated, traces = {}, {}, {}, {}
    for folder in directories:
        lines = (folder / "summary.log").read_text().splitlines()
        result = json.loads((folder / "control.json").read_text())
        target = result["project"]
        key = target.removeprefix("wave-rv32-")
        require(key not in paths and "Regression exit code 0" in lines and
                lines[-1] == "Log transfer exit code 0, validation exit code 0", str(folder))
        paths[key] = folder
        generated[key] = {}
        for name in ("inputs.sha256", "checks.sha256"):
            for line in (folder / name).read_text().splitlines():
                sha, src = line.split()
                require(digest((folder / Path(src).name).read_bytes()) == sha, f"changed {src}")
                if src.startswith("build/"):
                    generated[key][src] = sha
                else:
                    require(sources.setdefault(src, sha) == sha, f"inconsistent {src}")
    require(set(paths) == {v+s for v in VARIANTS for s in ("", "-pulses")}, "need four run pairs")
    data = (paths["control"] / "control.hex").read_bytes()
    baseline = (paths["control"] / "retimed.log").read_bytes()
    for key, folder in paths.items():
        require((folder / "control.hex").read_bytes() == data, f"{key} different image")
        require((folder / "retimed.log").read_bytes() == baseline, f"{key} different baseline")
        candidate = (folder / "target.log").read_bytes()
        base = key.removesuffix("-pulses")
        reference = paths["ops" if base == "fast" else base]
        require(candidate == (reference / "target.log").read_bytes(), f"{key} different events")
        traces[base] = digest(candidate)
    traces["retimed"] = digest(baseline)
    report = dict(sources=sources, generated=generated, image_sha256=digest(data),
                  traces_sha256=traces, **compare_all(unpack(data), paths))
    return report, data


def verify(report, data):
    require(digest(data) == report["image_sha256"], "instruction image digest mismatch")
    for src, sha in report["sources"].items():
        require(digest((ROOT / src).read_bytes()) == sha, f"stale input {src}")
    for key, expected in compare_all(unpack(data)).items():
        require(report[key] == expected, f"different {key}")
    standard = list(unpack(data))[:8]
    for name in (*standard, "standard"):
        programs = [report["programs"][k] for k in (standard if name == "standard" else [name])]
        classes = Counter()
        for row in programs:
            classes.update(row["useful_classes"])
        counts = {k: sum(row[k] for row in programs) for k in ("commits", "scalar", "logic", "targets")}
        print(name, counts, "useful", sum(classes.values()), "classes", len(classes))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", nargs=8, type=Path, metavar="RUN")
    args = parser.parse_args()
    if args.record:
        report, data = record(args.record)
    else:
        report = json.loads(REPORT.read_text())
        data = lzma.decompress(IMAGE.read_bytes())
    verify(report, data)
    if args.record:
        require(lzma.decompress(IMAGE.read_bytes()) == data, "update the shared burst image first")
        REPORT.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    print("PASS RV32 control traces, workloads and coverage")
