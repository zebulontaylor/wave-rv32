"""Replay the DOT8 kernel comparison or refresh it from two accepted CAE runs."""

import argparse
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

from rv32_surf import DOT_KERNELS, DOT_PROJECTS, compare, execute, image, metrics, schedule
from rv32_surf_programs import programs


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = Path(__file__).with_suffix(".json")
SOURCES = (
    "rtl/sll.sv", "rtl/rv32_core.sv", "rtl/rv32_surf_exec.sv", "rtl/rv32_surf_retimed.sv",
    "rtl/rv32_surf_dot8.sv", "surfing/exec/rv32_surf_graph.sv", "surfing/dot8/core.py",
    "surfing/dot8/emit.py", "surfing/dot8/dot4.json", "surfing/dot8/timing.json",
    "surfing/dot8/rv32_surf_dot_exec.sv", "surfing/dot8/rv32_surf_dot_pulses.sv",
    "tb/rv32_surf.py", "tb/rv32_surf_programs.py", "tb/rv32_surf_tb.sv",
    "tb/rv32_surf_dot8.c", "tb/rv32_surf_dot8.h", "tb/rv32_tb.sv", "tb/rv32_surf_checksum.c",
)


def scores(suite, depth, trace=None):
    # Canonical event order preserves every cycle, operand, transfer and fault.
    rows = {}
    for name, words in suite.items():
        events = schedule(execute(words, dot8=bool(depth)), depth)
        if trace is not None:
            events = compare(trace, name, events)
        items = sorted((n, k, *values) for (n, k), values in events.items())
        counts = metrics(events, depth)
        rows[name] = {key: counts.get(key, 0) for key in
                      ("cycles", "stalls", "commits", "requests", "faults", "dots")}
        rows[name]["events_sha256"] = sha256(json.dumps(items).encode()).hexdigest()
        if not counts["faults"]:
            rows[name]["dot_product"] = next(v[3] for (_, k), v in events.items() if k == "M" and v[1])
    if trace is not None and trace.read():
        raise ValueError("unexpected trailing kernel events")
    return rows


def record(paths):
    all_programs = programs(dot8=True)
    data = image(all_programs, dot8=True).encode()
    suite = {k: all_programs[k] for k in DOT_KERNELS}
    sources = {}
    result = {"words": {k: " ".join(f"{w:08x}" for w in words) for k, words in suite.items()},
              "sources": sources, "image_sha256": sha256(data).hexdigest()}
    for project, path in zip(DOT_PROJECTS, paths, strict=True):
        summary = json.loads((path / "rv32_surf.json").read_text())
        log = (path / "summary.log").read_text().splitlines()
        if (summary["project"] != project or "Regression exit code 0" not in log or
                log[-1] != "Log transfer exit code 0, validation exit code 0" or
                (path / "dot.hex").read_bytes() != data):
            raise ValueError(f"{path} must be a successful {project} run with the same images")
        if result.setdefault("clang", summary["clang"]) != summary["clang"]:
            raise ValueError("compiler changed between runs")
        for file in ("inputs.sha256", "checks.sha256"):
            for line in (path / file).read_text().splitlines():
                digest, src = line.split()
                if (src != "build/rv32_surf/dot.hex" and sources.setdefault(src, digest) != digest
                        or sha256((path / Path(src).name).read_bytes()).hexdigest() != digest):
                    raise ValueError(f"inconsistent input {src}")
        for depth, key in enumerate(("reference", "programs")):
            trace = (path / f"rv32_surf_{depth}.log").read_text()
            marker = "program dot_kernel\n"
            result[key] = scores(suite, depth, StringIO(marker + trace.split(marker, 1)[1]))
            digest = sha256(trace.encode()).hexdigest()
            if result.setdefault(key + "_sha256", digest) != digest:
                raise ValueError(f"{key} trace differs between cycle and pulse runs")
    return result


def verify(result):
    for name in SOURCES:
        if sha256((ROOT / name).read_bytes()).hexdigest() != result["sources"][name]:
            raise ValueError(f"source differs from CAE input: {name}")
    suite = {k: [int(w, 16) for w in result["words"][k].split()] for k in DOT_KERNELS}
    image(suite, dot8=True)
    for depth, key in enumerate(("reference", "programs")):
        if scores(suite, depth) != result[key]:
            raise ValueError(f"{key} differs from the saved kernel events")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=Path, nargs=2, metavar=("CYCLE", "PULSE"))
    args = parser.parse_args()
    result = record(args.record) if args.record else json.loads(ARCHIVE.read_text())
    verify(result)
    if args.record:
        ARCHIVE.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print("PASS DOT8 source hashes and scalar, intrinsic and scheduled kernel events")
