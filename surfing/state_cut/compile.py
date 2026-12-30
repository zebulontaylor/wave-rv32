"""Lower a complete instruction and writeback, then emit both CPU models."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
EDA = HERE.parents[2] / "wave-eda"
sys.path.insert(0, str(EDA))
from frontend import check_wave
from surfing.lower import Region
from surfing.lower.pipeline import build, digest
from emit import bridge, emit

REGIONS = [HERE / "step.sv", HERE / "regions.sv"]
EFFECTS = "next_pc enables result store_data rd load store fault redirect".split()
LAUNCH = {"full": ["pc", "insn", "regs"], "ports": ["pc", "insn", "left", "right"],
          "writeback": ["load", "result", "response"]}


def inputs(kind):
    deps = [*REGIONS, HERE/"core.sv", HERE/"compile.py", HERE/"emit.py",
            EDA/"frontend/check_wave.py"]
    deps += [EDA/"surfing/lower"/f"{name}.py"
             for name in ("__init__", "prove", "schedule", "pipeline", "optimize")]
    return dict(kind=kind, files={str(p.relative_to(EDA.parent)): sha256(p.read_bytes()).hexdigest()
                                  for p in deps},
                yosys=subprocess.check_output(["yosys", "-V"], text=True).strip())


def lower(kind):
    manifest = dict(top=f"rv32_cut_{kind}", clock="clk", launch=LAUNCH[kind],
                    capture=["data"] if kind == "writeback" else EFFECTS)
    module = check_wave.elaborate(manifest["top"], REGIONS)
    region = Region(manifest, module, REGIONS, allow_bypass=(kind == "ports"))
    graph, method = build(region, mapper="generic", scheduler="relay")
    print(f"PASS {method} {kind} {len(graph['nodes'])} cells, {graph['depth']} levels", flush=True)
    return graph


def generate(out, kind, check, refresh):
    files = ["state_cut_graph.sv", "state_cut_pulses.sv", "primary.json",
             "bridge.json", "writeback.json"]
    record = out/"state_cut.json"
    if any(p.is_symlink() for p in [record, *(out/name for name in files)]):
        raise ValueError("refusing linked output")
    source = inputs(kind)
    if not refresh and record.is_file():
        saved = json.loads(record.read_text())
        if (saved.get("inputs") == source and all((out/name).is_file() and
                sha256((out/name).read_bytes()).hexdigest() == saved["outputs"].get(name)
                for name in files)):
            print(f"PASS {kind} source and model hashes")
            return
    if check:
        raise ValueError("stale state cut source or model, regenerate without --check")
    graphs = [lower(kind), bridge(), lower("writeback")]
    inventory = {}
    bodies = [emit(graphs, False), emit(graphs, True)]
    for graph in graphs:
        inventory[graph["name"]] = dict(graph_sha256=digest(graph), depth=graph["depth"],
            launch_bits=len(graph["launch"]), capture_bits=len(graph["capture"]),
            counts=Counter(n["op"] for n in graph["nodes"]), cells=len(graph["nodes"]))
        bodies.append(json.dumps(graph, separators=(",", ":"), sort_keys=True)+"\n")
    if source != inputs(kind):
        raise ValueError("sources changed while compiling")
    out.mkdir(parents=True, exist_ok=True)
    outputs = {}
    for name, body in zip(files, bodies, strict=True):
        (out/name).write_text(body)
        outputs[name] = sha256(body.encode()).hexdigest()
    record.write_text(json.dumps(dict(inputs=source, outputs=outputs, graphs=inventory),
                                 sort_keys=True, indent=2)+"\n")
    print(f"PASS {kind} generated {sum(v['cells'] for v in inventory.values())} pulse cells in {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--ports", action="store_true", help="read the RF before the first transmitters")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="check existing source and output digests")
    mode.add_argument("--refresh", action="store_true", help="force fresh lowering and both SAT proofs")
    args = parser.parse_args()
    try:
        generate(args.out, "ports" if args.ports else "full", args.check, args.refresh)
    except subprocess.CalledProcessError as error:
        if error.stderr:
            print(error.stderr, file=sys.stderr)
        raise SystemExit(error.returncode)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
