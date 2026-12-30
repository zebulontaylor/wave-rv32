"""Check stored timing, failure cases and the two halves of the CAE pulse witness."""

from collections import Counter
import json
import unittest

from emit import CPU, START, emit, fit, load
from extract import HERE, REPORT, ROUTE, digest
from prove import certify
from witness import bank, dot


class SharedTests(unittest.TestCase):
    def setUp(self):
        self.graph, self.profile = load()

    def test_route(self):
        graph, p = self.graph, self.profile
        route = json.loads(ROUTE.read_text())["route"]
        self.assertEqual(p["route_sha256"], route["sha256"]["graph.json"])
        report = json.loads(REPORT.read_text())
        self.assertTrue(report["passed"])
        self.assertEqual(p["read_ps"], report["output"]["read_ps"])
        self.assertEqual(p["period_ps"], report["source"]["period_ps"])
        self.assertEqual(Counter(n["op"] for n in graph["nodes"]),
                         Counter(sand=70, smaj=54, sxor3=54, sxor=6, sbuf=58))
        emit(check=True)

    def test_wrong_polarity(self):
        self.graph["nodes"][-1]["invert"][1] = True
        with self.assertRaisesRegex(ValueError, "positive inputs"):
            certify(self.graph)

    def test_wrong_receiver(self):
        outputs = self.graph["outputs"]
        outputs[0], outputs[1] = outputs[1], outputs[0]
        with self.assertRaises(ValueError):
            certify(self.graph)
        with self.assertRaisesRegex(ValueError, "provenance"):
            fit(self.graph, self.profile)

    def test_bad_delays(self):
        for edit, reason in ((dict(latch_ps=20), "burst"), (dict(read_ps=3600), "capture"),
                             (dict(samples_sha256="other"), "provenance")):
            with self.assertRaisesRegex(ValueError, reason):
                fit(self.graph, dict(self.profile, **edit))
        self.profile["levels"][2]["assist_ps"] = [10, 650]
        with self.assertRaisesRegex(ValueError, "isolated pulse"):
            fit(self.graph, self.profile)

    def test_stagger(self):
        self.profile["capture"][0]["sr_ps"] = 1
        with self.assertRaisesRegex(ValueError, "capture interval"):
            fit(self.graph, self.profile)

    def test_witness(self):
        report = json.loads((HERE/"witness.json").read_text())
        for path in ("rv32_surf_dot_exec.sv", "rv32_surf_dot_pulses.sv",
                     "timing.json", "dot4.json", "emit.py"):
            self.assertEqual(digest(HERE/path), report["sha256"][path])
        self.assertEqual(report["logged_captures"],
                         report["accepted_in_programs"]+report["interrupt_bursts"])
        sample = report["witness"]
        probe, read = sample["probe"], sample["capture"]
        low, high = (int(probe[x], 16) for x in ("lo", "tx"))
        self.assertEqual(bank(self.graph, low, 6), int(probe["old"], 16))
        self.assertEqual(bank(self.graph, high, 1), int(probe["products"], 16))
        self.assertEqual((dot(low), dot(high)), (int(read["lo"], 16), int(read["hi"], 16)))
        self.assertEqual(dot(low)+dot(high), int(sample["q"], 16))
        timing = self.profile
        start = sample["edge_ps"]+START
        self.assertEqual(int(read["lo_ps"]), start+timing["read_ps"])
        self.assertEqual(int(read["hi_ps"]), start+timing["read_ps"]+timing["period_ps"])
        self.assertLess(int(read["hi_ps"]), sample["edge_ps"]+CPU)
        phase = int(probe["time_ps"])-start
        for bank_id, age in ((6, 0), (1, 1)):
            on, off = timing["levels"][bank_id]["pulse_ps"]
            self.assertTrue(on < phase-age*timing["period_ps"] < off)
        self.assertGreater(sample["pre_rx_ps"], 0)


if __name__ == "__main__":
    unittest.main()
