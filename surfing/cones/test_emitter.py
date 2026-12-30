"""Exercise bus order, duplicate TX, repeated outputs and fail-closed imports."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from emit import generate, parser
from model import checked, nominal


SOURCE = """
module toy(input wire clock, input wire [1:4] d, input wire mask,
           output reg [3:0] y, output reg [3:0] z);
  reg [3:0] w;
  reg m;
  always @(posedge clock) begin
    w <= d;
    m <= mask;
    y <= w ^ {4{m}};
    z <= w ^ {4{m}};
  end
endmodule
"""


class ConeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root/"toy.sv"
        self.source.write_text(SOURCE)
        self.output = self.root/"model"
        self.flags = ["--out", str(self.output), "--nominal", "8000"]

    def run_emit(self, *flags):
        return generate(parser().parse_args([str(self.source), *self.flags, *flags]))

    def test_packed_ports(self):
        report = self.run_emit("--duplicate", "--prove-wrapper")
        self.assertGreater(report["physical_inputs"], report["launch_bits"])
        graph = json.loads((self.output/"toy_graph.json").read_text())
        self.assertEqual(graph["outputs"][:4], graph["outputs"][4:])
        cycle = (self.output/"toy_exec.sv").read_text()
        timed = (self.output/"toy_pulses.sv").read_text()
        self.assertIn("[1:4] d", cycle)
        self.assertIn(".out_word({z, y})", cycle)
        self.assertNotIn("rail_delay", timed)
        for line in cycle.splitlines():
            if "assign {dt[" in line:
                self.assertIn(line, timed)

    def test_stale_output(self):
        self.run_emit()
        (self.output/"toy_pulses.sv").write_text("stale")
        with self.assertRaisesRegex(ValueError, "stale"):
            self.run_emit("--check")

    def test_substitution(self):
        self.run_emit()
        graph = json.loads((self.output/"toy_graph.json").read_text())
        graph["output_invert"][0] = True
        path = self.root/"other.json"
        path.write_text(json.dumps(graph))
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_emit("--graph", str(path))

    def test_bad_timing(self):
        self.run_emit()
        graph = json.loads((self.output/"toy_graph.json").read_text())
        profile = nominal(graph, 8000, 1)
        for key, value in (("receiver_ps_by_bit", [9000]*8), ("graph_sha256", "different")):
            with self.assertRaises(ValueError):
                checked(graph, dict(profile, **{key:value}))
        bogus = deepcopy(profile)
        bogus["levels"][0]["assist_ps"] = [800, 900]
        with self.assertRaisesRegex(ValueError, "isolate"):
            checked(graph, bogus)


if __name__ == "__main__":
    unittest.main()
