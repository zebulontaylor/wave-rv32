"""Build test images and compare CAE traces with sequential RV32 execution."""

import argparse
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from itertools import zip_longest
import json
from pathlib import Path
import re
import subprocess

from rv32_surf_programs import SEED, programs


MASK = 0xffffffff
DOT_PROJECTS = ("wave-rv32-dot", "wave-rv32-dot-pulses")
DOT_KERNELS = ("dot_kernel", "dot_c", "dot_scalar_c")


def signed(n, width=32):
    sign = 1 << (width - 1)
    return (n ^ sign) - sign


def initial_word(i):
    return (0x9e3779b9 * (i + 1) ^ 0x55aaff00) & MASK


@dataclass
class Step:
    pc: int
    word: int
    rd: int
    value: int = 0
    fault: bool = False
    target: int | None = None
    request: tuple | None = None
    launch: tuple | None = None
    dot: tuple | None = None
    sources: tuple = (0, 0)
    store_data: int = 0
    load: bool = False


def execute(rom, dot8=False):
    """Run until the first fetch just past the image, with no pipeline state."""
    regs = [0] * 32
    ram = {4*i: initial_word(i) for i in range(256)}
    pc = 0
    for _ in range(100000):
        if pc == len(rom) * 4:
            return
        if pc % 4 or not 0 <= pc < len(rom) * 4:
            raise ValueError(f"unexpected fetch at {pc:#x}")
        insn = rom[pc // 4]
        op, f3, f7 = insn & 127, (insn >> 12) & 7, insn >> 25
        rd, rs1, rs2 = (insn >> shift & 31 for shift in (7, 15, 20))
        a, b = regs[rs1], regs[rs2]
        imm = signed(insn >> 20, 12)
        high = insn & 0xfffff000
        s = Step(pc, insn, rd)
        if dot8 and op == 0x0b and f3 == 0 and f7 == 0:
            products = [(a >> i & 15) * (b >> i & 15) for i in range(0, 32, 4)]
            s.sources = (rs1, rs2)
            s.dot = (a, b, sum(products[:4]), sum(products[4:]))
            s.value = sum(products)
        elif op == 0x37:
            s.value = high
        elif op == 0x17:
            s.value = pc + high
            s.launch = (0, pc, high)
        elif op in (0x33, 0x13):
            if op == 0x13:
                b, rs2 = imm & MASK, 0
            s.sources = (rs1, rs2)
            if op == 0x13 and f3 not in (1, 5):
                f7 = 0
            if f7 == 32 and op == 0x33 and f3 == 0:
                s.launch = (1, a, b)
                s.value = a - b
            elif f7 == 32 and f3 == 5:
                s.value = signed(a) >> (b & 31)
            elif f7:
                s.fault = True
                s.sources = (0, 0)
            else:
                s.value = (a + b, a << (b & 31), int(signed(a) < signed(b)),
                           int(a < b), a ^ b, a >> (b & 31), a | b, a & b)[f3]
                if f3 == 0:
                    s.launch = (0, a, b)
        elif op in (0x03, 0x23) and f3 == 2:
            s.load = op == 3
            s.sources = (rs1, 0)
            if not s.load:
                s.store_data = rs2
                s.rd = 0
                imm = signed(f7 << 5 | rd, 12)
            s.launch = (0, a, imm & MASK)
            addr = (a + imm) & MASK
            if addr & 3:
                s.fault = True
            elif addr not in ram:
                raise ValueError(f"unexpected data address {addr:#x} at {pc:#x}")
            elif s.load:
                s.value = ram[addr]
                s.request = (0, addr, s.value)
            else:
                ram[addr] = b
                s.request = (1, addr, b)
        elif op == 0x63 and f3 not in (2, 3):
            s.rd = 0
            s.sources = (rs1, rs2)
            less = signed(a) < signed(b)
            if (a == b, a != b, None, None, less, not less, a < b, a >= b)[f3]:
                offset = (insn >> 31 << 12 | (rd & 1) << 11 | (f7 & 63) << 5 | rd & 30)
                s.target = pc + signed(offset, 13)
        elif op == 0x6f:
            offset = (insn >> 31 << 20 | insn & 0xff000 | (insn >> 20 & 1) << 11
                      | (insn >> 21 & 1023) << 1)
            s.target = pc + signed(offset, 21)
            s.value = pc + 4
        elif op == 0x67 and f3 == 0:
            s.sources = (rs1, 0)
            s.target = (a + imm) & 0xfffffffe
            s.value = pc + 4
        else:
            s.fault = True
        if s.target is not None and s.target & 3:
            s.fault = True
            s.target = None
        if s.fault:
            s.rd = 0
        if s.rd:
            s.value &= MASK
            regs[s.rd] = s.value
        else:
            s.value = 0
        yield s
        pc = (s.target if s.target is not None else pc + 4) & MASK
    raise ValueError("program failed to terminate")


def image(suite, dot8=False):
    lines = [str(len(suite))]
    for name, words in suite.items():
        steps = list(execute(words, dot8))
        if dot8 and name.startswith("dot_") and len(steps) != sum(1 for _ in execute(words)):
            raise ValueError(f"{name}: disabled core must reach the same retirement count")
        if name in DOT_KERNELS:
            # Reconstruct the two arrays independently of the instruction stream.
            def lanes(start):
                raw = b"".join(initial_word(i).to_bytes(4, "little") for i in range(start, start+96))
                return [value for byte in raw for value in (byte % 16, byte // 16)]
            answer = sum(x*y for x, y in zip(lanes(16), lanes(128)))
            requests = [(0, 4*i, initial_word(i)) for j in range(96) for i in (16+j, 128+j)]
            if (any(s.fault for s in steps) or
                    sum(s.dot is not None for s in steps) != (0 if name == "dot_scalar_c" else 96) or
                    [s.request for s in steps if s.request] != [*requests, (1, 4, answer)]):
                raise ValueError(f"{name}: expected 96 pairs of reads and dot product {answer}")
        if name in ("sum", "sum4"):
            loads = [(0, 4*i, initial_word(i)) for i in range(16, 208)]
            answer = sum(row[2] for row in loads) & MASK
            if (any(s.fault for s in steps) or
                    [s.request for s in steps if s.request] != [*loads, (1, 4, answer)]):
                raise ValueError(f"{name}: expected 192 ordered loads and checksum {answer:#x}")
        lines.append(f"{name} {len(words)} {len(steps)}")
        lines.extend(f"{w:08x}" for w in words)
    return "\n".join(lines) + "\n"


def schedule(steps, latency):
    """Predict issue times from the earliest usable cycle of each register."""
    events = {}
    ready = [0] * 32
    writer = [None] * 32
    cycle = 3
    for step in steps:
        pc = step.pc
        a, b = step.sources
        if not latency and step.store_data:
            b = step.store_data
        while cycle < max(ready[a], ready[b]):
            if latency:
                events[cycle, "S"] = (pc, int(ready[a] > cycle), int(ready[b] > cycle))
            else:
                # The five-stage control interlocks in ID, one edge before EX.
                events[cycle - 1, "S"] = ()
            cycle += 1
        wb = cycle + latency + 2
        events[wb, "W"] = (pc, step.word, int(step.fault), step.rd, step.value)
        if step.request:
            events[wb - 1, "M"] = (pc, *step.request)
        if step.target is not None:
            events[cycle, "R"] = ()
            events[cycle + 1, "T"] = (step.target,)
        if latency:
            def bypass(reg):
                age = cycle - writer[reg] if writer[reg] is not None else latency + 3
                return 1 << (age - 1) if age <= latency + 2 else 0
            events[cycle, "E"] = (pc, bypass(a), bypass(b))
            if step.launch:
                sub, x, y = step.launch
                events[cycle, "L"] = (pc, sub, x, y)
                events[wb - 1, "V"] = ((x - y if sub else x + y) & MASK,)
            if step.dot:
                x, y, lo, hi = step.dot
                events[cycle, "D"] = (pc, x, y)
                events[wb - 1, "P"] = (lo, hi)
        if step.rd:
            writer[step.rd] = cycle
            ready[step.rd] = wb if step.load or step.dot else wb - 1 if step.launch else cycle + 1
        elif step.load and step.fault:
            # The bad load hides its predecessor until the address returns.
            shadow = (step.word >> 7) & 31
            if shadow:
                ready[shadow] = wb - 1 if latency else wb
        cycle += 3 if step.target is not None else 1
    return events


def launch_log(events, latency):
    """Export one row per clock. Zero fields mark inactive launches."""
    def source(mask):
        if not mask:
            return "rf"
        slot = mask.bit_length() - 1
        if slot == latency + 1:
            return "wb"
        return "mem" if slot == latency else f"slot{slot}"

    for cycle in range(1, max(events)[0] + 1):
        if (cycle, "L") in events:
            pc, sub, a, b = events[cycle, "L"]
            _, sa, sb = events[cycle, "E"]
            result, = events[cycle + latency + 1, "V"]
            yield (f"{cycle} {sub} {a:08x} {b:08x} {result:08x} 1 {pc:08x} "
                   f"{source(sa)} {source(sb)}\n")
        else:
            yield f"{cycle} 0 00000000 00000000 00000000 0 00000000 - -\n"


def compare(trace, name, events):
    if trace.readline().strip() != f"program {name}":
        raise ValueError(f"{name}: missing program header")
    pending = events.copy()
    observed = {}
    last = 0
    while pending:
        line = trace.readline()
        try:
            number, kind, *values = line.split()
            cycle = int(number)
            actual = tuple(int(v, 16) for v in values)
        except ValueError as error:
            raise ValueError(f"{name}: malformed or missing event after cycle {last}: {line!r}") from error
        expected = pending.pop((cycle, kind), None)
        if cycle < last or actual != expected:
            want = "no event" if expected is None else " ".join(f"{v:x}" for v in expected)
            raise ValueError(f"{name}: {line.strip()}, expected {want} (previous cycle {last})")
        observed[cycle, kind] = actual
        last = cycle
    return observed


def metrics(events, latency):
    counts = Counter(kind for cycle, kind in events)
    cycles = max(events)[0]
    pairs = peak = pending = 0
    for cycle in range(1, cycles + 1):
        # The receiver captures at n + latency. Its output is sampled one edge later.
        pending -= (cycle - latency, "L") in events
        if (cycle, "L") in events:
            pending += 1
            peak = max(peak, pending)
            pairs += (cycle - 1, "L") in events
    stats = dict(cycles=cycles, commits=counts["W"], requests=counts["M"],
                 stalls=counts["S"], redirects=counts["R"], flushed=2*counts["R"],
                 launches=counts["L"], consecutive_pairs=pairs, peak_in_flight=peak,
                 faults=sum(row[2] for (_, kind), row in events.items() if kind == "W"),
                 ipc=round(counts["W"]/cycles, 6))
    if latency:
        if counts["D"]:
            stats["dots"] = counts["D"]
            stats["dot_pairs"] = sum((n-1, "D") in events for n, k in events if k == "D")
        for i, port in enumerate(("a", "b"), 1):
            stats[f"forward_{port}"] = sum(row[i] != 0 for (_, tag), row in events.items()
                                            if tag == "E")
        # A store's rs2 is in its WB instruction one cycle after the request.
        stats["wb_to_store"] = sum(
            events[n, "W"][3] == (events[n+1, "W"][1] >> 20 & 31)
            for (n, kind), row in events.items()
            if kind == "M" and row[1] and (n, "W") in events and events[n, "W"][3])
    return stats


def check_root(output, runs, latency):
    # Two initial reset clocks, an interrupted store stream, its reset
    # and one reset after each program all count toward the root clock.
    slots = 2 + (3 + latency) + 1 + sum(row["cycles"] + 1 for row in runs.values())
    launches = 1 + latency + sum(row["launches"] for row in runs.values())
    rows = re.findall(r"^SURF_ROOT slots=(\d+) pulses=(\d+)$", output, re.MULTILINE)
    if rows != [(str(slots), str(launches))]:
        raise ValueError(f"expected {launches} root pulses in {slots} slots, observed {rows}")
    return {"slots": slots, "pulses": launches}


def check(logs, project):
    retimed = project == "wave-rv32-retimed"
    dot8 = project in DOT_PROJECTS
    suite = programs(extended=retimed, dot8=dot8)
    data = (logs / ("extended.hex" if retimed else "dot.hex" if dot8 else "programs.hex")).read_bytes()
    if data != image(suite, dot8).encode():
        raise ValueError("staged programs differ from generator")
    clang = subprocess.check_output(["clang", "--version"], text=True).splitlines()[0]
    summary = dict(project=project, seed=SEED, clang=clang, programs_sha256=sha256(data).hexdigest(),
                   runs={})
    latencies = (0, 3)
    if project in ("wave-rv32-surf", "wave-rv32-selected") or retimed:
        latencies = (0, 1, 2, 3, 5)
    elif project == "wave-rv32-slow" or dot8:
        latencies = (0, 1)
    for latency in latencies:
        runs = summary["runs"][latency] = {}
        with (logs / f"rv32_surf_{latency}.log").open() as trace:
            for name, rom in suite.items():
                events = compare(trace, name, schedule(execute(rom, dot8 and latency != 0), latency))
                stats = runs[name] = metrics(events, latency)
                if name in DOT_KERNELS and (latency or name == "dot_scalar_c"):
                    stats["dot_product"] = next(v[3] for (_, k), v in events.items() if k == "M" and v[1])
                if name in ("sum", "sum4"):
                    stats["words_per_cycle"] = round(192 / stats["cycles"], 6)
                    stats["checksum"] = next(f"{v[3]:08x}" for (_, k), v in events.items()
                                             if k == "M" and v[1])
                print(f"latency={latency} program={name}", *(f"{k}={v}" for k, v in stats.items()))
                if latency:
                    path = logs / f"launch_{latency}_{name}.log"
                    path.write_text("".join(launch_log(events, latency)))
            if trace.read():
                raise ValueError(f"unexpected trailing events at latency {latency}")
    if retimed:
        for latency in (1, 3):
            with (logs / f"rv32_surf_{latency}.log").open() as reference, \
                    (logs / f"rv32_retimed_{latency}.log").open() as trial:
                for i, (old, new) in enumerate(zip_longest(reference, trial), 1):
                    if old != new:
                        raise ValueError(f"retimed L={latency} event {i}: expected {old!r}, got {new!r}")
        summary["retimed_matches"] = [1, 3]
    if project in ("wave-rv32-calibrated", "wave-rv32-ff"):
        output = (logs / "simulation.log").read_text()
        summary["suppress_idle"] = "SURF_SUPPRESS_IDLE" in output.splitlines()
        if summary["suppress_idle"]:
            summary["root_clock"] = check_root(output, summary["runs"][3], 3)
    (logs / "rv32_surf.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"PASS {project} all commits, requests, hazards, launches and captures")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--generate", type=Path)
    mode.add_argument("--check", type=Path)
    parser.add_argument("--project", choices=("wave-rv32-surf", "wave-rv32-retimed", "wave-rv32-selected",
                                              "wave-rv32-pulses", "wave-rv32-slow",
                                              "wave-rv32-calibrated", "wave-rv32-ff", *DOT_PROJECTS))
    args = parser.parse_args()
    if args.generate:
        if args.generate.absolute() != args.generate.resolve():
            parser.error("refusing linked program path")
        args.generate.parent.mkdir(parents=True, exist_ok=True)
        dot8 = args.project in DOT_PROJECTS
        args.generate.write_text(image(programs(extended=args.project == "wave-rv32-retimed",
                                                dot8=dot8), dot8))
    elif args.project:
        check(args.check, args.project)
    else:
        parser.error("--check requires --project")


if __name__ == "__main__":
    main()
