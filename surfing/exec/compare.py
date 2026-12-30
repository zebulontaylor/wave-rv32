"""Check that two CAE CPU runs agree and record hashes for the selected implementation."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def compare(baseline, selected):
    def results(path, target):
        report = json.loads((path / "rv32_surf.json").read_text())
        expected = f"PASS {target} all commits, requests, hazards, launches and captures"
        if report["project"] != target or expected not in (path / "summary.log").read_text().splitlines():
            raise ValueError(f"missing validated {target} run")
        return report

    first = results(baseline, "wave-rv32-surf")
    second = results(selected, "wave-rv32-selected")
    if first["runs"] != second["runs"] or set(second["runs"]) != {"0", "1", "2", "3", "5"}:
        raise ValueError("different CPU results or latencies")

    def shared(name):
        value = digest(baseline / name)
        if value != digest(selected / name):
            raise ValueError(f"different {name}")
        return value

    inputs = {name: shared(name) for name in ("programs.hex", "rv32_core.sv", "sll.sv",
                                               "rv32_surf_core.sv", "rv32_surf_exec.sv",
                                               "rv32_surf_tb.sv")}
    traces = {n: shared(f"rv32_surf_{n}.log") for n in first["runs"]}
    record = json.loads((selected / "selection.json").read_text())
    graph = json.loads((selected / "graph.json").read_text())
    bound = {"source_file_sha256": "graph.json", "mapping_sha256": "mapping.json",
             "cycle_rtl_sha256": "rv32_surf_graph.sv", "spec_sha256": "operation.sv"}
    if any(digest(selected / name) != record[key] for key, name in bound.items()):
        raise ValueError("stale selected implementation")
    canonical = json.dumps(graph, sort_keys=True, separators=(",", ":")).encode()
    if sha256(canonical).hexdigest() != record["graph_sha256"]:
        raise ValueError("selected graph digest mismatch")
    baseline_hash = digest(baseline / "rv32_surf_graph.sv")
    if baseline_hash != digest(HERE / "rv32_surf_graph.sv"):
        raise ValueError("wrong baseline cycle module")
    return dict(selection=record, baseline_cycle_rtl_sha256=baseline_hash,
                shared_inputs_sha256=inputs, identical_traces_sha256=traces)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("selected", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.baseline, args.selected), sort_keys=True, indent=2))
