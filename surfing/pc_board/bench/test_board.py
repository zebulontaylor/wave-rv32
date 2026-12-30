"""Check the PC-only trace parser and scheduling invariants without running RTL."""

from io import StringIO
import unittest

from run import HOLD, OPEN, compare, imm, predict, rail_levels, reg, store


def trace(events):
    rows = ["program sample"]
    for (cycle, kind), values in sorted(events.items()):
        rows.append(f"{cycle} {kind} " + " ".join(f"{value:x}" for value in values))
    return StringIO("\n".join(rows) + "\n")


class TestBoard(unittest.TestCase):
    def setUp(self):
        self.rom = [imm("addi", 1, 0, 5), imm("addi", 2, 0, 3),
                    reg("add", 3, 1, 2), store(3, 0, 0)]
        _, self.events, _ = predict(self.rom, "board", [OPEN, HOLD, HOLD], 0)
        # Stand-in values let the comparison test run without generated graph files.
        self.events[2, "P"] = (0xb, 0x6)

    def test_two_waiting(self):
        self.assertEqual(self.events[3, "D"], (3, 1))
        self.assertEqual(self.events[4, "A"], (3, 3))
        self.assertEqual(self.events[6, "I"], (0, 8, self.rom[2]))
        self.assertEqual(compare(trace(self.events), "sample", self.events), self.events)

    def test_corruption(self):
        for kind in ("S", "I", "P", "A", "D", "H", "E", "M", "W"):
            key = next(k for k in self.events if k[1] == kind)
            row = self.events[key]
            for i, value in enumerate(row):
                altered = self.events.copy()
                altered[key] = (*row[:i], value ^ 1, *row[i+1:])
                with self.subTest(kind=kind, index=i), self.assertRaises(ValueError):
                    compare(trace(altered), "sample", self.events)
        cycle, = [n for n, k in self.events if k == "M"]
        altered = self.events.copy()
        transfer = altered.pop((cycle, "M"))
        with self.assertRaises(ValueError):
            compare(trace(altered), "sample", self.events)
        altered[cycle, "M"] = altered[cycle-1, "M"] = transfer
        with self.assertRaises(ValueError):
            compare(trace(altered), "sample", self.events)

    def test_service_grant(self):
        _, events, _ = predict(self.rom, "service", [], 0)
        requests = [n for n, k in events if k == "H"]
        self.assertEqual(len(requests), 2)
        self.assertNotIn((requests[0], "M"), events)
        self.assertEqual(events[requests[1], "M"], (1, 0, 8))

    def test_level_identity(self):
        # Two equal-depth paths. Invert only the low bit at the first gate.
        graph = dict(inputs=[0, 1], nodes=[
            dict(level=i, op="sbuf", args=[2*(i-1)+j], invert=[i == 1 and j == 0])
            for i in range(1, 57) for j in range(2)])
        words = [1, 2, 0, 3, 2]
        flipped = [w ^ 1 for w in words]
        self.assertEqual(rail_levels(graph, words, False), [flipped, flipped])
        self.assertEqual(rail_levels(graph, words, True), [words, flipped])


if __name__ == "__main__":
    unittest.main()
