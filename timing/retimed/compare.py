"""Check the matched TT maps and project elapsed time from measured cycle counts."""
import argparse
import json
from pathlib import Path

from testmap import CHECKS, CORNERS, HERE, ROOT, digest


TT = CORNERS[0]
PORTS = {"imem": ("fetch", "instruction"), "dmem": ("request", "response"), "store": ("store",)}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def load(path):
    return json.loads(path.read_text())


def cycles(path):
    data = load(path / "rv32_surf.json")
    require(data["project"] == "wave-rv32-retimed" and data["retimed_matches"] == [1, 3],
            "need paired VCS traces at both latencies")
    require("Log transfer exit code 0, validation exit code 0" in (path / "summary.log").read_text(),
            "incomplete transfer or verification")
    hashes = {}
    for line in (path / "inputs.sha256").read_text().splitlines():
        sha, source = line.split()
        if source.startswith("rtl/"):
            require(sha == digest(ROOT / source), f"{source} changed since simulation")
            hashes[source] = sha
    counts = {key: {name: row["cycles"] for name, row in data["runs"][key].items()}
              for key in ("0", "1", "3")}
    require(len(counts["0"]) == 9 and all(set(v) == set(counts["0"]) for v in counts.values()),
            "expected nine common programs")
    for latency in (1, 3):
        require(digest(path / f"rv32_retimed_{latency}.log") == digest(path / f"rv32_surf_{latency}.log"),
                "traces differ")
    return dict(inputs=hashes, clang=data["clang"], programs_sha256=data["programs_sha256"],
                cycles=counts)


def cost(row, key):
    return sum(row["paths"][k]["setup_ps"] for k in PORTS[key])


def validate(base, name):
    data = load(HERE / (name + ".json"))
    core, settings = data["core"], data["settings"]
    for key in ("libraries", "yosys", "sta"):
        require(data[key] == base[key], f"{name} different {key}")
    for path, sha in {**core["inputs"], **data["scripts"]}.items():
        if path not in ("controller.v", "mapped.v"):
            require(sha == digest(ROOT / path), f"{path} changed")
    clock = settings["period_ps"]
    pulse = name in ("l1", "l3")
    require(settings == dict(conventional=not pulse, latency=3 if name == "l3" else 1,
                             period_ps=760 if name == "l3" else 6200, high_ps=380,
                             capture_ps=215 if pulse else 0, advance_ps=255 if pulse else 0),
            "clock settings differ")
    for corner in CORNERS:
        row = core["corners"][corner]
        paths = row["paths"]
        require(row["memory_budget_ps"] == {key: clock - cost(row, key) for key in PORTS},
                "I/O accounting changed")
        require(row["register_slack_ps"] == clock - paths["registers"]["setup_ps"],
                "register accounting changed")
        require(paths["registers"]["hold_ps"] >= 0, "register hold violation")
        require(all(row["violations"][k] == 0 for k in CHECKS if k != "min_pulse_width"),
                "unexpected electrical violations")
        require((row["pulse_margin_ps"] < 0) == (row["violations"]["min_pulse_width"] > 0)
                == (corner == CORNERS[2]), "pulse failures changed")
        require(("adder" in paths) != pulse, "arithmetic path coverage changed")
    tt = core["corners"][TT]
    require((tt["register_slack_ps"] >= 0) == (name in ("fixed", "l1")), "TT verdict changed")
    return core


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, help="compare against a paired VCS run directory")
    parser.add_argument("--read-ps", type=int, default=2500)
    parser.add_argument("--store-ps", type=int, default=2500)
    args = parser.parse_args()
    if min(args.read_ps, args.store_ps) < 0:
        parser.error("external service intervals must be nonnegative")
    trace = load(HERE / "cycles.json")
    for path, sha in trace["inputs"].items():
        require(sha == digest(ROOT / path), f"cycle counts stale for {path}")
    if args.run:
        require(cycles(args.run) == trace, "different workload or cycle results")
    baseline = load(HERE.parent / "surf/l1.json")
    cores = {"reference": baseline["rv32_core"], "original": baseline["rv32_surf_core"]}
    for name in ("l1", "l3", "conventional", "fixed"):
        cores[name] = validate(baseline, name)
    l1, fixed = cores["l1"], cores["fixed"]
    require(fixed["inputs"]["controller.v"] == l1["inputs"]["mapped.v"],
            "carry-select control uses different controller cells")
    require(fixed["flops"] == l1["flops"] and
            abs(fixed["area_um2"] - fixed["adder_um2"] - l1["area_um2"]) < 1e-6,
            "fixed cell accounting changed")
    pins = l1["corners"][TT]["launch_d_ps"]
    require(pins["earliest"] >= 500 and pins["latest"] <= 6200 - 255 and pins["slew_max"] <= 48,
            "retimed launch pins exceed the modeled range")
    macro = load(ROOT / "surfing/physical/preflight.json")
    storage = sum(macro["counts"]["sky130_fd_sc_hd__" + k] for k in ("dlxtn_1", "dfxtp_1"))
    require(storage == 97, "macro launch or capture count changed")
    print("map              TT register ps   with memory ps   estimated cell um²")
    bounds = {}
    for name, core in cores.items():
        row = core["corners"][TT]
        setup = row["paths"]["registers"]["setup_ps"]
        service = {"imem": args.read_ps, "dmem": args.read_ps, "store": args.store_ps}
        bounds[name] = max(setup, *(cost(row, key) + service[key] for key in PORTS))
        area = core["area_um2"]
        if name in ("l1", "l3", "original"):
            area += macro["cell_area_um2"] - storage * core["sequential_um2"] / core["flops"]
        print(f"{name:16} {setup:14} {bounds[name]:16} {area:21.1f}")
    print("PASS matched maps, source hashes and expected failed corners")
    if max(bounds["fixed"], bounds["l1"]) > 6200:
        print("Reject 6200 ps at the specified memory budgets")
        return
    counts = trace["cycles"]
    print("program             reference µs    L1 at 6200 ps µs    ref time / L1 time")
    for name, n in counts["0"].items():
        ref_time = n * bounds["reference"]
        retimed = counts["1"][name] * 6200
        print(f"{name:18} {ref_time / 1e6:13.4f} {retimed / 1e6:19.4f} {ref_time / retimed:21.3f}")


if __name__ == "__main__":
    main()
