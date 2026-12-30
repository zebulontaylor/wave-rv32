"""Compare matched CAE runs and project program times from the mapped TT screen."""

import argparse
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import re

from run import HERE, ROOT, arithmetic, level8, packed

ARCHIVE = HERE / "results.json"
TIMING = HERE.parent / "timing/results.json"
PROJECTS = ("wave-rv32-dual", "wave-rv32-dual-pulses", "wave-rv32-dual-early-pulses",
            "wave-rv32-dual-short-pulses", "wave-rv32-scoreboard", "wave-rv32-scoreboard-pulses",
            "wave-rv32-busy", "wave-rv32-busy-pulses")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def trace_digest(path):
    """Ignore pulse and reservation probes and process ordering within one clock edge."""
    result = sha256()
    with path.open("rb") as trace:
        for _, edge in groupby(trace, key=lambda row: row.split()[0]):
            for line in sorted(edge):
                if line.split()[1] not in (b"P", b"B"):
                    result.update(line)
    return result.hexdigest()


def pulse_summary(path, stats):
    observed = sha256()
    pairs = distinct = 0
    with path.open("rb") as trace:
        for line in trace:
            fields = line.split()
            if fields[1] != b"P":
                continue
            observed.update(line)
            _, _, tx2, sample, rx, tail, _, _, older, younger = (int(x, 16) for x in fields[2:])
            if not tx2 < sample < rx < tail or (rx - tx2, tail - tx2) != (605, 934):
                raise ValueError(f"{path}: unexpected overlap at {sample} ps")
            pairs += 1
            distinct += older != younger
    if (pairs != sum(s["paired"].get("both_launch", 0) for s in stats.values()) or
            distinct != sum(s["paired"].get("distinct_operands", 0) for s in stats.values())):
        raise ValueError(f"{path}: pulse and instruction counts disagree")
    return dict(pairs=pairs, distinct_operands=distinct, before_rx_ps=605,
                through_tail_ps=934, probes_sha256=observed.hexdigest())


def writer_excerpt(path, mode):
    """Keep the first attempt to read x1 behind a misaligned load."""
    body = path.read_text().split("program waw\n", 1)[1].split("program ")[0]
    rows = []
    for number, lines in groupby(body.splitlines(), key=lambda line: int(line.split()[0])):
        if number > 10:
            break
        if number < 3:
            continue
        events = {fields[1]: [int(v, 16) for v in fields[2:]] for fields in map(str.split, lines)}
        row = dict(cycle=number, issue_pc=[events[k][0] for k in ("I0", "I1") if k in events])
        mask = events["B"][0]
        if mode == "busy":
            row["waiting_x1"] = bool(mask & 2)
        else:
            row["x1"] = f"{(mask >> 6) & 63:06b}"
        row["writes_x1"] = [f"{events[k][4]:08x}" for k in ("W0", "W1")
                            if k in events and events[k][3] == 1]
        if "M" in events:
            row["memory"] = events["M"]
        rows.append(row)
    return rows


def collect(folders):
    records = {}
    programs = {}
    sources = {}
    traces = {}
    witnesses = {}
    overlaps = {}
    writers = {}
    for project, folder in zip(PROJECTS, folders, strict=True):
        summary = (folder / "summary.log").read_text()
        if (f"PASS {project} " not in summary or
                "Log transfer exit code 0, validation exit code 0" not in summary):
            raise ValueError(f"{folder}: missing successful CAE validation")
        record = json.loads((folder / "dual.json").read_text())
        if record.pop("project") != project:
            raise ValueError(f"{folder}: expected {project}")
        record["vcs"] = re.search(r"^VCS (\S+)  top rv32_dual_tb$", summary, re.M)[1]
        for manifest in ("inputs.sha256", "checks.sha256"):
            for line in (folder / manifest).read_text().splitlines():
                value, file = line.split()
                if digest(folder / Path(file).name) != value or sources.setdefault(file, value) != value:
                    raise ValueError(f"{folder}: conflicting snapshot for {file}")
        timed = project.endswith("-pulses")
        if timed:
            period = "6200" if project == PROJECTS[1] else "5200" if "-short-" in project else "5500"
            rows = record.pop("independent")
            if witnesses.setdefault(period, rows) != rows:
                raise ValueError(f"{folder}: pulse witness changed at {period} ps")
        for mode, stats in record.pop("runs").items():
            value = trace_digest(folder / f"{mode}.log")
            if traces.setdefault(mode, value) != value:
                raise ValueError(f"{folder}: trace mismatch on {mode}")
            if mode in ("scoreboard", "serial", "busy"):
                excerpt = writer_excerpt(folder / f"{mode}.log", mode)
                if writers.setdefault(mode, excerpt) != excerpt:
                    raise ValueError(f"{folder}: changed reservations on {mode}")
            if timed and mode not in ("reference", "single"):
                by_period = overlaps.setdefault(mode, {})
                observed = pulse_summary(folder / f"{mode}.log", stats)
                if by_period.setdefault(period, observed) != observed:
                    raise ValueError(f"{folder}: conflicting pulse probes")
                for name, row in stats.items():
                    if row.pop("pulse_overlaps", 0) != row["paired"].get("both_launch", 0):
                        raise ValueError(f"{folder}: missing or extra pulse pairs on {name}")
            if programs.setdefault(mode, stats) != stats:
                raise ValueError(f"{folder}: counter mismatch on {mode}")
        if records and records != record:
            raise ValueError(f"{folder}: compiler or program images changed")
        records = record
    records.update(inputs=sources, trace_sha256=traces, independent=witnesses,
                   overlap=overlaps, waw=writers, runs=programs)
    return records


def verify(data):
    for name, value in data["inputs"].items():
        if not name.startswith("build/") and digest(ROOT / name) != value:
            raise ValueError(f"stale source {name}")
    for mode in ("scoreboard", "busy", "raw"):
        if data["trace_sha256"]["dual"] != data["trace_sha256"][mode]:
            raise ValueError(f"{mode} changed the issue or retirement schedule")
        if data["overlap"][mode]["5500"] != data["overlap"]["dual"]["5500"]:
            raise ValueError(f"{mode} changed the arithmetic pulse probes")
    for name, dual in data["runs"]["dual"].items():
        for mode, runs in data["runs"].items():
            row = runs[name]
            for key in ("retired", "useful", "faults", "requests", "redirects", "checksum"):
                if row.get(key) != dual.get(key):
                    raise ValueError(f"{mode} {name}: mismatched {key}")
            for prefix, count in [("", "retired"), ("useful_", "useful")]:
                latency = 2 if mode == "reference" else 3
                if (row[prefix + "ipc"] != round(row[count]/row["cycles"], 6) or
                        row[prefix + "mean"] != round(latency*row[count]/row["cycles"], 6)):
                    raise ValueError(f"{mode} {name}: inconsistent IPC or occupancy")
            if "paired_issues" in row and sum(row["rejected"].values()) + 2*row["paired_issues"] != row["retired"]:
                raise ValueError(f"unaccounted issue slots on {name}")
        if data["runs"]["serial"][name]["same_rd_peak"] > 1:
            raise ValueError(f"overlapping serialized writers on {name}")
    if data["runs"]["scoreboard"]["waw"]["same_rd_peak"] != 5:
        raise ValueError("missing five simultaneous reservations on x1")
    owners = data["waw"]["scoreboard"]
    if ([row["x1"] for row in owners[:5]] != ["000011", "001111", "111101", "110100", "000000"]
            or owners[4]["writes_x1"] != ["00000001", "ffffffff"]
            or owners[5]["issue_pc"] != [24, 28] or owners[7]["memory"] != [1, 0, 0xffffffff]):
        raise ValueError("incorrect x1 reservations or store after the bad load")
    for period, offset in [(6200, 1550), (5500, 1000), (5200, 1000)]:
        rows = data["independent"][str(period)]
        if [row["issue"] for row in rows] != [11, 12, 13]:
            raise ValueError("missing independent excerpt")
        for row in rows:
            words = []
            for step in row["instructions"]:
                expected = arithmetic((int(step["op"] == "sub"), int(step["a"], 16), int(step["b"], 16)))
                if expected[-1] != int(step["result"], 16):
                    raise ValueError("arithmetic witness mismatch")
                words.append(packed(expected))
            times = [row[k + "_ps"] - row["edge_ps"] - offset
                     for k in ("tx1", "tx2", "sample", "rx1", "tail")]
            if (times != [509, 1269, 1356, 1874, 2203] or
                    row["edge_ps"] != rows[0]["edge_ps"] + period*(row["issue"] - 11) or
                    row["retire"] != row["issue"] + 3 or
                    int(row["level8"], 16) != level8(words[:1])[0] or int(row["tx"], 16) != words[1] or
                    [int(row[k], 16) for k in ("before", "after")] != words):
                raise ValueError(f"pulse witness mismatch at issue {row['issue']}")


def projections(data, timing):
    print("TT implementation period_ps program cycles time_ns useful_instructions/ns checksum_words/ns")
    for mode, runs in data["runs"].items():
        for unit in (["reference"] if mode == "reference" else ["fixed", "pulse", "early", "short"]):
            point = (timing[mode] if mode == "reference" else timing[mode][unit])["tt"]
            if not point["eligible"]:
                print(f"{mode} {unit} excluded by the timing screen")
                continue
            period = point["period_ps"]
            for name, row in runs.items():
                ns = period*row["cycles"]/1000
                words = f"{192/ns:.6f}" if name in ("sum", "sum4") else "-"
                print(mode, unit, period, name, row["cycles"], f"{ns:.3f}", f"{row['useful']/ns:.6f}", words)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs", type=Path, nargs=len(PROJECTS), metavar=PROJECTS)
    parser.add_argument("--write", action="store_true", help="replace the archive from the checked runs")
    args = parser.parse_args()
    if args.write and not args.logs:
        parser.error("--write needs --logs")
    data = collect(args.logs) if args.logs else json.loads(ARCHIVE.read_text())
    verify(data)
    if args.write:
        ARCHIVE.write_text(json.dumps(data, indent=2) + "\n")
    elif args.logs and data != json.loads(ARCHIVE.read_text()):
        parser.error("CAE results differ from the saved run")
    timing = json.loads(TIMING.read_text())
    score = json.loads(TIMING.with_name("scoreboards.json").read_text())
    for measured in (timing, score):
        for path, value in measured["inputs"].items():
            if path in data["inputs"] and data["inputs"][path] != value:
                raise ValueError(f"{path} differs between simulation and timing")
    timing.update(scoreboard=score["owner"], serial=score["serial"], busy=score["busy"], raw=score["raw"])
    projections(data, timing)


if __name__ == "__main__":
    main()
