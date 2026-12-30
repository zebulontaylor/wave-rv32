"""Check archived controllers and project paired VCS times without a PDK."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TT, FF, SS = "tt_025C_1v80", "ff_n40C_1v95", "ss_n40C_1v40"
MAPS = {
    "target": (6038, 3994, 24310), "target-fixed": (5765, 3727, 24013),
    "ops": (4594, 2990, 18866), "ops-fixed": (4514, 2710, 19236),
    "fast": (4257, 2693, 17583), "fast-fixed": (4514, 2669, 19236),
    "standard": (5622, 3411, 25745), "scalar": (4514, 2669, 19236),
    "tuned": (4152, 2516, 17709),
}
LEGS = {"imem": ("fetch", "instruction"), "dmem": ("request", "response"), "store": ("store",)}


def read(path):
    return json.loads((HERE / path).read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def screen(core, service):
    paths = core["corners"][TT]["paths"]
    memory = [sum(paths[p]["setup_ps"] for p in parts) + service for parts in LEGS.values()]
    return max(paths["registers"]["setup_ps"], *memory)


def check_corner(case, corner, period, setup, count):
    paths = case["paths"]
    label = (corner, setup)
    require(paths["registers"]["setup_ps"] == setup and paths["registers"]["hold_ps"] >= 0, label)
    require(case["register_slack_ps"] == period - setup, label)
    margins = {TT: 89, FF: 167, SS: -570}
    require(case["pulse_margin_ps"] == margins[corner], label)
    for key, value in case["violations"].items():
        expected = count if corner == SS and key == "min_pulse_width" else 0
        require(value == expected, (label, key, value))
    for key, parts in LEGS.items():
        budget = period - sum(paths[p]["setup_ps"] for p in parts)
        require(case["memory_budget_ps"][key] == budget, (label, key))


def report(path, slack):
    matches = re.findall(r"(-?\d+\.\d+)\s+slack \((?:MET|VIOLATED)\)", path.read_text())
    require(len(matches) == 2 and math.floor(float(matches[-1]) * 1000) == slack, path)


def maps():
    libraries = read("../surf/l1.json")["libraries"]
    result = {}
    for key, expected in MAPS.items():
        doc = read(f"{key}.json")
        require(doc["libraries"] == libraries, key)
        for source, digest in doc["sources"].items():
            require(sha(ROOT / source) == digest, source)
        core = doc["core"]
        result[key] = core
        count = sum(core["storage"].values())
        require(core["flops"] == count and abs(core["sequential_um2"] - count * 20.0192) < 1e-3, key)
        for corner, setup in zip((TT, FF, SS), expected):
            check_corner(core["corners"][corner], corner, doc["settings"]["period_ps"], setup, count)
    for key in ("target", "ops", "fast"):
        a, b = result[key], result[f"{key}-fixed"]
        for attr in ("controller_sha256", "storage"):
            require(a[attr] == b[attr], (key, attr))
    for key in ("standard", "scalar", "tuned"):
        require(result[key]["fixed_sha256"] == result["fast-fixed"]["mapped_sha256"], key)
        require(result[key]["storage"] == result["fast"]["storage"], key)
    state = read("state.json")
    require(sha(HERE / "state.py") == state["script_sha256"], "state.py")
    for key in ("ops", "fast"):
        require(state[key]["controller_sha256"] == result[key]["controller_sha256"], key)
        require(sum(state[key]["bits"].values()) == state[key]["total"] == result[key]["flops"], key)
    clock = read("fast-clock.json")
    require(clock["script_sha256"] == sha(HERE / "fast_clock.py"), "fast_clock.py")
    require(clock["map_sha256"] == result["fast"]["controller_sha256"], "fast-clock map")
    check_corner(clock["tt"], TT, 4600, 4257, 1918)
    for key in ("fast", "standard", "tuned"):
        case = clock["tt"] if key == "fast" else result[key]["corners"][TT]
        report(HERE / f"{key}.rpt", case["register_slack_ps"])
    critical = read("../retimed/critical.json")
    require(critical["map_sha256"] == read("../retimed/l1.json")["core"]["inputs"]["mapped.v"], "L1 map")
    for attr, file in (("script", "critical.py"), ("report", "registers.rpt")):
        require(critical[attr + "_sha256"] == sha(HERE.parent / "retimed" / file), file)
    retimed = read("../retimed/tuned.json")
    fixed = read("../retimed/fixed.json")["core"]
    for name, digest in retimed["scripts"].items():
        require(sha(ROOT / name) == digest, name)
    extra = retimed["core"]
    require(extra["inputs"]["tuned.v"] == result["tuned"]["mapped_sha256"], "tuned scalar")
    require(extra["inputs"]["fixed.v"] == fixed["inputs"]["mapped.v"], "retimed controller")
    for c in (TT, FF, SS):
        require(extra["corners"][c]["paths"]["adder"]["setup_ps"] ==
                result["tuned"]["corners"][c]["paths"]["scalar"]["setup_ps"], c)
    result["retimed"] = fixed
    result["reference"] = read("../surf/l1.json")["rv32_core"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memory-ps", type=int, default=2500, help="external read and store service")
    args = parser.parse_args()
    if args.memory_ps < 0:
        parser.error("external service must be nonnegative")
    cores = maps()
    limits = {k: screen(v, args.memory_ps) for k, v in cores.items()}
    print("TT bounds, ps", limits)
    if args.memory_ps == 2500:
        for key, value in {"reference": 6863, "retimed": 5753, "ops": 5408,
                           "fast": 4257, "tuned": 4152}.items():
            require(limits[key] == value, key)
    cycles = read("../retimed/cycles.json")["cycles"]
    paired = read("../../tb/rv32_surf_coverage.json")["programs"]
    trial = read("fast-clock.json")["settings"]["period_ps"]
    if max(limits["fast"], limits["tuned"]) > trial:
        parser.error(f"external service leaves insufficient time at {trial} ps")
    print("program           cycles (ref/retimed/fast)    ref  retimed   tuned    fast   trial  [us]")
    for key, reference in cycles["0"].items():
        retimed = cycles["1"][key]
        require(retimed == paired[key]["cycles"]["retimed"], key)
        fast = paired[key]["cycles"]["ops"]
        ticks = [reference, retimed, fast, fast, fast]
        periods = [limits[k] for k in ("reference", "retimed", "tuned", "fast")] + [trial]
        print(f"{key:16} {reference:6}/{retimed:6}/{fast:6}   ",
              " ".join(f"{n*t/1e6:7.3f}" for n, t in zip(ticks, periods)))
    print("PASS timing maps, storage roles, critical paths and paired schedules")


if __name__ == "__main__":
    main()
