"""Link CAE burst markers to accepted program operands, returned halves and writeback."""

import argparse
from collections import defaultdict
import json
from pathlib import Path

from emit import CPU, START, emit, load
from extract import HERE, digest


def require(good, reason):
    if not good:
        raise ValueError(reason)


def dot(word):
    return sum((word >> i & 15) * (word >> (16+i) & 15) for i in range(0, 16, 4))


def bank(graph, word, level):
    """Decode a probe against Boolean values in ascending routed wire order."""
    values = [word >> i & 1 for i in graph["input_bits"]]
    selected = []
    for n in graph["nodes"]:
        if n["level"] > level:
            break
        count = sum(values[i] for i in n["args"])
        bit = int(count >= 2) if n["op"] in ("sand", "smaj") else count & 1
        values.append(bit)
        if n["level"] == level:
            selected.append(bit)
    return sum(b << i for i, b in enumerate(selected))


def decode(log):
    return [dict(token.split("=") for token in line.split()[1:])
            for line in log.splitlines() if line.startswith("SURF_DOT_")]


def events(text, runs):
    # Testbench startup has two reset cycles, a five-cycle store reset
    # test and six cycles of interrupt_dots. Each program gets a reset.
    base = 13
    for index in (10, 11, 12):
        yield dict(program="interrupt_dots", edge_ps=index*CPU-380, lo=0, hi=0)
    rows = defaultdict(dict)
    for line in text.splitlines():
        fields = line.split()
        if fields[0] == "program":
            program = fields[1]
            rows[program] = {}
        elif fields[1] in ("D", "P", "W"):
            key = int(fields[0]), fields[1]
            require(key not in rows[program], "duplicate CPU event")
            rows[program][key] = fields[2:]
    require(set(rows) == set(runs), "missing program")
    for program, pairs in rows.items():
        for (cycle, kind), values in pairs.items():
            if kind != "D":
                continue
            pc, a, b = values
            lhs, rhs = int(a, 16), int(b, 16)
            low = (lhs & 65535) | ((rhs & 65535) << 16)
            high = (lhs >> 16) | (rhs & 0xffff0000)
            lo, hi = dot(low), dot(high)
            require([lo, hi] == [int(x, 16) for x in pairs[cycle+2, "P"]], "wrong partials")
            wpc, insn, fault, rd, q = pairs[cycle+3, "W"]
            require(pc == wpc and int(insn, 16) & 127 == 11 and fault == "0", "wrong retirement")
            require(int(q, 16) == (lo+hi if int(rd, 16) else 0), "wrong result")
            yield dict(program=program, cycle=cycle, edge_ps=(base+cycle)*CPU-380, pc=pc,
                       a=a, b=b, lo=lo, hi=hi, rd=rd, q=q)
        base += runs[program]["cycles"]+1


def archive(cycle, timed):
    graph, p = load()
    emit(check=True)
    hashes = {}
    for directory, kind, top in ((cycle, "exec", "wave-rv32-dot"),
                                 (timed, "pulses", "wave-rv32-dot-pulses")):
        summary = (directory / "summary.log").read_text()
        require(f"PASS {top} all commits" in summary and "validation exit code 0" in summary,
                "missing CAE validation")
        for name in ("emit.py", "dot4.json", "timing.json", f"rv32_surf_dot_{kind}.sv"):
            require(digest(directory / name) == digest(HERE / name), f"stale {name}")
            hashes[name] = digest(directory / name)
    for name in ("rv32_surf_tb.sv", "rv32_surf_dot8.sv", "rv32_surf_1.log", "dot.hex"):
        hashes[name] = digest(cycle / name)
        require(hashes[name] == digest(timed / name), f"cycle and timed {name} differ")

    runs = json.loads((timed / "rv32_surf.json").read_text())["runs"]["1"]
    log = (timed / "simulation.log").read_text()
    markers = decode(log)
    captures = [m for m in markers if "issue" in m]
    [overlap] = [m for m in markers if "words" in m]
    sequence = list(events((timed / "rv32_surf_1.log").read_text(), runs))
    require(len(captures) == len(sequence), "rerun wave-rv32-dot-pulses trace for all captures")
    records = []
    for i, marker in enumerate(captures):
        row = sequence[i]
        first = row["edge_ps"]+START+p["read_ps"]
        require(int(marker["issue"]) == i+1 and int(marker["lo_ps"]) == first and
                int(marker["hi_ps"]) == first+p["period_ps"] and
                int(marker["lo"], 16) == row["lo"] and int(marker["hi"], 16) == row["hi"],
                "unexpected chronological capture")
        records.append(dict(row, capture=marker))
    t = int(overlap["time_ps"])
    [request] = [r for r in records if r["edge_ps"] <= t < r["edge_ps"]+CPU]
    a, b = (int(request[x], 16) for x in ("a", "b"))
    older, newer = (int(overlap[x], 16) for x in ("lo", "tx"))
    require(overlap["words"] == "2" and older != newer and
            a == (newer & 65535) << 16 | (older & 65535) and
            b == (newer & 0xffff0000) | (older >> 16), "unrelated halves")
    levels = [int(x) for x in overlap["levels"].split(",")]
    offset = t-request["edge_ps"]-START
    first_rx = min(p["levels"][graph["nodes"][x-64]["level"]]["pulse_ps"][0]
                   for x in graph["outputs"])
    require(len(levels) == 2 and levels[1] == 1 and offset < first_rx, "late overlap")
    for level, word, age, label in zip(levels, (older, newer), (0, 1), ("old", "products")):
        on, off = p["levels"][level]["pulse_ps"]
        require(on < offset-age*p["period_ps"] < off and
                bank(graph, word, level) == int(overlap[label], 16) != 0,
                f"unexpected {label} probe")
    return dict(sha256=hashes, accepted_in_programs=len(sequence)-3, interrupt_bursts=3, logged_captures=len(records),
                first_captures=records[:8], witness=dict(request, probe=overlap,
                                                          pre_rx_ps=first_rx-offset))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cycle", type=Path)
    parser.add_argument("timed", type=Path)
    args = parser.parse_args()
    print(json.dumps(archive(args.cycle, args.timed), indent=2, sort_keys=True))
