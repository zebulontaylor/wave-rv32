"""Prove the RV32 logic function and compile its registered pulse graph."""

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
RTL = HERE / "logic.sv"
BUILD = HERE.parents[1] / "build/surf_ops"
sys.path.insert(0, str(HERE.parents[2] / "wave-eda"))

from frontend.infer_region import infer_manifest
from surfing.lower import compile_region
from surfing.lower.pipeline import digest, footprints
from surfing.transfer.compiled import graph_score


def check_reference(source=RTL):
    """At step three both register banks hold the first unconstrained input word."""
    script = ("hierarchy -check -top rv32_logic_proof; proc; flatten; techmap; opt; "
              "abc -g simple; opt; check -assert; "
              "sat -seq 3 -prove-skip 2 -prove ok 1 -verify -timeout 45")
    subprocess.run(["yosys", "-q", "-f", "verilog -sv -noautowire", "-p", script,
                    source, HERE/"reference.sv", HERE/"properties.sv"],
                   check=True, text=True, stderr=subprocess.PIPE)


def compile_logic(out, sources):
    ports = infer_manifest(sources)
    if ports["launch"] != ["op", "a", "b"] or ports["capture"] != ["result"]:
        raise ValueError("unexpected packed CPU interface")
    out.mkdir(parents=True, exist_ok=True)
    manifest = out/"manifest.json"
    manifest.write_text(json.dumps(ports, indent=2) + "\n")
    graph = compile_region(manifest, sources, mapper="generic", scheduler="relay", duplicate=True,
                           report=out/"mapping.json", emit_rtl=out/"miter.sv")
    key = digest(graph)
    target = out / (ports["top"] + ".json")
    target.write_text(json.dumps(graph, separators=(",", ":")) + "\n")
    summary = json.loads((out/"mapping.json").read_bytes())
    if key != summary["graph_sha256"]:
        raise ValueError("compiler proof does not match exported graph")
    return graph


def metrics(graph):
    key = digest(graph)
    occupied, latency, _ = graph_score(graph)
    area = footprints({key: graph})[key]
    return dict(graph_sha256=key, depth=graph["depth"], data_cells=len(graph["nodes"]),
                counts=Counter(n["op"] for n in graph["nodes"]),
                launch_bits=len(graph["launch"]), physical_pairs=len(graph["inputs"]),
                capture_bits=len(graph["outputs"]), spines=area["spines"],
                cell_area_um2=area["cell_area_um2"], area_by_family_um2=area["area_um2"],
                physical_cells=area["instances"], tt_estimated_occupancy_ps=occupied,
                tt_estimated_latency_ps=latency)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=BUILD)
    parser.add_argument("--check", action="store_true", help="compare against the published graph and estimates")
    parser.add_argument("--compare", action="store_true", help="also lower the independent reference expressions")
    args = parser.parse_args()
    try:
        check_reference()
        graph = compile_logic(args.out, [RTL])
        data = metrics(graph)
        (args.out/"logic_stats.json").write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
        if args.check and data != json.loads((HERE/"logic_stats.json").read_bytes()):
            parser.error("graph or estimates changed, compare the generated and published logic_stats.json")
        if args.compare:
            folder = args.out/"direct"
            other = compile_logic(folder, [HERE/"direct.sv", HERE/"reference.sv"])
            if any(other[k] != graph[k] for k in ("launch", "capture")):
                raise ValueError("reference and shared logic differ in port order")
            direct = metrics(other)
            (folder/"logic_stats.json").write_text(json.dumps(direct, sort_keys=True, indent=2) + "\n")
            print(f"Direct expressions {direct['data_cells']} cells, {direct['depth']} levels, "
                  f"{direct['cell_area_um2']} µm²")
    except subprocess.CalledProcessError as error:
        if error.stderr:
            print(error.stderr, file=sys.stderr)
        return error.returncode or 1
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(f"PASS RV32 logic reference and both rails, {data['data_cells']} cells, "
          f"{data['depth']} levels, {data['graph_sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
