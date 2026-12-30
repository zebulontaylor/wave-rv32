"""Audit a connected RV32 burst against its slow edges, internal pulses and returns."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import bench
import operands
from surfing.dot8.measure import Measurements, margins
from surfing.extracted import check
from surfing.reference.measure import energy
from surfing.tile import trace
from surfing.tile.measure import span

REPORT = bench.HERE / "results.json"
PILOT = bench.HERE / "pilot.json"


def pilot(work):
    """Check the first two rising edges with a lumped adder and an active selector."""
    d = bench.design(pilot=True)
    if (work / "run.sp").read_text() != d["deck"]:
        raise ValueError("pilot netlist changed")
    t, s = trace.read_raw(work / "trace.raw", d["stop"])
    m = Measurements(t, s)
    cpu, = m.clock("slow_clk", 1)["rise_ps"]
    first, second = m.e["ctrl_clk"]["rise_ps"]
    fall, = m.e["ctrl_clk"]["fall_ps"]
    select, = m.e["select"]["rise_ps"]
    a, b = d["slots"][0]
    ports = []
    for i in range(65):
        pin = f"ext{i}"
        for root, word in [(first, a), (second, b)]:
            m.check(pin, root, word >> i & 1)
        switches = [v-first for k in ("rise_ps", "fall_ps") for v in m.e[pin][k]
                    if first <= v <= second]
        m.require(len(switches) == ((a ^ b) >> i) & 1, "wrong change count", pin)
        ports.extend(switches)
    if m.failures:
        raise ValueError(m.failures)
    return dict(netlist_sha256=bench.hd.digest(work / "run.sp"),
                trace_payload_sha256=trace.payload_sha256(work / "trace.raw"),
                first_rise_ps=round(first-cpu, 3), spacing_ps=round(second-first, 3),
                first_high_ps=round(fall-first, 3), select_offset_ps=round(select-first, 3),
                changed_bits=len(ports), port_change_ps=span(ports))


def control(m, d):
    slots = d["slots"]
    n = len(slots)
    cpu = m.clock("slow_clk", n + 1)
    fast = m.clock("ctrl_clk", 5 * n)
    select = m.clock("select", n)
    clocks = fast["rise_ps"]
    m.require(cpu["rise_ps"] == [bench.FIRST + j*bench.PERIOD for j in range(n+1)],
              "slow clock schedule", cpu)
    m.bank("request", "burst_en", cpu, [1]*n + [0])
    for j, root in enumerate(cpu["rise_ps"]):
        m.check("burst_enq", root, int(j < n))

    for i in range(65):
        for lane in range(2):
            bits = [(slot[lane] >> i) & 1 for slot in slots]
            m.bank("input", f"in{lane}_{i}", cpu, bits + [bits[-1]])
            for root, bit in zip(cpu["rise_ps"], bits):
                _, _, last = m.check(f"hold{lane}_{i}", root + 600, bit)
                m.require(last >= root + bench.PERIOD, "early operand release", lane, i, root)

    bursts = []
    for j, (a, b) in enumerate(slots):
        edge = cpu["rise_ps"][j]
        times = clocks[5*j:5*j+5]
        ports = []
        for i in range(65):
            pin = f"ext{i}"
            for root, word in zip(times, [a] + [b]*4, strict=True):
                m.check(pin, root, (word >> i) & 1)
            changes = [t for key in ("rise_ps", "fall_ps") for t in m.e[pin][key]
                       if times[0] <= t <= times[-1]]
            m.require(len(changes) == ((a ^ b) >> i) & 1, "selector changes", j, i, changes)
            ports.extend(t - times[0] for t in changes)
        bursts.append(dict(cpu_edge_ps=edge,
                           fast_rise_ps=[round(t-edge, 3) for t in times],
                           spacing_ps=span([b-a for a, b in zip(times, times[1:])]),
                           select_offset_ps=round(select["rise_ps"][j]-times[0], 3),
                           select_release_ps=round(select["fall_ps"][j]-edge, 3),
                           switched_bits=len(ports), port_change_ps=span(ports)))
    return dict(bursts=bursts, cpu=cpu, fast=fast, select=select)


def launch(m, d, words):
    for i in range(65):
        close = m.clock(f"pin_xl{i}_gate_n", len(words))
        latch = [(w >> i & 1) ^ int(d["invert_inputs"]) for w in words]
        # The selector's return to word 0 can straddle the next CPU edge.
        # Measure every 20–80% slew, including the complete idle transitions.
        m.bank("latch", f"pin_xl{i}_d", close, latch)
        m.clock(f"f{i}", len(words))
        tx = trace.edges(m.t, m.s[f"f{i}"], .18)
        for word, a, b in zip(words, tx["rise_ps"], tx["fall_ps"], strict=True):
            _, left, right = m.check(f"pin_xtx{i}_d", (a+b)/2, word >> i & 1)
            m.metrics["latch"]["tx_pre"].append(a-left)
            m.metrics["latch"]["tx_post"].append(right-b)


def capture(m, d, clock):
    """Drains leave receiver D at answer 1 until the next useful pulse arrives."""
    captured, last = [], 0
    samples = []
    for (a, lo), (b, hi) in zip(d["rows"][::2], d["rows"][1::2], strict=True):
        captured.extend([last]*3 + [lo, hi])
        samples.append(dict(inputs=[f"{a:017x}", f"{b:017x}"]))
        last = hi
    for i in range(32):
        pin = m.clock(f"pin_xout{i}_clk", len(captured))
        levels = [w >> i & 1 for w in captured]
        m.bank("capture", f"pin_xout{i}_d", pin, levels)
        m.bank("save", f"out{i}", clock["fast"], [None] + levels[:-1])
    for j, sample in enumerate(samples):
        edge = clock["cpu"]["rise_ps"][j]
        when = edge + bench.PERIOD
        target = {name: captured[5*j+idx] for name, idx in [("first",3), ("second",4), ("out",4)]}
        aperture = {}
        sample["outputs"] = []
        for name, want in target.items():
            bits = [m.check(f"{name}{i}", when, want >> i & 1) for i in range(32)]
            if name != "out":
                word = None if any(b[0] is None for b in bits) else sum(b[0] << i for i, b in enumerate(bits))
                sample["outputs"].append(None if word is None else f"{word:08x}")
            left, right = max(b[1] for b in bits), min(b[2] for b in bits)
            m.require(left <= when-20 and right >= when+20, "short CPU aperture", name, j)
            aperture[name] = [round(left-edge, 3), round(right-edge, 3)]
        sample["stable_ps"] = aperture
    return samples


def arithmetic(m, d, words):
    """Check every driver's polarity, pulse count, swing and intervening return to zero."""
    graph = d["graph"]
    truth, results = zip(*(bench.emit.evaluate(graph, w) for w in words))
    failures = Counter()
    first_error = {}

    def verify(group, i, pair, bits):
        reason = check.logic(pair, bits, m.e, m.s, m.t, 1.8)
        if reason:
            failures[f"{group}_{reason}"] += 1
            first_error.setdefault(f"{group}_{reason}", i)
            return []
        return trace.events(pair, m.e)

    drivers = [verify("driver", i, [f"t{i}", f"n{i}"], [bits[i] for bits in truth])
               for i in range(len(truth[0]))]
    receivers = [verify("receiver", i, [f"pin_xrx{i}_one", f"pin_xrx{i}_zero"],
                        [r >> i & 1 for r in results]) for i in range(32)]
    m.require(not failures, "pulse checks", dict(failures), first_error)
    windows = []
    if not failures:
        mid = [node["id"] for node in graph["nodes"] if node["level"] == 8]
        for offset in range(0, len(words), 5):
            # Use the common 50% high interval of both complete buses.
            pulses = [drivers[i][offset] for i in mid] + [drivers[i][offset+1] for i in range(65)]
            a, b = max(p[0] for p in pulses), min(p[0]+p[1] for p in pulses)
            origin = m.e["ctrl_clk"]["rise_ps"][offset]
            lead = min(p[offset][0] for p in receivers) - max(p[offset+1][0] for p in drivers[:65])
            m.require(b > a and lead > 0, "missing useful overlap", offset, a, b, lead)
            windows.append(dict(level8_bits=len(mid), tx_bits=65,
                                common_high_ps=[round(a-origin, 3), round(b-origin, 3)],
                                width_ps=round(b-a, 3), tx2_before_rx1_ps=round(lead, 3)))
    return dict(driver_pairs=len(drivers), receiver_pairs=len(receivers), launches=len(words),
                failures=dict(failures), useful_overlap=windows)


def collect(work, d):
    if (work / "run.sp").read_text() != d["deck"]:
        raise ValueError("netlist differs from generated bench")
    log = (work / "run.log").read_text().lower()
    if "no. of data rows" not in log or any(s in log for s in ("warning", "error", "abort")):
        raise ValueError("incomplete or rejected simulation")
    path = work / "trace.raw"
    t, signals = trace.read_raw(path, d["stop"])
    current = signals.pop("i(vdd)")
    m = Measurements(t, signals)
    clock = control(m, d)
    words = [w for a, b in d["slots"] for w in (a, b, b, b, b)]
    launch(m, d, words)
    samples = capture(m, d, clock)
    pulses = arithmetic(m, d, words)
    timing = {group: margins(m.intervals(group), group) for group in m.metrics}
    total = energy(t, current, 1.8, clock["cpu"]["rise_ps"])
    hashes = {file.name: bench.hd.digest(file) for file in sorted(work.glob("*.sp*"))}
    return dict(passed=not m.failures and all(row["passed"] for row in timing.values()),
                netlists_sha256=hashes, trace_payload_sha256=trace.payload_sha256(path),
                steps=len(t), stop_ps=d["stop"], clocks=clock, samples=samples,
                pulses=pulses, timing=timing, supply=total, failures=m.failures)


def verify(d, data):
    """Check the saved pulse coverage and timing budgets without repeating ngspice."""
    if data["netlists_sha256"]["run.sp"] != sha256(d["deck"].encode()).hexdigest():
        raise ValueError("changed connected netlist")
    if set(data["timing"]) != {"request", "input", "latch", "capture", "save"}:
        raise ValueError("missing bank")
    for k, bank in data["timing"].items():
        if margins(bank["measured_ps"], k) != bank or not bank["passed"]:
            raise ValueError(f"failed or changed {k} limits")
    if not data["passed"] or data["failures"]:
        raise ValueError("connected transient rejected")
    p, c = data["pulses"], data["clocks"]
    if ((p["driver_pairs"], p["receiver_pairs"], p["launches"]) != (1158, 32, 10)
            or p["failures"] or len(c["fast"]["rise_ps"]) != 10
            or len(c["cpu"]["rise_ps"]) != 3 or len(c["select"]["rise_ps"]) != 2):
        raise ValueError("unexpected pulse coverage")
    for (a, b), row, burst, overlap in zip(d["slots"], data["samples"], c["bursts"],
                                            p["useful_overlap"], strict=True):
        expected = [bench.emit.evaluate(d["graph"], word)[1] for word in (a, b)]
        if row["inputs"] != [f"{a:017x}", f"{b:017x}"] or row["outputs"] != [f"{v:08x}" for v in expected]:
            raise ValueError("wrong arithmetic")
        if any(left > bench.PERIOD-20 or right < bench.PERIOD+20 for left, right in row["stable_ps"].values()):
            raise ValueError("unsettled CPU read")
        if (burst["switched_bits"] != (a ^ b).bit_count() or len(burst["fast_rise_ps"]) != 5
                or overlap["level8_bits"] != 89 or overlap["tx_bits"] != 65
                or overlap["width_ps"] <= 0 or overlap["tx2_before_rx1_ps"] <= 0):
            raise ValueError("missing useful overlap")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, nargs="?")
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    if args.record and not args.work:
        parser.error("--record requires a completed simulation")
    operands.validate(json.loads(operands.RECORD.read_bytes()))
    if args.pilot:
        sample = pilot(args.work) if args.work else json.loads(PILOT.read_bytes())
        d = bench.design(pilot=True)
        if sample["netlist_sha256"] != sha256(d["deck"].encode()).hexdigest():
            raise ValueError("changed pilot netlist")
        if sample["changed_bits"] != (d["slots"][0][0] ^ d["slots"][0][1]).bit_count():
            raise ValueError("missing pilot data transitions")
        print(json.dumps(sample, indent=2))
        if args.record:
            PILOT.write_text(json.dumps(sample, indent=2) + "\n")
        return
    d = bench.design()
    if args.work:
        data = collect(args.work, d)
        body = json.dumps(data, indent=2) + "\n"
        (args.work / "results.json").write_text(body)
        if args.record:
            REPORT.write_text(body)
    else:
        data = json.loads(REPORT.read_bytes())
    print(json.dumps(dict(samples=data["samples"], pulses=data["pulses"],
                          margins={k: v["slack_ps"] for k, v in data["timing"].items()},
                          failures=data["failures"][:4]), indent=2))
    verify(d, data)
    print("PASS connected TT paired arithmetic")


if __name__ == "__main__":
    main()
