"""Generate PC-only CAE workloads and check issue, rails, memory and retirement."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
BUILD = ROOT / "build/rv32_surf"
sys.path.insert(0, str(ROOT / "tb"))
from rv32_surf import MASK, compare, execute, image, schedule
from rv32_surf_programs import SEED, branch, directed, imm, jal, mixed, programs, reg, store

# Each tuple specifies instruction validity, issue stall, retirement stall and data grant.
OPEN = (1, 0, 0, 1)
HOLD = (1, 0, 1, 1)
WAIT = (1, 0, 0, 0)
RESET_AT = (849, 900, 2001, 2399, 2751, 2939, 3151, 4251, 4999)


def cases():
    suite = programs()
    image(suite)  # Includes the independent 192-word checksum and access order.
    suite["accumulate"] = (
        [imm("addi", i, i, i) for _ in range(128) for i in range(1, 9)] +
        [reg("add", i, i, i + d) for d in (4, 2, 1) for i in range(1, d + 1)] +
        [store(1, 0, 16)])
    a = imm("addi", 1, 0, 41)
    b = imm("addi", 2, 0, 1)
    sw = store(1, 0, 4)
    lw = imm("lw", 1, 0, 4)
    # Two younger aliases. A faulting writer must release its reservation
    # without destroying the value that a later consumer will read.
    suite["aliases"] = [
        a, b, imm("addi", 2, 0, -5), reg("sub", 1, 1, 2), sw,
        imm("addi", 1, 0, 0), lw, imm("lw", 1, 0, 3), reg("add", 3, 1, 1),
        imm("addi", 0, 3, 2), imm("lw", 0, 0, 4), store(0, 0, 8), store(3, 0, 3),
        imm("addi", 4, 0, 5), imm("addi", 5, 0, 4), branch("bne", 4, 5, 12),
        store(0, 0, 4), lw, jal(6, 8), sw, reg("sub", 7, 6, 3), store(7, 0, 12)]
    for name, words in suite.items():
        for mode in ("reference", "single", "board", "service", "service_single"):
            yield mode, name, words, [], 0

    # Leave the head waiting until the younger slot also contains a result.
    yield "stress", "two_held", suite["aliases"], [OPEN] + [HOLD]*9, 0
    yield "stress", "one_held", [a, sw, lw, b], [OPEN] + [HOLD]*9 + [WAIT]*8, 0
    yield "stress", "load", [lw, sw, lw], [WAIT]*12 + [OPEN]*2 + [WAIT]*7, 0
    yield "stress", "redirect", [a, branch("beq", 0, 0, 12), sw, lw, b], [OPEN]*2 + [HOLD]*11, 0
    rng = Random(SEED ^ 0x5000)
    for name, words in (("mixed", mixed()), ("directed", directed()), ("aliases", suite["aliases"])):
        drives = [(int(rng.randrange(4) != 0), int(rng.randrange(5) == 0),
                   int(rng.randrange(3) == 0), rng.randrange(2)) for _ in range(5*len(words))]
        yield "stress", name, words, drives, 0
    for phase in RESET_AT:
        for name, words in (("pair", [a, b]), ("store", [sw]), ("load", [lw]),
                            ("control", [jal(1, 8), sw])):
            yield "reset", f"{name}_{phase}", words, [OPEN, OPEN], phase
    yield "reset", "both_held", [a, b], [OPEN, HOLD, HOLD, HOLD], 4999
    yield "reset", "store_held", [a, sw], [OPEN, OPEN, WAIT, WAIT], 4999
    yield "reset", "load_held", [a, lw], [OPEN, OPEN, WAIT, OPEN], 4251
    yield "stress", "restart", [b, store(1, 0, 4), lw], [], 0


def tag(word):
    opcode = word & 127
    rd = word >> 7 & 31 if opcode in (0x33, 0x13, 3, 0x67, 0x6f, 0x37, 0x17) else 0
    ra = word >> 15 & 31 if opcode in (0x33, 0x13, 3, 0x23, 0x63, 0x67) else 0
    rb = word >> 20 & 31 if opcode in (0x33, 0x23, 0x63) else 0
    return (1 << rd) >> 1, ((1 << ra) | (1 << rb)) >> 1, opcode in (3, 0x23, 0x63, 0x67, 0x6f)


def useful(s):
    return not s.fault and bool(s.rd or s.request or s.word & 127 in (0x63, 0x67, 0x6f))


def transpose(words, width):
    """Pack one bit from each launch into a Python integer, first launch in bit 0."""
    rows = (f"{w:0{width}b}" for w in reversed(words))
    return [int("".join(column), 2) for column in zip(*rows)][::-1]


def rail_levels(graph, words, service):
    """Evaluate the Boolean cone in parallel across launches, independent of HDL delays."""
    gates = dict(sbuf=lambda a: a, sand=lambda a, b: a & b, sxor=lambda a, b: a ^ b,
                 smaj=lambda a, b, c: (a & b) | ((a | b) & c))
    values = transpose(words, len(graph["inputs"]))
    levels = {0: values.copy(), 56: []} if service else {5: [], 50: []}
    mask = (1 << len(words)) - 1
    for node in graph["nodes"]:
        if node["level"] > (56 if service else 50):
            break
        args = [~values[p] if inv else values[p] for p, inv in zip(node["args"], node["invert"])]
        v = gates[node["op"]](*args) & mask
        values.append(v)
        if node["level"] in levels:
            levels[node["level"]].append(v)
    return [transpose(columns, len(words)) for columns in levels.values()]


def predict(rom, mode, stimuli, phase, graph=None):
    """Separate sequential semantics from the two-slot reservation protocol."""
    steps = list(execute(rom))
    if mode == "reference":
        events = schedule(steps, 0)
        return [OPEN]*max(events)[0], events, {}
    service = mode.startswith("service")
    single = mode.endswith("single")
    pc = head = issued = regs = 0
    slots, drives, wave = [], [], {}
    events, waits = {}, Counter()
    while issued < len(steps) or slots:
        n = len(drives) + 1
        if n > len(steps)*12 + len(stimuli):
            raise ValueError("schedule did not drain")
        valid, stall, hold, ready = stimuli[n-1] if n <= len(stimuli) else OPEN
        valid = int(valid and pc < 4*len(rom) and not (single and slots))
        if service and slots and slots[0][1].request and slots[0][2] == n-1:
            ready = 0
        drives.append((valid, stall, hold, ready))
        stop = phase if phase and n == len(stimuli) else 5001
        occupied = sum(1 << slot for slot, _, _ in slots)
        completed = sum(1 << slot for slot, _, t in slots if t < n-1)
        busy = sum(tag(s.word)[0] for _, s, _ in slots)
        locked = any(tag(s.word)[2] for _, s, _ in slots)
        dest, src, serial = tag(rom[pc//4]) if valid else (0, 0, False)
        raw, waw = bool(src & busy), bool(dest & busy)
        events[n, "S"] = (pc, head, occupied, completed, busy, int(locked), int(raw), int(waw))
        reason = next((label for flag, label in (
            (issued == len(steps), "drain"), (single and slots, "single"),
            (not valid, "instruction"), (stall, "stall"), (locked, "serial"),
            (len(slots) == 2, "full"), (raw and waw, "raw_waw"), (raw, "raw"), (waw, "waw"))
            if flag), None)
        launch = not reason and stop > 850
        if launch:
            step = steps[issued]
            if step.pc != pc:
                raise ValueError("fetch diverged from sequential PC")
            slot = head ^ len(slots)
            events[n, "I"] = (slot, pc, step.word)
            wave[n] = (regs << 62) | (step.word << 30) | (pc >> 2)
            slots.append((slot, step, n))
            issued += 1
            occupied |= 1 << slot
            busy |= dest
            if not serial:
                pc += 4
        elif reason:
            waits[reason] += 1
        events[n, "A"] = (occupied, busy) if stop > 2000 else (0, 0)
        completed = sum(1 << slot for slot, _, t in slots if t < n)
        done = bool(completed >> head & 1)
        events[n, "D"] = (completed, int(done)) if stop > 2800 else (0, 0)
        grant = False
        if done:
            _, first, _ = slots[0]
            if first.request and stop > 2800:
                wr, addr, data = first.request
                events[n, "H"] = (wr, addr, data if wr else 0)
            grant = not hold and (not first.request or ready)
            if grant and stop > 5000:
                events[n, "W"] = (first.pc, first.word, int(first.fault), first.rd,
                                   first.value, int(first.target is not None))
                if tag(first.word)[2]:
                    pc = first.target if first.target is not None else first.pc + 4
                if first.request:
                    events[n, "M"] = first.request
                if first.rd:
                    shift = (first.rd-1)*32
                    regs = (regs & ~(MASK << shift)) | first.value << shift
                slots.pop(0)
                head ^= 1
        if stop <= 5000:
            events[n, "X"] = (stop,)
            pc = 0
        events[n, "E"] = (pc, int(launch), int(n-1 in wave and stop > 2400),
                          *(int(grant and stop > t) for t in (2940, 3300, 4250)))
        if stop <= 5000:
            break
    if phase and (len(drives), "X") not in events:
        raise ValueError("reset after program drained")
    pairs = [n for n in wave if n-1 in wave and not ((n, "X") in events and phase < 2000)]
    if graph is not None and pairs:
        launches = list(wave)
        young, old = rail_levels(graph, list(wave.values()), service)
        probes = dict(zip(launches, zip(young, old)))
        for n in pairs:
            events[n, "P"] = (probes[n-1][1], probes[n][0])
    return drives, events, dict(waits)


def summarize(events, steps, mode):
    counts = Counter(kind for _, kind in events)
    cycles = max(events)[0]
    issued = sorted(n for n, k in events if k == "I")
    retired = sorted(n for n, k in events if k == "W")
    if mode == "reference":
        issued = [n-2 for n in retired]  # EX through MEM, WB frees the entry.
    in_flight = Counter()
    useful_flight = Counter()
    by_cycle = {}
    for j, n in enumerate(issued):
        step = steps[j]
        by_cycle[n] = step
        end = retired[j] if j < len(retired) else cycles
        if mode != "reference":
            end += 1  # The boundary ending this slot accepts the retirement.
        in_flight.update(range(n, end))
        if useful(step):
            useful_flight.update(range(n, end))
    stats = dict(cycles=cycles, launched=len(issued), retired=len(retired),
                 useful=sum(useful(s) for s in steps[:len(retired)]),
                 requests=counts["M"], faults=sum(s.fault for s in steps[:len(retired)]),
                 redirects=sum(s.target is not None for s in steps[:len(retired)]),
                 peak=max(in_flight.values(), default=0), mean=round(sum(in_flight.values())/cycles, 6),
                 useful_peak=max(useful_flight.values(), default=0),
                 useful_mean=round(sum(useful_flight.values())/cycles, 6),
                 ipc=round(len(retired)/cycles, 6))
    if mode == "reference":
        return dict(stats, stalls=counts["S"])
    pairs = [(by_cycle[n-1], by_cycle[n]) for n, k in events if k == "P"]
    live = [(a, b) for a, b in pairs if useful(a) and useful(b)]
    stats.update(overlaps=len(pairs), useful_overlaps=len(live),
                 arithmetic_overlaps=sum(bool(a.launch and b.launch) for a, b in live),
                 control_overlaps=sum(b.word & 127 in (0x63, 0x67, 0x6f) for _, b in live),
                 holds=counts["D"]-len(retired)-sum(not v[1] for (_, k), v in events.items() if k == "D"),
                 memory_holds=counts["H"]-counts["M"], cancelled=len(issued)-len(retired))
    return stats


def fixtures(suite):
    lines = [str(len(suite))]
    for mode, name, rom, stimuli, phase in suite:
        drives, _, _ = predict(rom, mode, stimuli, phase)
        lines.append(f"{mode}_{name} {int(mode == 'reference')} {int(mode.startswith('service'))} {len(rom)} {len(drives)} {phase}")
        lines.extend(f"{word:08x}" for word in rom)
        if mode != "reference":
            lines.extend(" ".join(map(str, drive)) for drive in drives)
    return "\n".join(lines) + "\n"


def check(logs, suite, project):
    graph = json.loads((BUILD/"state/primary.json").read_bytes())
    report = dict(project=project, seed=SEED, period_ps=5000, sample_ps=2000, rx_ps=2234,
                  service=dict(period_ps=6350, sample_ps=3520, rx_ps=3534, fetch_ps=2500),
                  clang=subprocess.check_output(["clang", "--version"], text=True).splitlines()[0],
                  hashes={name: sha256((logs/name).read_bytes()).hexdigest()
                          for name in ("board.hex", "board.log", "service.log", "pc_board_pulses.sv")},
                  runs={}, witnesses={})
    with (logs/"board.log").open() as normal, (logs/"service.log").open() as service:
        for mode, name, rom, stimuli, phase in suite:
            drives, expected, waits = predict(rom, mode, stimuli, phase, graph)
            trace = service if mode.startswith("service") else normal
            observed = compare(trace, f"{mode}_{name}", expected)
            steps = list(execute(rom))
            stats = summarize(observed, steps, mode)
            if mode != "reference":
                stats["issue_waits"] = waits
                stats["stalls"] = sum(waits.values()) - waits.get("drain", 0)
                stats["retire_stalls"] = sum(v[1] and drives[n-1][2] for (n, k), v in observed.items() if k == "D")
                stats["data_waits"] = sum(not drives[n-1][2] and not drives[n-1][3]
                                          for n, k in observed if k == "H")
            if name == "accumulate":
                stores = [v[-1] for (_, k), v in observed.items() if k == "M" and v[-3]]
                if stores != [128*36]:
                    raise ValueError("incorrect accumulation checksum")
            report["runs"].setdefault(mode, {})[name] = stats
            if mode == "board":
                for (n, k), rails in observed.items():
                    if k != "P":
                        continue
                    pair = [observed[i, "I"] for i in (n-1, n)]
                    kind = "control" if pair[1][2] & 127 == 0x63 else "accumulate" if name == "accumulate" else ""
                    if kind and kind not in report["witnesses"]:
                        report["witnesses"][kind] = dict(program=name, slot=n, launches=pair,
                            older_t50=f"{rails[0]:x}", younger_t5=f"{rails[1]:x}")
            if mode != "reset":
                print(mode, name, " ".join(f"{k}={v}" for k, v in stats.items()))
        if normal.read() or service.read():
            raise ValueError("unexpected trailing event")
    runs = report["runs"]
    board = runs["board"]
    if (board["independent"]["overlaps"] != 10255 or board["dependency"]["overlaps"]
            or board["accumulate"]["useful_overlaps"] < 1023
            or not board["aliases"]["issue_waits"].get("waw")
            or set(report["witnesses"]) != {"accumulate", "control"}
            or any(r["peak"] != 1 or r["overlaps"] for r in runs["single"].values())
            or {r["cancelled"] for r in runs["reset"].values()} != {1, 2}):
        raise ValueError("missing scoreboard test coverage")
    (logs/"board.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"PASS {project} {len(suite)} cases, board.log SHA256 {report['hashes']['board.log']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", choices=("wave-rv32-pc-board-pulses",), required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--generate", action="store_true")
    action.add_argument("--check", type=Path)
    args = parser.parse_args()
    cmd = [sys.executable, "-B", "surfing/pc_board/compile.py", "--out", BUILD/"pc_board"]
    subprocess.run(cmd + (["--check"] if args.check else []), cwd=ROOT, check=True)
    suite = list(cases())
    text = fixtures(suite)
    if args.generate:
        path = BUILD/"board.hex"
        if path.resolve() != path:
            parser.error(f"linked output {path}")
        path.write_text(text)
    else:
        if (args.check/"board.hex").read_bytes() != text.encode():
            parser.error("staged board.hex differs from generator")
        check(args.check, suite, args.project)


if __name__ == "__main__":
    main()

