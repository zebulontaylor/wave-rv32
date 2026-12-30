from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from generate import emit as cycle_model
from pulses import VARIANTS, checked, emit as timed_model, main, overlap, recipe


HERE = Path(__file__).resolve().parent
GRAPH = json.loads((HERE / "graph.json").read_text())
TIMING = json.loads((HERE / "timing.json").read_text())


class TimingProfile(unittest.TestCase):
    def test_identical_rail_equations(self):
        def gates(text):
            return [line for line in text.splitlines() if line.startswith("    assign {dt[")]

        cycle = cycle_model(GRAPH)
        pulse = timed_model(GRAPH, TIMING)
        self.assertEqual(gates(cycle), gates(pulse))
        self.assertEqual(len(gates(cycle)), len(GRAPH["nodes"]))
        self.assertNotIn("rv32_surf_cut", pulse)
        self.assertEqual(pulse.count("assign #("), 2*GRAPH["depth"])
        self.assertEqual(pulse, (HERE / "rv32_surf_pulses.sv").read_text())

    def test_return_to_zero_and_setup(self):
        stages = checked(GRAPH, TIMING)
        self.assertEqual(len(stages), GRAPH["depth"])
        period = TIMING["period_ps"]
        self.assertLess(TIMING["tx_ps"][0]+period, stages[-1][2])
        self.assertLess(TIMING["receiver_ps"], TIMING["latency"]*period)
        sample, levels = overlap(GRAPH, TIMING)
        self.assertEqual(len(levels), 3)
        for age, level in enumerate(levels):
            lo, hi = stages[level-1][2:4] if age else TIMING["tx_ps"]
            self.assertTrue(lo < sample + age*period < hi)

    def test_reject_wrong_profile(self):
        for change in (dict(graph_sha256="another"), dict(input_ps=TIMING["tx_ps"][0]),
                       dict(receiver_ps=TIMING["latency"]*TIMING["period_ps"]),
                       dict(levels=TIMING["levels"][:-1])):
            with self.assertRaises(ValueError):
                checked(GRAPH, dict(TIMING, **change))
        for field, pair in (("assist_ps", [20, 40]), ("pulse_ps", [900, 1200])):
            data = deepcopy(TIMING)
            data["levels"][0][field] = pair
            with self.assertRaisesRegex(ValueError, "isolated inertial pulse"):
                checked(GRAPH, data)

    def test_root_qualification(self):
        pulse = timed_model(GRAPH, TIMING, idle_option=True)
        before, after = pulse.split("always @(posedge root) begin")
        self.assertNotIn("assist[0] <=", before)
        self.assertIn("always_latch if (!clk) enabled <= expected_fire", before)
        self.assertIn("wire root = clk && enabled", before)
        for i in range(GRAPH["depth"] + 1):
            self.assertEqual(after.count(f"assist[{i}] <="), 2)
            self.assertIn(f"level {i} fired on idle request", after)

    def test_fitted_sources(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as directory:
                filename, options = recipe(variant)
                profile = json.loads(filename.read_text())
                body = timed_model(GRAPH, profile, **options)
                path = Path(directory) / f"rv32_surf_{variant}.sv"
                cmd = ["pulses.py", "--variant", variant, "--out", str(path)]
                with patch("sys.argv", cmd):
                    main()
                with patch("sys.argv", cmd + ["--check"]):
                    main()
                self.assertEqual(body, path.read_text())
                self.assertEqual(profile, json.loads((path.parent / f"{variant}_profile.json").read_text()))
                if "single_clock" in options:
                    self.assertIn("SURF_SINGLE", body)
                    self.assertIn("wire #215 capture_clock = clk", body)
                else:
                    self.assertIn("SURF_PRE_RX pre_rx_words=2", body)

    def test_invalid_single_clock(self):
        with self.assertRaisesRegex(ValueError, "phases are inconsistent"):
            timed_model(GRAPH, TIMING, single_clock=(8000, 380, 255, 550, 215))


if __name__ == "__main__":
    unittest.main()
