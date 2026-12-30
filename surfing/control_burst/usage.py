"""Count overlapping results that reach retired instructions in the burst trace."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import lzma
from pathlib import Path
import re
import runpy
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tb"))
from rv32_surf_control import compare, execute, schedule, targets
generator = runpy.run_path(str(HERE / "generate.py"))

IMAGE = HERE / "programs.hex.xz"
REPORT = HERE / "usage.json"


def useful(events):
    """Follow a PC value through fetch, ID and EX, discarding killed fetches."""
    pc, decode, ex = (0, None), None, None
    increment, target, link, arithmetic = set(), set(), set(), set()
    cycles = max(events)[0]
    for n in range(1, cycles+1):
        if (n, "E") in events:
            addr, insn, fault, rd, value = events[n+3, "W"]
            if not ex or ex[0] != addr or events[n, "E"][0] != addr:
                raise ValueError(f"PC mismatch on issue {n}")
            if ex[1] is not None:
                origin = ex[1]
                (target if (origin, "C") in events else increment).add(origin)
            if (n, "L") in events and not fault and (rd or (n+2, "M") in events):
                arithmetic.add(n)
            if (n, "C") in events and rd:
                if fault or insn & 127 not in (0x67, 0x6f) or value != (addr+4) & 0xffffffff:
                    raise ValueError(f"bad link on issue {n}")
                link.add(n)
        # The burst that ends at n started just after n-1. A stalled
        # fetch keeps its previous origin even while bursts continue.
        if (n, "K") in events or (n, "R") in events:
            decode = ex = None
            if (n, "R") in events:
                pc = events[n, "U"][0] & ~1, n-1
        elif (n, "S") not in events:
            ex, decode = decode, pc
            pc = (pc[0]+4) & 0xffffffff, n-1

    pairs = (increment & arithmetic) | (link & target)
    commits = sum(code == "W" for _, code in events)
    if len(increment) + len(target) != commits - 1:
        raise ValueError("every retired PC after reset needs one unique source")
    first = increment | link
    second = arithmetic | target
    return dict(cycles=cycles, commits=commits, retired_per_ns=round(commits / (cycles * 6.2), 6),
                sequential=len(increment), link=len(link), data=len(arithmetic), target=len(target),
                sequential_data=len(increment & arithmetic), link_target=len(link & target),
                both=len(pairs), one=len(first ^ second), neither=cycles-len(first | second))


def replay(image, logs=None):
    lines = iter(image.decode().splitlines())
    records = {}
    with ExitStack() as stack:
        if logs:
            scalar = stack.enter_context((logs / "retimed.log").open())
            shared = stack.enter_context((logs / "target.log").open())
        for _ in range(int(next(lines))):
            name, count, commits = next(lines).split()
            rom = [int(next(lines), 16) for _ in range(int(count))]
            steps = list(execute(rom))
            base = schedule(steps, 1)
            events, _, _ = targets(steps, burst=True)
            if logs:
                base = compare(scalar, name, base)
                events = compare(shared, name, events)
            stats = useful(events)
            penalty = sum(s.target is not None for s in steps[:-1])
            if stats["commits"] != int(commits) or stats["cycles"] != max(base)[0] + penalty:
                raise ValueError(f"unexpected burst schedule for {name}")
            stats["retimed_cycles"] = max(base)[0]
            stream = json.dumps(sorted(events.items()), separators=(",", ":")).encode()
            stats["events_sha256"] = sha256(stream).hexdigest()
            records[name] = stats
        if next(lines, None) or logs and (shared.read() or scalar.read()):
            raise ValueError("trailing trace entries")
    return records


def check(logs=None):
    image = (logs / "control.hex").read_bytes() if logs else lzma.decompress(IMAGE.read_bytes())
    programs = replay(image, logs)
    # The testbench starts with two reset edges, a three-edge interrupted
    # jump and another reset. The final reset burst ends after $finish.
    count = sum(p["cycles"]+1 for p in programs.values()) + 5
    files = {"rv32_surf_burst.sv": generator["controller"]().encode(),
             "pair.sv": (HERE / "pair.sv").read_bytes(),
             "rv32_surf_burst_pulses.sv": generator["pulses"]().encode()}
    if logs:
        for name, data in files.items():
            if (logs / name).read_bytes() != data:
                raise ValueError(f"staged {name} differs")
        trace = (logs / "simulation.log").read_text()
        summary = (logs / "summary.log").read_text()
        counts = re.findall(r"^SURF_PAIRS bursts=(\d+) overlap=(\d+)$", trace, re.M)
        if (counts != [(str(count), str(count))] or "Y-2026.03_Full64" not in trace
                or "PASS wave-rv32-burst-pulses " not in summary
                or "Log transfer exit code 0, validation exit code 0" not in summary):
            raise ValueError("missing paired coverage or successful CAE completion")
    return dict(image_sha256=sha256(image).hexdigest(), paired_observations=count,
                inputs_sha256={k: sha256(v).hexdigest() for k, v in files.items()},
                programs=programs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, help="check a downloaded wave-rv32-burst-pulses run")
    parser.add_argument("--record", action="store_true", help="replace the saved image and counts")
    args = parser.parse_args()
    if args.record and not args.run:
        parser.error("--record requires --run")
    data = check(args.run)
    if args.record:
        IMAGE.write_bytes(lzma.compress((args.run / "control.hex").read_bytes(), preset=2))
        REPORT.write_text(json.dumps(data, indent=2) + "\n")
    if json.loads(REPORT.read_bytes()) != data:
        raise ValueError("burst measurements differ from the saved program results")
    for name, stats in data["programs"].items():
        print(f"{name} {stats['both']}/{stats['cycles']} useful pairs, "
              f"{stats['retired_per_ns']:.6f} retired/ns")
    print("PASS paired wave accounting", data["paired_observations"], "burst observations")


if __name__ == "__main__":
    main()
