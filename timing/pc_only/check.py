"""Verify both PC-clocked comparisons from archived inputs and reports."""
import hashlib
import json
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(ok, key):
    if not ok:
        raise ValueError(key)


def load(directory):
    record = json.loads((directory / "screen.json").read_text())
    for path, digest in record["sources"].items():
        check(sha(ROOT / path) == digest, path)
    check(record["transfer_proof"] is True, "stored-bit transfer")
    return record


def storage(audit, total):
    check(audit["total"] == total == sum(v["bits"] for v in audit["storage"].values()), "state count")
    check(audit["direct_clock_sinks"] == 30, "clock loads")
    for name, bank in audit["storage"].items():
        expected = name == "execute_pc"
        check((bank["cell"] == "dfxtp_1") == expected, name)
        check(("CLK" in bank["drivers"]) == expected, name)
    check(audit["storage"]["execute_pc"]["drivers"]["CLK"] == ["clk"], "PC")
    check(audit["storage"]["execute_regs"]["bits"] == 992, "register file")


def slack(path):
    return float(re.search(r"([-.\d]+) +slack \(", path.read_text())[1]) * 1000


def main():
    single = load(HERE)
    windows = ROOT.parent / "wave-physical/surfing/pc_clock/windows.json"
    check(sha(windows) == single["clock_sha256"], "phase generator edges")
    for case in single["corners"].values():
        storage(case["audit"], 1223)
    tt = single["corners"]["tt_025C_1v80"]
    measured = tt["measured"]
    check(tt["nominal"]["slack_ps"]["instruction"]["hold"] == -333, "instruction hold")
    check(tt["nominal"]["slack_ps"]["row"]["setup"] == -9, "row setup")
    check(tt["nominal"]["response_window_margin_ps"]["after"] == -53, "load response release")
    check(measured["slack_ps"]["row"]["setup"] == 123 and measured["pulse_margin_ps"] == 97, "trial")
    check(measured["fetch_budget_ps"] == 2584, "fetch service")
    check(slack(HERE / "nominal-row.rpt") < 0 and slack(HERE / "measured-row.rpt") >= 0, "reports")
    check(single["corners"]["ss_n40C_1v40"]["trial"]["pulse_margin_ps"] < 0, "slow corner")
    folder = HERE.parent / "pc_board"
    board = load(folder)
    storage(board["audit"], 1488)
    for name, expected in (("overlap", -905.358), ("service", -655.358)):
        schedule = board["schedules"][name]
        paths = schedule["paths_ps"]
        check(paths["arm_slack"] == expected and paths["pc_slack"] > 0, name)
        check(abs(slack(folder / f"{name}-arm.rpt") - expected) < 0.01, name)
        check(paths["fetch_budget"] < 2500, name)
    print("PASS PC-only storage, timing inputs, TT trial and rejected two-slot schedules")


if __name__ == "__main__":
    main()
