"""Verify the directed cycle files exercise the intended hold and release cases."""

from collections import Counter
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "tb")]
from rv32_surf import execute
from stress.phases import CHANGES_PS, stress


class PhaseTests(unittest.TestCase):
    def test_exact_releases(self):
        observed = Counter()
        transitions = set()
        for name, rom, cycles in stress():
            ops = list(execute(rom))
            retired = 0
            pending = None
            holds = 0
            for valid, early, late, ready, stall_ps, ready_ps in cycles:
                self.assertTrue(4500 <= stall_ps <= 29000 and 4500 <= ready_ps <= 29000)
                if early != late:
                    transitions.add(stall_ps)
                if valid and not early:
                    if pending is None:
                        pending = ops[retired]
                        holds = 0
                    else:
                        observed["repeat offer"] += 1
                if pending is None:
                    continue
                if late or (pending.request and not ready):
                    holds += 1
                    if pending.request:
                        observed["write" if pending.request[0] else "read", late, ready] += 1
                    continue
                self.assertGreater(holds, 0, name)
                self.assertTrue(early or not valid)
                observed["long"] += holds >= 17
                observed["fault"] += pending.fault
                observed["taken"] += pending.target is not None
                retired += 1
                pending = None
            self.assertEqual(retired, len(ops), name)
            self.assertIsNone(pending)
        self.assertEqual(transitions, set(CHANGES_PS))
        for kind in ("write", "read"):
            for stall, ready in ((0, 0), (1, 1), (1, 0)):
                self.assertGreater(observed[kind, stall, ready], 0)
        for event in ("long", "fault", "taken", "repeat offer"):
            self.assertGreater(observed[event], 0)

    def test_data_signatures(self):
        words = dict((name, rom) for name, rom, _ in stress())
        requests = [op.request for op in execute(words["stress_same_address"]) if op.request]
        expected = [(store, 128, data) for n in range(5, 0, -1)
                    for data in (n, n + 7) for store in (1, 0)]
        self.assertEqual(requests, expected + [(1, 128, 128), (0, 128, 128), (0, 128, 128),
                                               (1, 128, 0), (0, 128, 0)])
        for name, value in (("self_write", 16), ("redirects", 13), ("faults", 38)):
            steps = list(execute(words["stress_" + name]))
            self.assertEqual([step.request[2] for step in steps if step.request], [value, value])


if __name__ == "__main__":
    unittest.main()
