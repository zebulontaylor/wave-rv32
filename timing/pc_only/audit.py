"""Check actual mapped pins, including every sink on the PC clock."""
from collections import Counter, defaultdict
from functools import cache
from graphlib import TopologicalSorter
import re
from transfer import BANKS


STORAGE = {"dfxtp_1", "dlrtp_1", "dlxtp_1"}
PHASES = ("ack", "drop", "offer", "send", "receive", "decide", "return_word", "write_window")


def verify(net, lib, layout=BANKS):
    text = lib.read_text()
    modules = {name: body for name, body in re.findall(
        r'^    cell \("sky130_fd_sc_hd__(\w+)"\) \{(.*?)^    \}', text, re.M | re.S)}
    cells, nets, ports = net["cells"], net["netnames"], net["ports"]
    sinks = defaultdict(list)
    drivers = {}
    q = {}
    comb = {}
    kind = {}
    for name, cell in cells.items():
        if cell["type"] == "$scopeinfo":
            continue
        key = kind[name] = cell["type"].removeprefix("sky130_fd_sc_hd__")
        body = modules[key]
        if bool(re.search(r"^        (?:ff|latch) \(", body, re.M)) != (key in STORAGE):
            raise ValueError(f"unknown sequential cell {key}")
        pins = cell["connections"]
        inputs = []
        outputs = []
        for pin, (bit,) in pins.items():
            if cell["port_directions"][pin] == "input":
                sinks[bit].append((name, pin))
                inputs.append(bit)
            else:
                if bit in drivers:
                    raise ValueError("duplicate driver")
                drivers[bit] = name
                outputs.append(bit)
        if key in STORAGE:
            q[pins["Q"][0]] = name
        else:
            comb.update({b: inputs for b in outputs})
    tuple(TopologicalSorter(comb).static_order())

    @cache
    def cap(key, pin):
        block = modules[key].split(f'        pin ("{pin}") {{', 1)[1].split("\n        }", 1)[0]
        return float(re.search(r"^            capacitance : ([.\d]+);", block, re.M)[1]) * 1000

    def load(bit):
        return round(sum(cap(kind[c], p) for c, p in sinks[bit]), 6)

    def bits(key):
        return nets[key]["bits"]

    banks = {k: [q[b] for b in bits(k)] for k in layout}
    if set(q) != {b for k in layout for b in bits(k)} or len(q) != sum(layout.values()):
        raise ValueError("extra, missing or shared state")
    clock, = bits("clk")
    if (set(sinks[clock]) != {(x, "CLK") for x in banks["execute_pc"]} or
            any(clock in p["bits"] for p in ports.values() if p["direction"] == "output")):
        raise ValueError("global clock escapes PC")
    if bits("imem_addr") != ["0", "0"] + bits("execute_pc"):
        raise ValueError("unexpected PC alignment")
    detail = {}
    roles = {}
    for bank, count in layout.items():
        target = ("dfxtp_1" if bank == "execute_pc" else
                  "dlxtp_1" if bank in ("effects", "commit_insn", "commit_data",
                                       "tag0", "tag1", "effects0", "effects1") else "dlrtp_1")
        if len(banks[bank]) != count or any(kind[c] != target for c in banks[bank]):
            raise ValueError(f"mistyped bank {bank}")
        detail[bank] = dict(bits=count, cell=target)
        for b in bits(bank):
            roles[b] = bank

    @cache
    def cone(bit):
        if bit not in comb:
            return frozenset((bit,))
        return frozenset().union(*(cone(b) for b in comb[bit]))

    labels = {b: k for k, port in ports.items() if port["direction"] == "input" for b in port["bits"]}
    labels.update(roles)
    for role, names in banks.items():
        deps = defaultdict(set)
        for c in names:
            for pin, (b,) in cells[c]["connections"].items():
                if pin != "Q":
                    deps[pin].update(labels.get(w, str(w)) for w in cone(b))
        detail[role]["drivers"] = {p: sorted(v) for p, v in sorted(deps.items())}
    rf = banks["execute_regs"]
    pins = [cells[c]["connections"] for c in rf]
    row = Counter(c["GATE"][0] for c in pins)
    col = Counter(c["D"][0] for c in pins)
    if sorted(row.values()) != [32] * 31 or sorted(col.values()) != [31] * 32:
        raise ValueError("wrong row or column driver topology")
    for i, p in enumerate(pins):
        expected_gate = {bits("accepted")[0], bits("write_window")[0]}
        if "effects" in layout:
            expected_gate.add(bits("effects")[30 + i // 32])
            data = bits("commit_data")[i % 32]
        else:
            expected_gate.update({bits("head")[0], bits("reset")[0], bits("effects0")[30 + i // 32],
                                  bits("effects1")[30 + i // 32]})
            data = bits("writeback_one")[i % 32]
        if (cone(p["D"][0]) != {data} or cone(p["GATE"][0]) != expected_gate or
                cone(p["RESET_B"][0]) != {bits("reset")[0]}):
            raise ValueError(f"unexpected source on RF bit {i}")
    for b in bits("execute_regs"):
        if sinks[b]:
            raise ValueError("RF Q bypasses pulse boundary")
    loads = {k: load(bits(k)[0]) for k in ("clk", "reset", *PHASES)}
    loads.update(row_gate=load(next(iter(row))), data_column=load(next(iter(col))))
    return banks, dict(storage=detail, total=len(q), direct_clock_sinks=len(sinks[clock]),
                       pin_load_ff=loads, combinational_cells=len(comb))
