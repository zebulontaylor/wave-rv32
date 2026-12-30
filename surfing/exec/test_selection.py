"""Check graph import, including a wrong operation with consistent file digests."""

from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from generate import EDA, HERE, binding, emit, generate_selection
from selection import selected


MANIFEST = json.loads((HERE / "operation.json").read_text())


def write(path, data):
    body = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    path.write_bytes(body)
    return sha256(body).hexdigest()


def fixture(root, graph, report):
    """Build a portable selection tree. All paths come from the test directory."""
    folder = root / "trials" / "candidate"
    logic = folder / "logic"
    logic.mkdir(parents=True)
    key = write(logic / "rv32_surf_operation.json", graph)
    report = dict(report, graph_sha256=key)
    info = dict(status="pass", file_sha256=key, selected=report["selected"], proof=report["proof"],
                mapping_sha256=write(folder / "mapping.json", report),
                manifest_sha256=write(folder / "manifest.json", MANIFEST))
    trial = dict(graph_sha256=key, policy_sha256="policy", stages=dict(graph=info))
    choice = dict(graph_sha256=key, policy_sha256="policy", snapshot_sha256="snapshot",
                  winner="candidate", run_sha256=write(folder / "run.json", trial))
    candidate = dict(feasible=True, data_cells=len(graph["nodes"]), depth=graph["depth"],
                     mapping_sha256=info["mapping_sha256"], manifest_sha256=info["manifest_sha256"])
    ranking = dict(ranking=[key], candidates={key: candidate})
    stages = dict(graph=dict(ranking_sha256=write(root / "ranking.json", ranking)),
                  policy=dict(snapshot_sha256="snapshot"),
                  place=dict(choice_sha256=write(root / "choice.json", choice)))
    write(root / "run.json", dict(graph_sha256=key, exploration=True, stages=stages))
    return folder


class ImportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name) / "model"
        self.root = Path(temp.name) / "explore"
        self.graph = json.loads((HERE / "graph.json").read_text())
        self.mapping = json.loads((HERE / "mapping.json").read_text())

    def test_trial_and_stale_choice(self):
        folder = fixture(self.root, self.graph, self.mapping)
        self.assertEqual(selected(self.root, MANIFEST)[0], selected(folder, MANIFEST)[0])
        choice = self.root / "choice.json"
        choice.write_bytes(choice.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "stale choice"):
            selected(self.root, MANIFEST)

    def test_substituted_graph(self):
        folder = fixture(self.root, self.graph, self.mapping)
        self.graph["outputs"].reverse()
        write(folder / "logic/rv32_surf_operation.json", self.graph)
        with self.assertRaisesRegex(ValueError, "stale rv32_surf_operation"):
            selected(self.root, MANIFEST)

    def test_wrong_port_order(self):
        self.graph["launch"].reverse()
        with self.assertRaisesRegex(ValueError, "operation ports"):
            emit(self.graph)

    @unittest.skipUnless(shutil.which("yosys"), "Yosys required")
    def test_false_output_with_updated_hashes(self):
        self.graph["output_invert"][0] ^= True
        fixture(self.root, self.graph, self.mapping)
        with self.assertRaises(subprocess.CalledProcessError):
            generate_selection(self.root, self.output, False)
        self.assertFalse(self.output.exists())

    @unittest.skipUnless(shutil.which("yosys"), "Yosys required")
    def test_replicated_launch_and_early_outputs(self):
        folder = self.output.parent / "logic"
        subprocess.run([sys.executable, "-B", "-m", "surfing.lower", HERE / "operation.json",
                        HERE / "operation.sv", "--out", folder, "--mapper", "increment",
                        "--scheduler", "auto", "--optimize", "--duplicate", "--capture-lead", "2"],
                       cwd=EDA, check=True)
        graph = json.loads((folder / "rv32_surf_operation.json").read_text())
        report = json.loads((folder / "reports/rv32_surf_operation.json").read_text())
        self.assertGreater(len(graph["inputs"]), len(graph["launch"]))
        with self.assertRaisesRegex(ValueError, "timed model"):
            binding(graph)
        fixture(self.root, graph, report)
        generate_selection(self.root, self.output, False)
        model = (self.output / "rv32_surf_graph.sv").read_text()
        record = json.loads((self.output / "selection.json").read_text())
        self.assertLess(min(record["capture_levels"]), record["depth"])
        self.assertEqual(record["cycle_rtl_sha256"], sha256(model.encode()).hexdigest())
        for i, bit in enumerate(graph["input_bits"]):
            self.assertIn(f"{{t[{i}], f[{i}]}} = {{launch_t[{bit}], launch_f[{bit}]}}", model)
        for i, level in enumerate(record["capture_levels"]):
            self.assertEqual(f" hold_{i} (" in model, level < graph["depth"])


if __name__ == "__main__":
    unittest.main()
