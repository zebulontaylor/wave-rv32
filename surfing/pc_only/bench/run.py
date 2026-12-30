"""Drive the PC-only CAE bench and check every local window against sequential RV32."""

import argparse
from collections import Counter
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path
from random import Random
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "tb"), str(ROOT / "surfing/pc_only")]
from rv32_surf import execute
from rv32_surf_programs import SEED, branch, directed, imm, mixed, original, store
from stress.phases import stress


OUT = ROOT / "build/rv32_surf"
OPEN = (1, 0, 0, 1, 29000, 29000)
BLOCK = (1, 0, 1, 0, 11701, 12399)


def windows(trial):
    """Local latch windows, in ps relative to the rising PC edge."""
    return (11500, 12200, 31800, 32650) if trial else (11700, 12400, 32100, 32800)


def cases(trial=False):
    """Reset interrupts the last slot of a finite schedule. Other cases drain."""
    add = imm("addi", 1, 1, 1)
    sw = store(1, 0, 4)
    lw = imm("lw", 1, 0, 4)
    edges = (3500, 4200, 5000, 6400, *windows(trial), 30000, 30700, 31000, 32400)
    phases = sorted(t + dt for t in edges for dt in (-1, 1))
    for ps in [*phases, 39999]:
        for kind, op in (("add", add), ("store", sw), ("load", lw)):
            yield f"reset_{kind}_{ps}", [add, op], [OPEN, OPEN], ps
    yield "reset_held_store", [add, sw], [OPEN, BLOCK, BLOCK, BLOCK], 39999
    yield "reset_held_load", [add, lw], [OPEN, BLOCK, BLOCK, OPEN], 30701
    yield "feedback", [add] * 32 + [sw, lw, add, imm("addi", 0, 1, 3), store(0, 0, 8)], [], 0
    loop = [imm("addi", 2, 0, 23), add, sw, lw, imm("addi", 2, 2, -1),
            branch("bne", 2, 0, -16), store(1, 0, 12)]
    rng = Random(SEED ^ 0x40)
    for name, words in (("loop", loop), ("directed", directed()), ("original", original("original", 240)),
                        ("shift", original("shift", 84)), ("mixed", mixed())):
        count = sum(1 for _ in execute(words))
        slots = [(int(rng.randrange(4) != 0), int(rng.randrange(5) == 0),
                  int(rng.randrange(3) == 0), int(rng.randrange(2) != 0),
                  rng.randint(4500, 29000), rng.randint(4500, 29000)) for _ in range(4 * count)]
        yield name, words, slots, 0
    for name, words, slots in stress():
        yield name, words, list(slots), 0


def predict(rom, stimuli, reset_ps, stats, trial=False):
    receive, _, write, _ = windows(trial)
    shift = {11699: 11499, 11701: 11501, 12399: 12199, 12401: 12201}

    def change(ps):
        return max(4801, shift.get(ps, ps)) if trial else ps

    steps = list(execute(rom))
    pending = False
    n = 0
    for s in steps:
        while True:
            drive = stimuli[n] if n < len(stimuli) else OPEN
            valid, offer_stall, retire_stall, ready, stall_ps, ready_ps = drive
            if (any(bit not in (0, 1) for bit in drive[:4]) or
                    not all(4500 <= ps <= 29000 for ps in (stall_ps, ready_ps))):
                raise ValueError(f"illegal drive {drive}")
            drive = (*drive[:4], change(stall_ps), change(ready_ps))
            n += 1
            stop = reset_ps if reset_ps and n == len(stimuli) else 40001
            issue = not pending and valid and not offer_stall and stop > 5000
            done = bool(pending or (issue and stop > receive))
            grant = done and not retire_stall and (not s.request or ready) and stop > 30000
            edge = grant and stop > 40000
            visible = done and stop > 13000
            events = issue, issue and done, grant, grant and stop > 31000, grant and stop > write
            pulses = "".join(str(int(x)) for x in events)
            next_pc = s.pc
            trace = []
            if visible and s.request:
                wr, addr, data = s.request
                trace.append(f"{n} H {wr} {addr:08x} {data if wr else 0:08x}")
            if edge:
                next_pc = s.target if s.target is not None else s.pc + 4
                if s.request:
                    wr, addr, data = s.request
                    trace.append(f"{n} M {wr} {addr:08x} {data:08x}")
                    stats["stores" if wr else "loads"] += 1
                trace.append(f"{n} W {s.pc:08x} {s.word:08x} {int(s.fault)} "
                             f"{s.rd:02x} {s.value:08x} {int(s.target is not None)}")
                stats["retires"] += 1
                stats["faults"] += int(s.fault)
                stats["redirects"] += int(s.target is not None)
                stats["rf_writes"] += int(s.rd != 0)
            elif stop <= 40000:
                next_pc = 0
                trace.append(f"{n} X {stop}")
                stats["cancellations"] += 1
            elif done:
                stats["holds"] += 1
                stats["memory_holds"] += int(bool(s.request))
            else:
                stats["bubbles"] += 1
            stats["slots"] += 1
            stats["issues"] += int(issue)
            trace.insert(0, f"{n} S {s.pc:08x} {pulses} {int(visible)} {next_pc:08x}")
            yield drive, trace
            if stop <= 40000:
                return
            pending = done and not grant
            if edge:
                break
    if reset_ps:
        raise ValueError("reset schedule outlives program")


def fixtures(trial=False):
    stats = Counter()
    image, log = [], []
    names = set()
    for name, words, stimuli, reset_ps in cases(trial):
        if name in names or not name or not words or len(words) > 16384:
            raise ValueError(f"bad image {name}")
        names.add(name)
        slots = list(predict(words, stimuli, reset_ps, stats, trial))
        image.append(f"{name} {len(words)} {len(slots)} {reset_ps}")
        image.extend(f"{word:08x}" for word in words)
        log.append(f"program {name}")
        for drive, trace in slots:
            image.append(" ".join(map(str, drive)))
            log.extend(trace)
    stats["programs"] = len(names)
    return "\n".join([str(len(names)), *image, ""]), "\n".join(log) + "\n", stats


def compare(want, got):
    if got != want:
        case = ""
        for row, (x, y) in enumerate(zip_longest(want.splitlines(True), got.splitlines(True)), 1):
            if x and x.startswith("program "):
                case = x.strip()
            if x != y:
                raise ValueError(f"{case} line {row}: saw {y!r}, expected {x!r}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    projects = ["wave-rv32-pc-only" + timing + mode
                for timing in ("", "-tt") for mode in ("", "-pulses")]
    p.add_argument("--project", choices=projects, required=True)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--generate", action="store_true")
    mode.add_argument("--check", type=Path)
    args = p.parse_args()
    trial = "-tt" in args.project
    image, expected, stats = fixtures(trial)
    generator = "trial" if trial else "compile"
    stem = "pc_tt" if trial else "pc"
    cmd = [sys.executable, "-B", f"surfing/pc_only/{generator}.py", "--out", f"build/rv32_surf/{stem}"]
    if args.generate:
        subprocess.run(cmd, cwd=ROOT, check=True)
        (OUT / f"{stem}.hex").write_text(image)
        return
    subprocess.run([*cmd, "--check"], cwd=ROOT, check=True)
    compare(image, (args.check / f"{stem}.hex").read_text())
    compare(expected, (args.check / "pc.log").read_text())
    print(f"PASS {args.project} " + " ".join(f"{k}={v}" for k, v in sorted(stats.items())))
    print("pc.log sha256", sha256(expected.encode()).hexdigest())


if __name__ == "__main__":
    main()
