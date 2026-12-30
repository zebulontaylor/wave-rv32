"""Probe the first timing and data pulses of a routed training burst."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re

from report import HERE, ROUTES, digest, first_summary, probe_inputs, read, require, route_check
from report import summarize, write_summary
from surfing.compile import emit
from surfing.compile_io import bench
from surfing.extracted.run import simulate
from surfing.tile import trace

STOP = 3200


def cut(deck):
    """Leave the entire source sequence in the SPICE deck and change only TSTOP."""
    shortened, count = re.subn(r"(?m)^\.tran 5p \d+p 0 5p$", f".tran 5p {STOP}p 0 5p", deck)
    require(count == 1, "unexpected time step or analysis")
    return shortened


def measure(d, folder):
    raw = folder / "trace.raw"
    times, data = trace.read_raw(raw, STOP)
    samples = {}
    pairs = len(d["graph"]["inputs"]) + len(d["graph"]["nodes"])
    names = [pin for i in range(pairs) for pin in emit.pair(i)]
    names.extend(pin for layer in d["pins"]["leaves"] for pin in layer)
    for name in names:
        edge = trace.edges(times, data[name], d["supply_v"] / 2)
        if edge["rise_ps"]:
            samples[name] = [edge["rise_ps"][0],
                             next(iter(edge["fall_ps"]), None),
                             next(iter(edge["peak_v"]), None)]
    return dict(samples=len(times), samples_sha256=trace.payload_sha256(raw), first=samples)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("route", type=Path, help="registered layout directory")
    parser.add_argument("out", type=Path, help="fresh working directory")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--stage", action="store_true")
    mode.add_argument("--record", action="store_true")
    args = parser.parse_args()
    name = args.route.name
    audit = ROUTES / (name + ".json")
    lower, training, placement = probe_inputs(name)
    rc = route_check(audit, read(placement))
    controls = dict(period=880, high_ps=380, phase_ps=-215, capture=3)
    d = bench.design(read(lower), emit.vectors(training), route=args.route, **controls)
    require(d["annotation"]["route"] == name, "wrong layout")
    path = HERE / "probes" / (name + ".json")
    row = dict(route=name, audit_sha256=digest(audit), spef_sha256=rc["spef_sha256"],
               controls=controls, train_sha256=digest(training),
               full_deck_sha256=sha256(d["deck"].encode()).hexdigest(), stop_ps=STOP)
    d["deck"] = cut(d["deck"])
    bench.stage(d, args.out)
    row.update(deck_sha256=digest(args.out / "run.sp"),
               includes_sha256={p.name: digest(p) for p in sorted(args.out.glob("*.spice"))})
    if args.record:
        require(not path.exists() and rc["spef_sha256"] == d["annotation"]["spef_sha256"],
                "need a new probe and matching archived SPEF")
    else:
        previous = read(path)
        require(all(v == previous[k] for k, v in row.items()), "probe inputs changed")
    if args.stage:
        print("Matched", name, "first-pulse deck")
        return 0
    simulate(args.out)
    row.update(measure(d, args.out))
    summary = first_summary(row)
    if args.record:
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
        write_summary(summarize())
    else:
        require(row == previous, "different transient or edges")
    print(summary)
    return int(bool(summary["weak"] or summary["missing"]))


if __name__ == "__main__":
    raise SystemExit(main())
