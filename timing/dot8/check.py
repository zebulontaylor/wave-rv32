"""Check DOT8 controller measurements, schedule budgets and matched netlists."""
import hashlib
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TT = "tt_025C_1v80"
SS = "ss_n40C_1v40"
CORNERS = {TT, "ff_n40C_1v95", SS}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def load(name):
    doc = json.loads((HERE / name).read_text())
    for path, sha in doc["sources"].items():
        require(hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == sha, f"stale {path}")
    require(doc["settings"] == dict(period_ps=6200, high_ps=380, capture_ps=215, advance_ps=255),
            "unexpected clock or boundary")
    core = doc["core"]
    require(set(core["corners"]) == CORNERS, "expected three corners")
    for key, row in core["corners"].items():
        paths = row["paths"]
        require(row["register_slack_ps"] == 6200 - paths["registers"]["setup_ps"],
                "register accounting changed")
        require((row["register_slack_ps"] < 0) == (key == SS), "unexpected setup verdict")
        require(paths["registers"]["hold_ps"] >= 0, "register hold violation")
        require((row["pulse_margin_ps"] < 0) == (row["violations"]["min_pulse_width"] > 0)
                == (key == SS), "unexpected pulse width verdict")
        for kind in ("max_slew", "max_capacitance", "max_fanout", "min_period"):
            require(row["violations"][kind] == 0, f"{key} {kind} violation")
        for bus, legs in [("imem", ("fetch", "instruction")), ("dmem", ("request", "response")),
                          ("store", ("store",))]:
            require(row["memory_budget_ps"][bus] == 6200 - sum(paths[p]["setup_ps"] for p in legs),
                    f"{key} {bus} accounting changed")
    return doc


def main():
    serial = load("serial.json")
    parallel = load("parallel.json")
    for key in ("libraries", "yosys", "sta"):
        require(serial[key] == parallel[key], f"different {key}")
    a, b = serial["core"], parallel["core"]
    require(a["mapped_sha256"] == b["controller_sha256"], "controller cells changed")
    require(a["flops"] == b["flops"] and a["sequential_um2"] == b["sequential_um2"],
            "storage changed")
    require(abs(a["area_um2"] + b["parallel_um2"] - b["area_um2"]) < 1e-6,
            "parallel area accounting changed")
    for corner in CORNERS:
        left, right = a["corners"][corner], b["corners"][corner]
        for key in ("registers", "word", "fold"):
            require(left["paths"][key] == right["paths"][key], f"{key} timing changed")
        require(left["memory_budget_ps"] == right["memory_budget_ps"], "memory budgets differ")
    tt = a["corners"][TT]
    require(min(tt["memory_budget_ps"].values()) >= 2500, "memory service exceeds TT budget")
    pins = tt["launch_d_ps"]
    require(pins["earliest"] >= 500 and pins["latest"] <= 6200 - 255 and pins["slew_max"] <= 48,
            "scalar launch pin limits exceeded")
    word = tt["operand_d_ps"]
    req = tt["paths"]["dot_request"]
    require(word["earliest"] >= 100 and word["latest"] <= 6200 - 350 and word["slew_max"] <= 400,
            "operand aperture changed")
    require(req["hold_ps"] >= 100 and req["setup_ps"] <= 6200 - 350, "request aperture changed")
    require(b["corners"][TT]["paths"]["parallel"]["setup_ps"] <= 6200,
            "parallel comparison exceeds the period")
    print("PASS DOT8 timing records, fixed controller, apertures and rejected slow corner")


if __name__ == "__main__":
    main()
