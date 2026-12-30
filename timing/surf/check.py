"""Verify the saved controller screens and count each boundary cell once."""

import json
from pathlib import Path

from screen import CHECKS, CORNERS, HERE, ROOT, digest


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load(name, latency, period, buffered):
    doc = json.loads((HERE / f"{name}.json").read_bytes())
    settings = dict(latency=latency, period_ps=period, high_ps=380 if buffered else 5000,
                    plain_dff=buffered, drive=buffered, capture_ps=215 if buffered else 200,
                    advance_ps=255 if buffered else 0)
    require(doc["settings"] == settings, f"{name} clock or build settings changed")
    for path in ("paths.tcl", "screen.py"):
        require(doc["scripts"][path] == digest(HERE / path), f"{path} changed")
    for top in ("rv32_core", "rv32_surf_core"):
        core = doc[top]
        for path, expected in core["inputs"].items():
            if path != "mapped.v":
                require(digest(ROOT / path) == expected, f"{path} changed")
        require(set(core["corners"]) == set(CORNERS), "corner coverage differs")
        for corner, row in core["corners"].items():
            paths = row["paths"]
            require(set(row["violations"]) == set(CHECKS), "missing limit check")
            require(row["register_slack_ps"] + paths["registers"]["setup_ps"] == period,
                    f"{name} inconsistent register setup slack")
            for bus, a, b in [("imem", "fetch", "instruction"), ("dmem", "request", "response")]:
                total = paths[a]["setup_ps"] + paths[b]["setup_ps"] + row["memory_budget_ps"][bus]
                require(total == period, f"{name} {corner} inconsistent {bus} budget")
            if buffered:
                limits = row["violations"]
                require(not any(limits[k] for k in CHECKS if k != "min_pulse_width"),
                        "unexpected electrical violations")
                require((limits["min_pulse_width"] > 0) == (row["pulse_margin_ps"] < 0),
                        "inconsistent pulse check")
                require((row["register_slack_ps"] >= 0) == (latency == 1 and corner != CORNERS[2]),
                        f"{name} unexpected setup verdict at {corner}")
    return doc


def main():
    base = load("control", 3, 10000, False)
    slow = load("l1", 1, 8000, True)
    fast = load("l3", 3, 760, True)
    for field in ("libraries", "yosys", "sta"):
        require(base[field] == slow[field] == fast[field], f"different {field}")
    require(slow["rv32_core"]["inputs"] == fast["rv32_core"]["inputs"],
            "the reference changed between settings")
    require(all(r["violations"]["max_slew"] and r["violations"]["max_capacitance"]
                for r in base["rv32_surf_core"]["corners"].values()), "unbuffered failure changed")
    tt = slow["rv32_surf_core"]["corners"][CORNERS[0]]
    require(tt["launch_d_ps"]["latest"] <= 8000 - 255 and tt["launch_d_ps"]["slew_max"] <= 48,
            "the slow controller exceeds the modeled launch deadline or input slew")
    require(fast["rv32_surf_core"]["corners"][CORNERS[0]]["data_after_q_ps"] > 180,
            "recheck the early bypass estimate")

    macro = json.loads((ROOT / "surfing/physical/preflight.json").read_bytes())
    count = sum(macro["counts"]["sky130_fd_sc_hd__" + cell] for cell in ("dlxtn_1", "dfxtp_1"))
    require(count == 97, "unexpected boundary width")
    for doc in slow, fast:
        core = doc["rv32_surf_core"]
        dff = core["sequential_um2"] / core["flops"]
        require(abs(dff - 20.0192) < 1e-6, "mixed storage cell sizes")
        area = core["area_um2"] - count * dff + macro["cell_area_um2"]
        print(f"L={doc['settings']['latency']} combined occupied cell area estimate {area:.4f} um^2")
    print("PASS controller timing records, including rejected settings")


if __name__ == "__main__":
    main()
