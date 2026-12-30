"""Check registered RTL, prove a pulse graph and emit a CPU port wrapper and event model."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from model import cycle, nominal, timed
from frontend import check_wave
from frontend.infer_region import infer_manifest
from selection import selected
from surfing.lower import Region
from surfing.lower.pipeline import build, digest
from surfing.lower.prove import prove, validate


def wrapper_miter(region, latency):
    """Compare the public wrapper against the original registered source and bubbles."""
    manifest, ports = region.manifest, region.module["ports"]
    name, clock = manifest["top"], manifest["clock"]
    ni, no = len(region.launch), len(region.capture)

    def pins(kind, bank):
        expressions = []
        index = 0
        for port in manifest[kind]:
            width = len(ports[port]["bits"])
            expressions.append(f".{port}({bank}[{index} +: {width}])")
            index += width
        return ", ".join(expressions)

    inputs = pins("launch", "word")
    lines = [f"module cone_miter(input clk, reset, launch, input [{ni-1}:0] word, output ok);",
             f"    wire [{no-1}:0] rtl, actual;",
             f"    reg [{latency}:0] issued;",
             "    wire valid;",
             f"    {name} source (.{clock}(clk), {inputs}, {pins('capture', 'rtl')});",
             f"    {name}_exec #(.LATENCY({latency})) dut (.clk, .reset, .launch, .valid,",
             f"        {inputs}, {pins('capture', 'actual')});",
             "    always @(posedge clk) issued <= reset ? '0 : (issued << 1) | launch;"]
    previous = "rtl"
    for index in range(1, latency):
        current = f"later_{index}"
        lines += [f"    reg [{no-1}:0] {current};",
                  f"    always @(posedge clk) {current} <= {previous};"]
        previous = current
    lines += [f"    assign ok = valid == issued[{latency}] &&",
              f"                actual == (issued[{latency}] ? {previous} : {no}'d0);", "endmodule"]
    return "\n".join(lines)+"\n"


def wrapper_check(region, source, latency):
    script = ("hierarchy -check -top cone_miter; proc; flatten; techmap; opt; "
              "abc -g simple; opt; check -assert; "
              f"sat -seq {latency+3} -set-at 1 reset 1 -prove-skip 1 -prove ok 1 -verify -timeout 60; "
              f"sat -seq {latency+2} -prove-skip {latency+1} -prove ok 1 -verify -timeout 60")
    with tempfile.TemporaryDirectory() as temp:
        dut, miter = Path(temp)/"network.sv", Path(temp)/"miter.sv"
        dut.write_text(source)
        miter.write_text(wrapper_miter(region, latency))
        subprocess.run(["yosys", "-q", "-f", "verilog -sv -noautowire", "-p", script,
                        *[p.resolve() for p in region.sources], dut, miter],
                       check=True, text=True, stderr=subprocess.PIPE)


def choose(region, args):
    if args.graph or args.execution:
        if args.graph:
            graph = json.loads(args.graph.read_text())
        else:
            graph, _, _ = selected(args.execution, region.manifest)
        validate(graph, region)
        prove(graph, region.manifest, region.module, region.sources)
        return graph
    graph, method = build(region, mapper=args.mapper, scheduler=args.scheduler,
                          score=args.score, optimize=True, duplicate=args.duplicate,
                          capture_lead=args.capture_lead)
    # An imported graph and a newly lowered graph must both pass direct
    # SAT against this RTL, even if the mapper has an arithmetic proof.
    if not method.startswith("RTL SAT"):
        prove(graph, region.manifest, region.module, region.sources)
    return graph


def generate(args):
    options = dict(merge=args.merge, allow_bypass=args.allow_bypass)
    manifest = (check_wave.read_manifest(args.manifest) if args.manifest
                else infer_manifest(args.sources, top=args.top, **options))
    name = manifest["top"]
    module = check_wave.elaborate(name, args.sources, merge=args.merge)
    region = Region(manifest, module, args.sources, **options)
    if (args.graph or args.execution) and (args.duplicate or args.capture_lead or
                                            args.mapper != "auto" or args.scheduler != "auto"
                                            or args.score != "cells"):
        raise ValueError("mapping flags require fresh RTL lowering")
    graph = choose(region, args)
    timing = None
    if args.profile:
        timing = json.loads(args.profile.read_text())
    latency = args.latency if args.latency is not None else (timing["latency"] if timing else 1)
    if type(latency) is not int or latency < 1:
        raise ValueError("latency must be a positive integer")
    if args.nominal is not None:
        timing = nominal(graph, args.nominal, latency)
    if timing is not None and latency != timing["latency"]:
        raise ValueError("latency contradicts timing profile")

    def document(data):
        return json.dumps(data, indent=2, sort_keys=True)+"\n"

    model = cycle(region, graph, latency)
    files = {"exec.sv": model, "manifest.json": document(manifest),
             "graph.json": json.dumps(graph, separators=(",", ":"), sort_keys=True)+"\n"}
    if timing is not None:
        files.update({"pulses.sv": timed(region, graph, timing), "profile.json": document(timing)})
    if args.prove_wrapper:
        wrapper_check(region, model, latency)

    record = dict(module=name+"_exec", graph_sha256=digest(graph), proof="RTL SAT",
                  cycle_sat=args.prove_wrapper, latency=latency, depth=graph["depth"],
                  gates=len(graph["nodes"]), launch_bits=len(region.launch),
                  physical_inputs=len(graph["inputs"]), capture_bits=len(region.capture),
                  source_sha256=[sha256(p.read_bytes()).hexdigest() for p in args.sources],
                  outputs={key:sha256(body.encode()).hexdigest() for key, body in files.items()})
    if timing is not None:
        record.update(period_ps=timing["period_ps"], timing_source=timing["source"])
    files["model.json"] = document(record)
    inputs = {p.resolve() for p in (*args.sources, args.graph, args.profile, args.manifest) if p}
    paths = {args.out/f"{name}_{key}": body for key, body in files.items()}
    if any(path.is_symlink() or path.resolve() in inputs or
           args.execution and path.resolve().is_relative_to(args.execution.resolve())
           for path in paths):
        raise ValueError("choose a separate output directory without linked files")
    if timing is None and any((args.out/f"{name}_{suffix}").exists()
                              for suffix in ("pulses.sv", "profile.json")):
        raise ValueError("stale pulse files, select timing or use a new output directory")
    if not args.check:
        args.out.mkdir(parents=True, exist_ok=True)
    for path, body in paths.items():
        if args.check:
            if path.read_text() != body:
                raise ValueError(f"stale {path.name}")
        else:
            path.write_text(body)
    print(f"PASS {name}_exec, {len(graph['nodes'])} cells, {graph['depth']} levels, "
          f"LATENCY={latency}, {record['graph_sha256']}")
    return record


def parser():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("sources", nargs="+", type=Path)
    region = p.add_mutually_exclusive_group()
    region.add_argument("--manifest", type=Path)
    region.add_argument("--top")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--merge", action="store_true")
    p.add_argument("--allow-bypass", action="store_true")
    p.add_argument("--mapper", default="auto")
    p.add_argument("--scheduler", default="auto")
    p.add_argument("--score", default="cells")
    p.add_argument("--duplicate", action="store_true")
    p.add_argument("--capture-lead", type=int, default=0)
    selection = p.add_mutually_exclusive_group()
    selection.add_argument("--graph", type=Path, help="use this graph after RTL proof")
    selection.add_argument("--execution", type=Path, help="check and import a surf_block selection")
    timing = p.add_mutually_exclusive_group()
    timing.add_argument("--profile", type=Path, help="event profile bound to the chosen graph")
    timing.add_argument("--nominal", type=int, metavar="PERIOD_PS",
                        help="uncalibrated 112 ps stage spacing with the given CPU period")
    p.add_argument("--latency", type=int)
    p.add_argument("--prove-wrapper", action="store_true", help="also prove CPU return timing in cycles")
    p.add_argument("--check", action="store_true")
    return p


if __name__ == "__main__":
    try:
        generate(parser().parse_args())
    except subprocess.CalledProcessError as exc:
        if exc.stderr:
            print(exc.stderr, file=sys.stderr)
        raise SystemExit(exc.returncode)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise SystemExit(f"ERROR {exc}")
