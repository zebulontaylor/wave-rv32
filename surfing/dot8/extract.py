"""Extract the driven DOT4 route and level timing for the RV32 split-dot model."""

from argparse import ArgumentParser
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
PHYSICAL = HERE.parents[2] / "wave-physical"
REPORT = PHYSICAL / "surfing/root_drive/dot.json"
ROUTE = PHYSICAL / "surfing/registered_route/dot4_reg.json"
sys.path.append(str(HERE.parent / "exec"))
from generate import ARITY, validate


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def graph_of(route):
    """Follow each data pin from a latch to its two physical TX outputs."""
    cells = route["cells"]
    if route["design"] != "dot4_reg":
        raise ValueError("expected dot4_reg")
    graph = dict(name="dot4_wave", inputs=list(range(64)), input_bits=[i//2 for i in range(64)],
                 launch=[f"{x}[{i}]" for x in "ab" for i in range(16)],
                 capture=[f"sum[{i}]" for i in range(10)], depth=11, capture_lead=2,
                 nodes=[], outputs=[], output_invert=[False]*10)

    def match(key, op, **expected):
        actual, pins = cells[key]
        if actual != op or any(pins.get(p) != v for p, v in expected.items()):
            raise ValueError(f"{key} fails the {op} pin check")
        return pins

    for i in range(32):
        match(f"xl{i}", "dlxtn_1", D=f"ext{i}", Q=f"lat{i}")
        match(f"xdb{i}", "clkinv_2", A=f"lat{i}", Y=f"mid{i}")
        match(f"xboost{i}", "bufinv_16", A=f"mid{i}", Y=f"d{i}")
        match(f"xtx{i}", "surf_tx2", d=f"d{i}", t0=f"t{2*i}", f0=f"n{2*i}",
              t1=f"t{2*i+1}", f1=f"n{2*i+1}")
    for i in range(64, 306):
        name = f"xg{i}"
        op = cells[name][0]
        pins = match(name, op, yt=f"t{i}", yf=f"n{i}")
        args = []
        for letter in "abc"[:ARITY[op]]:
            wire = int(pins[letter+"t"][1:])
            match(name, op, **{letter+"t": f"t{wire}", letter+"f": f"n{wire}"})
            args.append(wire)
        level = int(pins["fast"].split("_")[1])
        graph["nodes"].append(dict(id=i, level=level, op=op, args=args, invert=[False]*len(args)))
    for i in range(10):
        key = f"xrx{i}"
        wire = int(cells[key][1]["one"][1:])
        match(key, "surf_rx", one=f"t{wire}", zero=f"n{wire}", q=f"q{i}")
        match(f"xout{i}", "dfxtp_1", D=f"q{i}", Q=f"out{i}")
        graph["outputs"].append(wire)
    validate(graph)
    return graph


def timing(route, graph, raw):
    from surfing.transfer.backannotate.profile import project

    # The sibling checkouts both use the top-level package name surfing.
    spec = spec_from_file_location("dot_trace", PHYSICAL / "surfing/tile/trace.py")
    trace = module_from_spec(spec)
    spec.loader.exec_module(trace)
    report = json.loads(REPORT.read_text())
    if not report["passed"] or trace.payload_sha256(raw) != report["samples_sha256"]:
        raise ValueError("expected the measured driven DOT4 trace")
    source = report["source"]
    time, v = trace.read_raw(raw, source["stop_ps"])
    half = report["supply_v"]/2

    def event(pin):
        return trace.edges(time, v[pin], half)

    def transitions(pin):
        e = event(pin)
        return sorted(e["rise_ps"]+e["fall_ps"])

    period = source["period_ps"]
    roots = event("clk")["rise_ps"]

    def relative(values):
        return [t-r for t, r in zip(values, roots, strict=True)]

    def previous(edge, sequence):
        return edge - max(t for t in sequence if t < edge)

    def observed(values):
        return [round(t, 3) for t in (min(values), median(values), max(values))]

    nodes = graph["nodes"]
    banks = [list(graph["inputs"])] + [[n["id"] for n in nodes if n["level"] == level]
                                       for level in range(1, 1+graph["depth"])]
    levels, rises = [], {}
    for level, bank in enumerate(banks):
        data = [[], []]
        assist = [[], []]
        for i in bank:
            name = f"xg{i}" if level else f"xtx{i//2}"
            clock = route["cells"][name][1]["fast" if level else "launch"]
            one, zero, fast = event(f"t{i}"), event(f"n{i}"), event(clock)
            rises[i] = sorted(one["rise_ps"]+zero["rise_ps"])
            for k, key in enumerate(("rise_ps", "fall_ps")):
                data[k].extend(relative(sorted(one[key]+zero[key])))
                assist[k].extend(relative(fast[key]))
        pulse = [round(median(x)) for x in data]
        fit = [round(median(x)) for x in assist]
        if level:
            fit = project(levels[-1]["pulse_ps"], fit, pulse, period)
        levels.append(dict(pulse_ps=pulse, assist_ps=fit,
                           data_range_ps=list(map(observed, data)),
                           assist_range_ps=list(map(observed, assist))))

    capture = []
    for i, wire in enumerate(graph["outputs"]):
        pin = f"pin_xout{i}"
        clocks = event(pin+"_clk")["rise_ps"]
        sr = [previous(t, rises[wire]) for t in transitions(pin+"_d")]
        q = [previous(t, clocks) for t in transitions(f"out{i}")]
        capture.append(dict(sr_ps=round(median(sr)), capture_ps=round(median(relative(clocks))),
                            cq_ps=round(median(q))))
    latch = [dt for i in range(32) for dt in relative(event(f"pin_xl{i}_gate_n")["rise_ps"])]
    data = [previous(t, roots) for i in range(32) for t in transitions(f"d{i}") if t > roots[0]]
    return dict(samples_sha256=report["samples_sha256"], report_sha256=digest(REPORT),
                period_ps=period, high_ps=report["high_ps"], data_ps=report["data_offset_ps"],
                latch_ps=round(median(latch)), tx_data_ps=round(median(data)), levels=levels,
                capture=capture, read_ps=report["output"]["read_ps"])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path, help="root_drive/drive.py --full trace.raw")
    parser.add_argument("--route", type=Path,
                        default=PHYSICAL / "build/surfing/registered_route/dot4_reg/graph.json")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if digest(args.route) != json.loads(ROUTE.read_text())["route"]["sha256"]["graph.json"]:
        parser.error("route differs from the archived DOT4 measurements")
    route = json.loads(args.route.read_text())
    graph = graph_of(route)
    times = timing(route, graph, args.raw)
    for name, result in (("dot4.json", graph), ("timing.json", dict(
            graph_sha256=sha256(json.dumps(graph, sort_keys=True).encode()).hexdigest(),
            route_sha256=digest(args.route), **times))):
        path = HERE / name
        text = json.dumps(result, sort_keys=True, indent=2) + "\n"
        if args.check:
            if path.read_text() != text:
                raise SystemExit(f"stale {path}")
        else:
            path.write_text(text)
