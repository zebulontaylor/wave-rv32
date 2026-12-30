"""Build the dual-issue CAE image and verify each core against sequential RV32."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BUILD = ROOT / "build/rv32_surf"
sys.path[:0] = [str(ROOT / "tb"), str(ROOT)]
from rv32_surf import MASK, compare, execute, image, schedule
from rv32_surf_programs import SEED, branch, imm, jal, programs, reg, store


def tests():
    suite = programs(extended=True)
    # Every addition contributes to a final stored word. Eight independent
    # recurrence chains have enough distance for bypass at either width.
    suite["accumulate"] = (
        [imm("addi", i, i, i) for _ in range(128) for i in range(1, 9)] +
        [reg("add", i, i, i + d) for d in (4, 2, 1) for i in range(1, d + 1)] +
        [store(1, 0, 16)])
    suite["pairs"] = [
        # WAW, WAR, x0, simultaneous forwarding from two different producers.
        imm("addi", 1, 0, 12), imm("addi", 1, 0, 20),
        imm("addi", 2, 0, 8), imm("ori", 3, 0, -2),
        reg("add", 4, 1, 3), imm("addi", 1, 0, -3),
        reg("sub", 5, 1, 2), reg("add", 6, 3, 2),
        reg("add", 0, 6, 5), reg("sub", 7, 0, 6),
        # Store reads its partner in MEM, then ignores a younger writer.
        imm("addi", 8, 0, 44), store(8, 0, 0),
        store(8, 0, 4), imm("addi", 8, 0, 99),
        imm("lw", 9, 0, 4), imm("lw", 10, 0, 0),
        branch("bne", 9, 10, 8), store(8, 0, 8),
        # The bad load hides its older partner until alignment is known.
        imm("ori", 11, 0, -1), imm("lw", 11, 0, 2),
        reg("add", 12, 11, 11), imm("lw", 0, 0, 8),
        # Misaligned target faults fall through. Taken transfers to PC+4
        # must still discard all speculative work before refetching.
        imm("jalr", 12, 0, 3), store(12, 0, 12),
        jal(13, 4), imm("addi", 14, 13, 1),
        branch("beq", 14, 14, 16), store(0, 0, 4), store(0, 0, 0),
        imm("addi", 1, 0, 73), reg("sub", 15, 14, 13),
        # An immediate matching the older rd must not cause false RAW.
        imm("addi", 9, 0, 1), imm("addi", 10, 0, 9),
        0x02009513, 0x02208533, 0x00001567, 0xffffffff,
        reg("add", 16, 10, 9), store(16, 0, 16),
    ]
    # Cross the target adder's 13-bit boundary with a taken branch in
    # the second slot. Keep a real store in front of a faulting branch.
    suite["branches"] = [jal(0, 8184)] + [0xffffffff]*2045 + [
        imm("addi", 1, 0, 77), branch("beq", 0, 0, 12),
        store(0, 0, 0), imm("addi", 1, 0, 0),
        store(1, 0, 8), branch("beq", 0, 0, 2),
        imm("lw", 2, 0, 8), branch("bne", 0, 0, 2),
        reg("sub", 3, 1, 2), store(3, 0, 12)]
    # Several generations of x1 can be live at once. Make a younger
    # fault expose either a pending value or a value already in the RF.
    suite["waw"] = []
    for i in range(64):
        suite["waw"].extend([
            imm("addi", 1, 0, i), imm("addi", 1, 0, 100+i),
            imm("ori", 1, 0, i+1), imm("addi", 1, 0, -1-i),
            imm("addi", 0, 0, 7), imm("lw", 1, 0, 2),
            reg("add", 2, 1, 0), store(1, 0, 0),
            imm("lw", 1, 0, 0), imm("xori", 1, 0, 200+i),
            imm("addi", 1, 0, -100-i), imm("lw", 1, 0, 3),
            reg("sub", 3, 2, 1), store(3, 0, 4),
        ])
    return suite


def reference_events(steps):
    events = {}
    for (n, kind), row in schedule(steps, 0).items():
        if kind == "W":
            events[n - 2, "I0"] = (*row[:2], 0, 0, 0, 0)
            events[n, "W0"] = row
        else:
            events[n, kind] = row[1:] if kind == "M" else row
    return events


def memory(step):
    return step.word & 127 in (3, 0x23) and step.launch is not None


def control(step):
    return step.word & 127 in (0x63, 0x67, 0x6f)


def pairable(step, second=False):
    if second and step.word & 127 == 0x63:
        return (step.word >> 12) & 7 not in (2, 3)
    return not control(step) and (not step.fault or memory(step))


def destination(step):
    # Reserve the destination of even a misaligned load until MEM.
    return (step.word >> 7) & 31 if step.load else step.rd


def reason(first, other, dual, busy, conflicts):
    if not dual:
        return 1
    if not pairable(first):
        return 2
    if other is None or not pairable(other, second=True) or (memory(first) and memory(other)):
        return 3
    if destination(first) and destination(first) in other.sources:
        return 4
    if busy(other):
        return 5
    return 6 if conflicts(other, destination(first)) else 0


def arithmetic(result):
    sub, a, b = result
    return sub, a, b, (a - b if sub else a + b) & MASK


def issue_events(steps, mode):
    """Schedule in program order using youngest-writer availability, indexed by register."""
    events = {}
    available = [0] * 32
    writer = [None] * 32
    release = [0] * 32
    masks = Counter()
    waiting = Counter()
    position, cycle = 0, 3

    def busy(step):
        return any(available[r] > cycle for r in step.sources)

    def conflicts(step, partner=0):
        # A misaligned link still claims rd in decode, before EX detects the fault.
        rd = destination(step)
        if step.word & 127 == 0x6f or step.word & 0x707f == 0x67:
            rd = (step.word >> 7) & 31
        return mode == "serial" and rd != 0 and (rd == partner or cycle < release[rd])

    def forwarding(src):
        if writer[src] is None:
            return 0
        previous, lane = writer[src]
        age = cycle - previous
        return 1 << (2*age - 1 - lane) if age <= 3 else 0

    while position < len(steps):
        first = steps[position]
        other = steps[position + 1] if position + 1 < len(steps) else None
        while busy(first) or conflicts(first):
            events[cycle, "S"] = ()
            cycle += 1
        rejection = reason(first, other, mode != "single", busy, conflicts)
        issued = [first] if rejection else [first, other]
        for lane, step in enumerate(issued):
            row = (step.pc, step.word, int(step.launch is not None), *map(forwarding, step.sources))
            events[cycle, f"I{lane}"] = row if lane else (*row, rejection)
            if step.launch:
                events[cycle + 1, f"A{lane}"] = arithmetic(step.launch)
            if step.request:
                events[cycle + 2, "M"] = step.request
            events[cycle + 3, f"W{lane}"] = (step.pc, step.word, int(step.fault), step.rd, step.value)
        for lane, step in enumerate(issued):
            rd = destination(step)
            if rd:
                available[rd] = cycle + (3 if step.load else 2 if step.launch else 1)
                release[rd] = cycle + 3
                # At admission the link's alignment is unknown. Leave
                # an older load pending until EX resolves the jump.
                if not control(step):
                    waiting[cycle] &= ~(1 << rd)
                    waiting[cycle+1] &= ~(1 << rd)
                    if step.launch:
                        waiting[cycle] |= 1 << rd
                    if step.load:
                        waiting[cycle+1] |= 1 << rd
                # A bad address holds its destination until the MEM check.
                for age in range(2 if step.fault else 3):
                    masks[cycle + age] |= 1 << (6*rd + 2*age + 1 - lane)
            if step.rd:
                writer[step.rd] = cycle, lane
        if issued[-1].target is not None:
            events[cycle, "R"] = ()
            events[cycle + 1, "T"] = (issued[-1].target,)
            cycle += 2
        position += len(issued)
        cycle += 1
    if mode in ("scoreboard", "serial", "busy"):
        for n in range(1, max(events)[0]+1):
            events[n, "B"] = (waiting[n] if mode == "busy" else masks[n],)
    return events


def packed(row):
    sub, a, b, _ = row
    return sub << 64 | b << 32 | a


def level8(words):
    """Evaluate the older word at each level-8 node, bit-parallel across bursts."""
    graph = json.loads((ROOT / "surfing/exec/graph.json").read_text())
    gates = dict(sbuf=lambda a: a, sxor=lambda a, b: a ^ b, sand=lambda a, b: a & b,
                 sxor3=lambda a, b, c: a ^ b ^ c, smaj=lambda a, b, c: (a & b) | ((a | b) & c))
    values = [sum(((word >> bit) & 1) << i for i, word in enumerate(words))
              for bit in range(65)]
    for node in graph["nodes"]:
        if node["level"] > 8:
            break
        args = [~values[k] if inv else values[k] for k, inv in zip(node["args"], node["invert"])]
        values.append(gates[node["op"]](*args))
    if [n["id"] for n in graph["nodes"] if n["level"] == 8] != list(range(590, 679)):
        raise ValueError("rebind the level-8 probe to the modified graph")
    return [sum(((v >> i) & 1) << j for j, v in enumerate(values[590:]))
            for i in range(len(words))]


def pulse_events(events, start_ps, period, launch):
    cycles = [n for n, kind in events if kind == "A0" and (n, "A1") in events]
    older = level8([packed(events[n, "A0"]) for n in cycles])
    for n, level in zip(cycles, older):
        edge = start_ps + (n - 2)*period
        # The fitted profile puts TX at +509 ps and RX at +1874..2203 ps.
        # The next TX follows 760 ps later. Sample 596 ps after its root.
        times = [edge, *(edge + launch + d for d in (509, 1269, 1356, 1874, 2203))]
        first, second = (packed(events[n, k]) for k in ("A0", "A1"))
        events[n, "P"] = (*times, level, second, first, second)


def useful(step):
    # Exclude faults and ALU results discarded by x0. Memory requests
    # and control transfers still do work with a zero destination.
    return not step.fault and bool(step.rd or step.request or control(step))


def statistics(events, steps, name, mode):
    cycles = max(events)[0]
    counts = Counter(kind for _, kind in events)
    issues = sorted((n, int(k[1])) for n, k in events if k.startswith("I"))
    retired = sorted((n, int(k[1])) for n, k in events if k.startswith("W"))
    occupancy = Counter()
    productive = Counter()
    reasons = Counter()
    pairs = Counter()
    for i, ((issued, lane), (completed, port), step) in enumerate(zip(issues, retired, steps, strict=True)):
        if lane != port or completed - issued != (2 if mode == "reference" else 3):
            raise ValueError(f"{name}: wrong retirement slot at instruction {i}")
        occupancy.update(range(issued, completed))
        if useful(step):
            productive.update(range(issued, completed))
        if mode in ("reference", "single"):
            continue
        if lane:
            first = steps[i - 1]
            pairs["branches"] += control(step)
            pairs["taken"] += step.target is not None
            pairs["waw"] += bool(step.rd and step.rd == first.rd)
            pairs["war"] += bool(step.rd and step.rd in (*first.sources, first.store_data))
            pairs["store_forward"] += bool(step.store_data and step.store_data == first.rd)
            if first.launch and step.launch:
                pairs["both_launch"] += 1
                pairs["distinct_operands"] += first.launch != step.launch
                pairs["both_useful"] += useful(first) and useful(step)
        else:
            code = events[issued, "I0"][-1]
            if code:
                label = {2: "first_control_or_illegal", 3: "second_control_or_illegal",
                         4: "raw", 5: "older_pending", 6: "waw"}[code]
                if code == 3 and i + 1 == len(steps):
                    label = "end"
                elif code == 3 and memory(step) and memory(steps[i + 1]):
                    label = "two_memory"
                reasons[label] += 1
    active = sum(map(useful, steps))
    stats = dict(cycles=cycles, retired=len(steps), useful=active, faults=sum(s.fault for s in steps),
                 requests=counts["M"], stalls=counts["S"], redirects=counts["R"],
                 ipc=round(len(steps)/cycles, 6), useful_ipc=round(active/cycles, 6),
                 peak=max(occupancy.values()), mean=round(sum(occupancy.values())/cycles, 6),
                 useful_peak=max(productive.values(), default=0),
                 useful_mean=round(sum(productive.values())/cycles, 6))
    if mode != "reference":
        stats["launches"] = counts["A0"] + counts["A1"]
    if mode not in ("reference", "single"):
        stats.update(paired_issues=counts["I1"], paired=dict(pairs), rejected=dict(reasons))
        if counts["P"]:
            stats["pulse_overlaps"] = counts["P"]
    if mode == "busy":
        stats["waiting_peak"] = max(row[0].bit_count() for (_, kind), row in events.items() if kind == "B")
    elif counts["B"]:
        live = [row[0] for (_, kind), row in events.items() if kind == "B"]
        stats["writer_peak"] = max(v.bit_count() for v in live)
        stats["same_rd_peak"] = max(((v >> (6*r)) & 63).bit_count()
                                    for v in live for r in range(1, 32))
        if mode == "serial" and stats["same_rd_peak"] > 1:
            raise ValueError(f"{name}: overlapping serialized writers")
    if name in ("sum", "sum4", "accumulate", "waw"):
        values = [v[2] for (_, k), v in events.items() if k == "M" and v[0]
                  and (name != "waw" or v[1] == 4)]
        stats["checksum"] = f"{values[-1]:08x}"
        if name == "accumulate" and int(stats["checksum"], 16) != 128*36:
            raise ValueError("unexpected accumulation result")
        if name == "waw" and values != [99]*64:
            raise ValueError("wrong result after recovering the hidden writer")
        if name in ("sum", "sum4"):
            stats["words_per_cycle"] = round(192/cycles, 6)
    return stats


def witness(events):
    rows = []
    for (n, kind), row in events.items():
        if kind != "P" or events[n, "A0"] == events[n, "A1"]:
            continue
        edge, tx1, tx2, sample, rx1, tail, older, younger, old_bus, new_bus = row
        instructions = []
        for lane in (0, 1):
            pc, word = events[n-1, f"I{lane}"][:2]
            sub, a, b, result = events[n, f"A{lane}"]
            instructions.append(dict(pc=pc, word=f"{word:08x}", op="sub" if sub else "add",
                                     a=f"{a:08x}", b=f"{b:08x}", result=f"{result:08x}"))
        rows.append(dict(issue=n-1, retire=n+2, instructions=instructions, edge_ps=edge,
                         tx1_ps=tx1, tx2_ps=tx2, sample_ps=sample, rx1_ps=rx1, tail_ps=tail,
                         level8=f"{older:023x}", tx=f"{younger:017x}",
                         before=f"{old_bus:017x}", after=f"{new_bus:017x}"))
        if len(rows) == 3:
            return rows
    raise ValueError("missing three distinct overlapping operand pairs")


def check(logs, project, suite):
    timed = project.endswith("-pulses")
    scores = project.startswith(("wave-rv32-scoreboard", "wave-rv32-busy"))
    period = 5200 if "-short-" in project else 5500 if scores or "-early-" in project else 6200
    launch = 1550 if period == 6200 else 1000
    rom = "scoreboard.hex" if scores else "dual.hex"
    summary = dict(project=project, seed=SEED,
                   clang=subprocess.check_output(["clang", "--version"], text=True).splitlines()[0],
                   image_sha256=sha256((logs / rom).read_bytes()).hexdigest(), runs={})
    modes = ("reference", "dual", "scoreboard", "serial") if scores else ("reference", "single", "dual")
    if project.startswith("wave-rv32-busy"):
        modes = ("reference", "dual", "busy", "raw")
    for mode in modes:
        runs = summary["runs"][mode] = {}
        # One initial rising reset edge, then the interrupted pair and its reset.
        start_ps = 7*period - 380
        with (logs / f"{mode}.log").open() as trace:
            for name, words in suite.items():
                steps = list(execute(words))
                expected = (reference_events(steps) if mode == "reference" else
                            issue_events(steps, mode))
                if timed and mode not in ("reference", "single"):
                    pulse_events(expected, start_ps, period, launch)
                events = compare(trace, name, expected)
                stats = runs[name] = statistics(events, steps, name, mode)
                if timed and mode == "dual" and name == "independent":
                    summary["independent"] = witness(events)
                start_ps += (stats["cycles"] + 1)*period
                print(f"{mode} {name}", *(f"{k}={v}" for k, v in stats.items()))
            if trace.read():
                raise ValueError(f"{mode}: unexpected trailing events")
    dual = summary["runs"]["dual"]
    if (dual["independent"]["paired"]["both_launch"] != 5120 or
            dual["accumulate"]["useful_peak"] != 6 or dual["dependency"]["paired_issues"]):
        raise ValueError("missing expected dense pairs or dependent fallback")
    (logs / "dual.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"PASS {project} issue, forwarding, arithmetic, memory and retirement")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, choices=(
        "wave-rv32-dual", "wave-rv32-dual-pulses", "wave-rv32-dual-early-pulses",
        "wave-rv32-dual-short-pulses", "wave-rv32-scoreboard", "wave-rv32-scoreboard-pulses",
        "wave-rv32-busy", "wave-rv32-busy-pulses"))
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--generate", action="store_true")
    action.add_argument("--check", type=Path)
    args = parser.parse_args()
    suite = tests()
    filename = "scoreboard.hex" if args.project.startswith(("wave-rv32-scoreboard", "wave-rv32-busy")) else "dual.hex"
    files = {filename: image(suite)}
    if args.project == "wave-rv32-dual-short-pulses":
        from surfing.control_burst.early import early
        files["short_pair.sv"], files["rv32_surf_short_pulses.sv"] = early(5200)
    elif args.project in ("wave-rv32-dual-early-pulses", "wave-rv32-scoreboard-pulses", "wave-rv32-busy-pulses"):
        from surfing.control_burst.early import early
        files["early_pair.sv"], files["rv32_surf_early_pulses.sv"] = early()
    elif args.project.endswith("-pulses"):
        from surfing.control_burst.generate import pulses
        files["rv32_surf_burst_pulses.sv"] = pulses()
    if args.generate:
        BUILD.mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            path = BUILD / name
            if path.resolve() != path:
                parser.error(f"linked output {path}")
            path.write_text(text)
    else:
        for name, text in files.items():
            if (args.check / name).read_bytes() != text.encode():
                parser.error(f"staged {name} differs from generator")
        check(args.check, args.project, suite)


if __name__ == "__main__":
    main()
