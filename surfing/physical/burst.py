"""Extract consecutive ADD/SUB operands and answers from a CAE processor launch trace."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import json

HERE = Path(__file__).resolve().parent
MASK = (1 << 32) - 1


def evaluate(word):
    if not 0 <= word < 1 << 65:
        raise ValueError("operand outside the 65-bit launch bank")
    a, b = word & MASK, (word >> 32) & MASK
    return (a - b if word >> 64 else a + b) & MASK


def vectors(rows):
    words = []
    previous = 0
    for row in rows:
        cycle, sub, a, b, answer, valid, pc, _, _ = row.split()
        if valid != "1" or (previous and int(cycle) != previous + 1):
            raise ValueError("expected consecutive valid launches")
        if sub not in ("0", "1") or not all(0 <= int(x, 16) <= MASK for x in (a, b)):
            raise ValueError("invalid operand width")
        word = int(sub) << 64 | int(b, 16) << 32 | int(a, 16)
        if evaluate(word) != int(answer, 16):
            raise ValueError(f"arithmetic mismatch on cycle {cycle} at PC {pc}")
        words.append(f"{word:017x} {int(answer, 16):08x}\n")
        previous = int(cycle)
    return "".join(words)


def extract(path, count=6):
    data = path.read_bytes()
    lines = data.decode().splitlines()
    start = next(i for i, line in enumerate(lines) if line.split()[5] == "1")
    rows = lines[start:start + count]
    if len(rows) != count:
        raise ValueError("truncated burst")
    return dict(trace=path.name, sha256=sha256(data).hexdigest(), rows=rows)


def targets(rows):
    for row in rows:
        _, sub, a, _, _, _, pc, op_a, op_b = row.split()
        if (sub, a, op_a, op_b) != ("0", pc, "pc", "imm"):
            raise ValueError("expected consecutive PC-relative target additions")
    return vectors(rows)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--control", action="store_true", help="read the first four target launches")
    parser.add_argument("--fast", type=Path, help="also check the fast controller's scalar trace")
    args = parser.parse_args()
    if args.control:
        if args.fast:
            parser.error("compare fast scalar launches with the independent program")
        name = "control"
        block = extract(args.trace, 4)
        words = targets(block["rows"])
    else:
        name = "cpu"
        block = extract(args.trace)
        pair = extract(args.trace.with_name("launch_1_independent.log"), 2)
        if vectors(block["rows"][:2]) != vectors(pair["rows"]):
            raise SystemExit("first CPU operands differ at latencies 1 and 3")
        block["one_cycle"] = pair
        if args.fast and pair != extract(args.fast, 2):
            raise SystemExit("different one-cycle scalar launch stream on the fast controller")
        two = extract(args.trace.with_name("launch_2_independent.log"))
        if vectors(block["rows"]) != vectors(two["rows"]):
            raise SystemExit("CPU operands differ at latencies 2 and 3")
        block["two_cycles"] = two
        words = vectors(block["rows"])
    files = {name + ".hex": words, name + ".json": json.dumps(block, indent=2) + "\n"}
    for filename, text in files.items():
        path = HERE / filename
        if args.write:
            path.write_text(text)
        elif text != path.read_text():
            raise SystemExit(f"trace differs from {filename}")
    print(words, end="")


if __name__ == "__main__":
    main()
