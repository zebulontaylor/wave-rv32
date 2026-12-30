"""Count locally sensitized paths to consumed outputs for a CAE program image."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]/"tb"))
from rv32_surf import execute
from compile import generate
from inventory import coverage, footprint
from surfing.lower.prove import validate


def columns(words, width):
    """One Python integer per pair, with one bit per instruction in program order."""
    return [int.from_bytes(bytes((word >> i) & 1 for word in words), "little")
            for i in range(width)]


def evaluate(g, inputs, mask):
    values = list(inputs)
    operands = []
    for node in g["nodes"]:
        pins = [values[i] ^ (mask if inv else 0) for i, inv in zip(node["args"], node["invert"])]
        operands.append(pins)
        match node["op"]:
            case "sbuf":
                y, = pins
            case "sand":
                y = pins[0] & pins[1]
            case "sxor":
                y = pins[0] ^ pins[1]
            case "sxor3":
                y = pins[0] ^ pins[1] ^ pins[2]
            case "smaj":
                a, b, c = pins
                y = (a & b) | (a & c) | (b & c)
            case _:
                raise ValueError(node["op"])
        values.append(y)
    outputs = [values[i] ^ (mask if inv else 0) for i, inv in zip(g["outputs"], g["output_invert"])]
    return outputs, operands


def sensitized(g, operands, sinks):
    """Backtrace a pin only when toggling it alone would change its gate's output."""
    n = len(g["inputs"])
    live = [0]*(n+len(g["nodes"]))
    for i, sink in zip(g["outputs"], sinks, strict=True):
        live[i] |= sink
    for node in reversed(g["nodes"]):
        i = node["id"]
        pins = operands[i-n]
        for j, source in enumerate(node["args"]):
            active = live[i]
            if node["op"] == "sand":
                active &= pins[1-j]
            elif node["op"] == "smaj":
                active &= pins[j-1] ^ pins[j-2]
            live[source] |= active
    return sum(x.bit_count() for x in live[n:]), live[:n]


def analyze(graphs, steps):
    first, bridge, wb = graphs
    ports = first["name"] == "rv32_cut_ports"
    launches, responses, expected, consumed = [], [], [], []
    regs = [0]*32
    bank = 0
    for s in steps:
        operands = (regs[s.word >> 15 & 31] | regs[s.word >> 20 & 31] << 32) if ports else bank
        launches.append(s.pc >> 2 | s.word << 30 | operands << 62)
        load = bool(s.request and s.load)
        store = bool(s.request and not s.load)
        responses.append(s.request[2] if load else 0)
        # Pack the terminal interface in bridge order, then load, address and WB.
        nxt = (s.target if s.target is not None else s.pc+4) >> 2
        enables = 1 << (s.rd-1) if s.rd else 0
        flags = store | int(s.fault) << 1 | int(s.target is not None) << 2 | load << 3
        expected.append(nxt | enables << 30 | (s.request[2] << 61 if store else 0) |
                        s.rd << 93 | flags << 98 | (s.request[1] << 102 if s.request else 0) |
                        s.value << 134)
        consumed.append((1 << 61)-1 | ((1 << 9)-1) << 93 |
                        (0xffffffff << 61 if store else 0) | (0xffffffff << 102 if s.request else 0) |
                        (0xffffffff << 134 if s.rd else 0))
        if s.rd:
            bank ^= (regs[s.rd] ^ s.value) << (32*(s.rd-1))
            regs[s.rd] = s.value

    mask = int.from_bytes(bytes([1])*len(steps), "little")
    primary, p = evaluate(first, columns(launches, len(first["inputs"])), mask)
    address, load = primary[61:93], primary[130]
    other, q = evaluate(bridge, primary[:61]+primary[93:130]+primary[131:], mask)
    data, r = evaluate(wb, [load]+address+columns(responses, 32), mask)
    observe = columns(consumed, 166)
    actual = other+[load]+address+data
    if any((x ^ y) & z for x, y, z in zip(actual, columns(expected, 166), observe, strict=True)):
        raise ValueError("pulse graph disagrees with the sequential instruction model")

    wb_count, wb_sources = sensitized(wb, r, observe[134:])
    relay_count, other_sources = sensitized(bridge, q, observe[:101])
    address_sources = [x | y for x, y in zip(observe[102:134], wb_sources[1:33])]
    main_sinks = (other_sources[:61] + address_sources + other_sources[61:98] +
                  [observe[101]] + other_sources[98:])
    primary_count, _ = sensitized(first, p, main_sinks)
    total = primary_count + relay_count + wb_count
    paid = len(steps)*sum(len(g["nodes"]) for g in graphs)
    return dict(commits=len(steps), sensitized_cell_pulses=total, cell_pulses=paid,
                sensitized_pct=round(100*total/paid, 3))


def report(directory, image, ports):
    generate(directory, "ports" if ports else "full", True, False)
    graphs = [json.loads((directory/(name+".json")).read_bytes())
              for name in ("primary", "bridge", "writeback")]
    for graph in graphs:
        validate(graph)
    source = coverage(directory, ports)
    print(source)
    stats = footprint(graphs)
    print(stats)
    data = image.read_bytes()
    rows = iter(data.decode().splitlines())
    results = {}
    for _ in range(int(next(rows))):
        name, words, commits = next(rows).split()
        steps = list(execute([int(next(rows), 16) for _ in range(int(words))]))
        if len(steps) != int(commits) or name in results:
            raise ValueError(f"invalid image at {name}")
        results[name] = analyze(graphs, steps)
        print(name, results[name], flush=True)
    if next(rows, None) is not None:
        raise ValueError("unexpected trailing image data")
    totals = {key: sum(row[key] for row in results.values())
              for key in ("commits", "sensitized_cell_pulses", "cell_pulses")}
    totals["sensitized_pct"] = round(100*totals["sensitized_cell_pulses"]/totals["cell_pulses"], 3)
    print("all", totals)
    record = dict(image_sha256=sha256(data).hexdigest(), footprint=stats, coverage=source,
                  totals=totals, programs=results)
    (directory/"activity.json").write_text(json.dumps(record, indent=2)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--ports", action="store_true")
    args = parser.parse_args()
    report(args.out, args.image, args.ports)
