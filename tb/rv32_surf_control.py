"""Compare speculative target launches and delayed redirects with the retimed controller."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

from rv32_surf import MASK, compare, execute, image, launch_log, metrics, schedule, signed
from rv32_surf_programs import branch, imm, jal, programs, reg, store


def jumps():
    words = [
        # All three untaken branches still request their candidate targets.
        branch("bne", 0, 0, -4096), branch("bltu", 0, 0, 4094),
        branch("blt", 0, 0, -4), branch("beq", 0, 0, 12),
        store(0, 0, 0), jal(1, 12),
        # Misaligned taken branches and jumps fault without killing the next ID.
        branch("beq", 0, 0, 2), jal(2, 1048574), jal(3, -1048574),
        imm("jalr", 4, 0, 2), imm("jalr", 5, 0, 3), branch("bne", 0, 0, -2),
    ]
    # Each transfer skips the following store and jump. Bit zero is ignored.
    wrong = [store(0, 0, 0), jal(1, 28)]
    for skew in (0, 1):
        for disp in (-2048, 2047, 0):
            target = 4*(len(words) + 5)
            base = target + skew - disp
            upper = (base + 2048) & 0xfffff000
            words += [upper | (6 << 7) | 0x37, imm("addi", 6, 6, base-upper),
                      imm("jalr", 7, 6, disp), *wrong]
        target = 4*(len(words) + 6)
        words += [imm("addi", 6, 0, target + skew), store(6, 0, 24),
                  imm("lw", 6, 0, 24), imm("jalr", 7, 6, 0), *wrong]
        target = 4*(len(words) + 5)
        words += [imm("addi", 6, 0, target + skew), imm("lw", 6, 0, 2),
                  imm("jalr", 7, 6, 0), *wrong]
    # A load can delay the comparison until after the target has returned.
    words += [imm("lw", 1, 0, 4), branch("bne", 1, 0, 12), *wrong,
              imm("lw", 2, 0, 4), branch("bne", 2, 1, 12),
              store(1, 0, 3), reg("sub", 1, 2, 1), branch("beq", 1, 0, 12),
              *wrong, imm("addi", 3, 7, -4)]
    return words


def suite():
    tests = programs(extended=True)
    tests["control_adversarial"] = jumps()
    tests["untaken"] = [branch("bne", 0, 0, -4)] * 256
    tests["taken"] = [branch("beq", 0, 0, 12), store(0, 0, 8), jal(1, 12)] * 256
    tests["jump"] = [jal(1, 12), store(0, 0, 4), jal(1, 12)] * 256
    tests["indirect"] = [imm("addi", 1, 0, -4)] + [
        imm("jalr", 1, 1, 20), store(0, 0, 4), jal(1, 12)] * 256
    nop = imm("addi", 0, 0, 0)
    tests["store_path"] = [imm("addi", 16, 0, 16), nop, nop, store(16, 0, 0), store(17, 0, 0)]
    tests["load_path"] = [
        imm("addi", 4, 0, 13), imm("lw", 4, 0, 1), imm("jalr", 0, 4, 3), store(16, 0, 4),
        imm("addi", 4, 0, 33), store(4, 0, 0), imm("lw", 4, 0, 0), imm("jalr", 0, 4, 3),
        store(16, 0, 4), imm("lw", 5, 0, 0)]
    return tests


def relative(insn):
    if insn & 127 == 0x6f:
        return signed((insn >> 31 << 20) | (insn & 0xff000) |
                      (insn >> 9 & 0x800) | (insn >> 20 & 0x7fe), 21)
    return signed((insn >> 31 << 12) | (insn << 4 & 0x800) |
                  (insn >> 20 & 0x7e0) | (insn >> 7 & 30), 13)


LOGIC = {3:"sll", 4:"slt", 5:"sltu", 6:"xor", 7:"srl", 8:"sra", 9:"or", 10:"and", 11:"lui",
         15:"beq", 16:"bne", 17:"blt", 18:"bge", 19:"bltu", 20:"bgeu"}


def logic(step, regs):
    """Return operation code, raw launch words and expected output even for rd=x0."""
    word = step.word
    op, f3 = word & 127, word >> 12 & 7
    a, b = (regs[src] for src in step.sources)
    if op == 0x37:
        return 11, 0, word & 0xfffff000, word & 0xfffff000
    if op == 0x63 and f3 not in (2, 3):
        code = (15, 16, 0, 0, 17, 18, 19, 20)[f3]
        return code, a, b, int(step.fault or step.target is not None)
    if step.fault or op not in (0x33, 0x13) or f3 == 0:
        return None
    if op == 0x13:
        b = signed(word >> 20, 12) & MASK
    code = (0, 3, 4, 5, 6, 8 if word & (1<<30) else 7, 9, 10)[f3]
    result = {3:a << (b & 31), 4:int(signed(a) < signed(b)), 5:int(a < b), 6:a ^ b,
              7:a >> (b & 31), 8:signed(a) >> (b & 31), 9:a | b, 10:a & b}[code]
    return code, a, b, result & MASK


def targets(steps, wide=False, burst=False):
    """Predict interlocks and redirect bubbles from availability, not RTL tags."""
    events, meta = {}, {}
    registers, writers, ready = [0]*32, [-4]*32, [0]*32
    classes = Counter()
    cycle = 3
    for step in steps:
        word, pc = step.word, step.pc
        op, f3 = word & 127, word >> 12 & 7
        branch_op = op == 0x63 and f3 not in (2, 3)
        indirect = op == 0x67 and f3 == 0
        jump = op == 0x6f or indirect
        # ID launches before the first EX attempt, even if a hazard later holds EX.
        if (branch_op or op == 0x6f) and not burst:
            meta[cycle-1] = pc, "pc", pc, relative(word)
        a, b = step.sources
        while max(ready[a], ready[b]) > cycle:
            events[cycle, "S"] = (pc, int(ready[a] > cycle), int(ready[b] > cycle))
            cycle += 1
        n = cycle
        ages = [n-writers[src] for src in step.sources]
        events[n, "E"] = (pc, *(1 << (age-1) if age <= 3 else 0 for age in ages))
        events[n+3, "W"] = (pc, word, int(step.fault), step.rd, step.value)
        if step.request:
            events[n+2, "M"] = (pc, *step.request)
        alu = (0, pc, 4) if wide and jump else step.launch
        operation = logic(step, registers)
        if alu:
            sub, x, y = alu
            events[n, "L"] = (pc, sub, x, y)
            events[n+2, "V"] = ((x-y if sub else x+y) & MASK,)
        if wide and operation:
            code, x, y, result = operation
            events[n, "O"] = (pc, code, x, y)
            events[n+2, "Q"] = (result,)
        if wide and branch_op:
            events[n+1, "B"] = events[n+2, "B"] = ()
        if step.target is not None:
            if indirect:
                meta[n] = pc, "jalr", registers[a], signed(word >> 20, 12)
            elif burst:
                meta[n] = pc, "pc", pc, relative(word)
            decision = n+2 if wide and branch_op else n
            redirect = n+1 if burst else n+2 if indirect or wide and branch_op else n+1
            events[decision, "K"] = ()
            events[redirect, "R"] = ()
            events[redirect+1, "T"] = (step.target,)
            cycle = redirect+3
        else:
            cycle = n+3 if wide and branch_op else n+1
        if step.rd:
            registers[step.rd] = step.value
            writers[step.rd] = n
            ready[step.rd] = n + (3 if step.load else 2 if alu or wide else 1)
        elif step.load and step.fault and (word >> 7 & 31):
            ready[word >> 7 & 31] = n+2
        # Ignore faults and discarded x0 arithmetic when counting useful instructions.
        if not step.fault and (step.rd or step.request or branch_op or jump):
            if operation:
                name = LOGIC[operation[0]]
                path = "logic" if wide else "plain"
            elif jump:
                name = "jalr" if indirect else "jal"
                path = "scalar" if wide else "plain"
            else:
                name = {3:"lw", 0x23:"sw", 0x17:"auipc", 0x13:"addi"}.get(op, "sub" if alu[0] else "add")
                path = "scalar"
            classes[f"{path}.{name}"] += 1
    for n, (_, _, base, offset) in meta.items():
        events[n, "C"] = (base, offset & MASK)
        events[n+(1 if burst else 2), "U"] = ((base+offset) & MASK,)
    return events, meta, dict(sorted(classes.items()))


def export(events, meta, burst):
    for n in range(1, max(events)[0]+1):
        if n in meta:
            pc, source, _, _ = meta[n]
            a, b = events[n, "C"]
            y, = events[n+(1 if burst else 2), "U"]
            yield f"{n} 0 {a:08x} {b:08x} {y:08x} 1 {pc:08x} {source} imm\n"
        else:
            yield f"{n} 0 00000000 00000000 00000000 0 00000000 - -\n"


def state_check(path, tests, summary):
    # The single-state controller performs memory and WB on its active edge.
    with (path / "state.log").open() as trace:
        for name, rom in tests.items():
            steps = list(execute(rom))
            events = {}
            for n, step in enumerate(steps, 1):
                events[n, "W"] = (step.pc, step.word, int(step.fault), step.rd, step.value)
                if step.request:
                    events[n, "M"] = (step.pc, *step.request)
                if step.target is not None:
                    events[n, "R"] = ()
                    if n < len(steps):
                        events[n+1, "T"] = (step.target,)
            stats = metrics(compare(trace, name, events), 0)
            stats["flushed"] = 0
            summary["programs"][name] = stats
            print(name, *(f"{key}={value}" for key, value in stats.items()))
        if trace.read():
            raise ValueError("unexpected state events")
    (path / "control.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"PASS {summary['project']} all memory, retirement and redirect events")


def check(path, project):
    tests = suite()
    wide = project.startswith(("wave-rv32-ops", "wave-rv32-fast"))
    burst = project.startswith("wave-rv32-burst")
    data = (path / "control.hex").read_bytes()
    if data != image(tests).encode():
        raise ValueError("control image changed")
    summary = dict(project=project, image_sha256=sha256(data).hexdigest(), programs={})
    if project.startswith("wave-rv32-state"):
        return state_check(path, tests, summary)
    logic_inputs = []
    pulses = [(0, 0, 0)]  # JALR interrupted by reset
    with (path / "retimed.log").open() as plain, (path / "target.log").open() as target:
        for name, words in tests.items():
            steps = list(execute(words))
            base = compare(plain, name, schedule(steps, 1))
            events, meta, classes = targets(steps, wide, burst)
            seen = compare(target, name, events)
            stats = metrics(seen, 1)
            stats["retimed_cycles"] = metrics(base, 1)["cycles"]
            stats["target_launches"] = len(meta)
            stats["simultaneous"] = sum((n, "L") in seen for n in meta)
            stats["jalr"] = sum(tag == "jalr" for _, tag, _, _ in meta.values())
            stats["logic_launches"] = sum(k == "O" for n, k in seen)
            stats["branch_wait"] = sum(k == "B" for n, k in seen)
            stats["useful"] = sum(classes.values())
            stats["classes"] = classes
            stats["concurrent_target"] = sum((n, "O") in seen or (n, "L") in seen for n in meta)
            if wide:
                lines = []
                for n in range(1, stats["cycles"]+1):
                    if (n, "O") in seen:
                        pc, code, a, b = seen[n, "O"]
                        result, = seen[n+2, "Q"]
                        logic_inputs.append((b<<37) | (a<<5) | code)
                        lines.append(f"{n} 1 {code:02x} {a:08x} {b:08x} {result:08x} {pc:08x}\n")
                    else:
                        lines.append(f"{n} 0 00 00000000 00000000 00000000 00000000\n")
                (path / f"logic_{name}.log").write_text("".join(lines))
            # A final jump out of the image has no younger instruction to delay.
            penalty = sum(2 if not burst and s.word & 127 == 0x67 else 1
                          for s in steps[:-1] if s.target is not None)
            if not wide and stats["cycles"] != stats["retimed_cycles"] + penalty:
                raise ValueError(f"unexpected redirect penalty in {name}")
            summary["programs"][name] = stats
            print(name, *(f"{k}={v}" for k, v in stats.items() if k != "classes"))
            (path / f"launch_1_{name}.log").write_text("".join(launch_log(seen, 1)))
            (path / f"target_{name}.log").write_text("".join(export(seen, meta, burst)))
            pulses.extend((*seen[n, "C"], *seen[n+(1 if burst else 2), "U"]) for n in sorted(meta))
        if plain.read() or target.read():
            raise ValueError("unexpected trailing events")
    if wide and project.endswith("-pulses"):
        matches = re.findall(r"^SURF_CONE name=rv32_surf_logic issue=(\d+) tx_ps=\d+ word=(\w+)$",
                             (path / "simulation.log").read_text(), re.MULTILINE)
        actual = [(int(i), int(word, 16)) for i, word in matches]
        if actual != list(enumerate(logic_inputs, 1)):
            raise ValueError(f"logic TX mismatch: {len(actual)} vs {len(logic_inputs)} inputs")
        print(f"Checked {len(actual)} timed logic operands")
    if not burst and project.endswith("-pulses"):
        rows = re.findall(r"^SURF_TARGET issue=(\d+) edge_ps=(\d+) tx_ps=(\d+) sample_ps=(\d+) "
                          r"base=(\w+) offset=(\w+) sum=(\w+)$",
                          (path / "simulation.log").read_text(), re.MULTILINE)
        last = 0
        for i, (row, expected) in enumerate(zip(rows, pulses, strict=True), 1):
            seq, edge, tx, sample = map(int, row[:4])
            if (seq != i or not last < edge < tx < sample or
                    tuple(int(v, 16) for v in row[4:]) != expected):
                raise ValueError(f"wrong target pulse {i}: {row}")
            last = sample
        print(f"Checked {len(rows)} timed control targets")
    (path / "control.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"PASS {project} issue, forwarding, kills, targets, memory and retirement")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--generate", type=Path)
    mode.add_argument("--check", type=Path)
    parser.add_argument("--project", required=True, choices=tuple("wave-rv32-"+kind+suffix for kind in ("control", "ops", "burst", "fast", "state") for suffix in ("", "-pulses")))
    args = parser.parse_args()
    if args.generate:
        if args.generate.absolute() != args.generate.resolve():
            parser.error("refusing linked program path")
        args.generate.parent.mkdir(parents=True, exist_ok=True)
        args.generate.write_text(image(suite()))
    else:
        check(args.check, args.project)
