"""Match two pairs of SPICE inputs to issue, arithmetic and retirement in VCS."""

from argparse import ArgumentParser
import json
from pathlib import Path

from bench import HERE, WORDS, emit, hd

RECORD = HERE / "inputs.json"
PROGRAM = "independent"


def extract(log):
    """Keep only the instruction records needed to replay the electrical test."""
    text = log.read_text().split(f"program {PROGRAM}\n", 1)[1].split("\nprogram ", 1)[0]
    need = {(cycle + delay, op + str(slot)) for cycle in (11, 12)
            for slot in range(2) for op, delay in [("I", 0), ("A", 1), ("W", 3)]}
    rows = []
    for line in text.splitlines():
        columns = line.split()
        if len(columns) > 1 and columns[0].isdecimal() and (int(columns[0]), columns[1]) in need:
            rows.append(line)
    return rows


def validate(data):
    rows = {tuple(r[:2]): r[2:] for row in data["records"] if (r := row.split())}
    if len(rows) != 12 or data["program"] != PROGRAM:
        raise ValueError("incomplete trace")
    vectors = []
    for n in (11, 12):
        for slot in ("0", "1"):
            issued = rows[str(n), "I" + slot]
            sub, a, b, result = [int(x, 16) for x in rows[str(n+1), "A" + slot]]
            retired = rows[str(n+3), "W" + slot]
            pc, instruction = [int(x, 16) for x in issued[:2]]
            rd = (instruction >> 7) & 31
            op = instruction & 127
            if (issued[2] != "1" or rd == 0 or op not in (0x13, 0x33)
                    or (instruction >> 12) & 7 or sub != (op == 0x33 and (instruction >> 30) & 1)
                    or retired[:3] != [*issued[:2], "0"] or int(retired[3], 16) != rd
                    or int(retired[4], 16) != result or pc != 64 + 4*len(vectors)
                    or (a + (-b if sub else b)) % (1 << 32) != result):
                raise ValueError(f"invalid arithmetic for {issued} -> {retired}")
            vectors.append(((sub << 64) | (b << 32) | a, result))
    if vectors != emit.vectors(WORDS)[:4]:
        raise ValueError(f"wave inputs differ from {WORDS}")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--runs", nargs=2, type=Path, metavar=("CYCLE", "PULSES"))
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    if args.record and not args.runs:
        parser.error("--record requires both VCS runs")
    if args.runs:
        cycle, pulses = [d / "dual.log" for d in args.runs]
        if extract(cycle) != extract(pulses):
            raise ValueError("cycle and pulse evidence differ")
        data = dict(program=PROGRAM, records=extract(pulses),
                    log_sha256=dict(cycle=hd.digest(cycle), pulses=hd.digest(pulses)))
        validate(data)
        if args.record:
            RECORD.write_text(json.dumps(data, indent=2) + "\n")
        if data["records"] != json.loads(RECORD.read_bytes())["records"]:
            raise ValueError("selected instructions changed")
    validate(json.loads(RECORD.read_bytes()))
    print("PASS paired SPICE operands and results agree with four retired instructions")


if __name__ == "__main__":
    main()
