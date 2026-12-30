"""Exercise the independent schedule and reject individual bad trace fields."""

from io import StringIO
import unittest

from run import compare, execute, imm, issue_events, jal, pulse_events, reg, store

WORDS = [imm("addi", 1, 0, 12), imm("addi", 1, 0, 20),
         imm("lw", 1, 0, 2), imm("addi", 0, 0, 5),
         reg("add", 2, 1, 0), store(2, 0, 4)]


class TraceTests(unittest.TestCase):
    def test_overlapping_writers(self):
        steps = list(execute(WORDS))
        owners = issue_events(steps, "scoreboard")
        # Two arithmetic writers, then a faulting load to their destination.
        self.assertEqual([owners[n, "B"][0] >> 6 for n in range(3, 7)],
                         [0b000011, 0b001110, 0b111000, 0])
        for mode, final in [("scoreboard", 9), ("busy", 9), ("serial", 14)]:
            events = issue_events(steps, mode)
            self.assertEqual(events[final, "M"], (1, 4, 20))
            self.assertEqual(events[3, "I0"][-1], 6 if mode == "serial" else 0)
        busy = issue_events(steps, "busy")
        self.assertEqual([busy[n, "B"][0] for n in range(3, 7)], [2, 2, 2, 0])

    def test_link_cannot_clear_older_load_before_alignment(self):
        for offset in (2, 4):
            words = [imm("lw", 1, 0, 0), jal(1, offset), reg("add", 2, 1, 0)]
            events = issue_events(list(execute(words)), "busy")
            self.assertEqual(events[4, "B"], (2,))
            self.assertEqual(events[7, "W0"][2], int(offset == 2))

    def test_mutations(self):
        expected = issue_events(list(execute(WORDS)), "scoreboard")
        pulse_events(expected, 0, 5500, 1000)

        def read(rows):
            lines = ["program probe"]
            for (n, kind), values in sorted(rows.items()):
                lines.append(f"{n} {kind} " + " ".join(f"{v:x}" for v in values))
            return compare(StringIO("\n".join(lines)), "probe", expected)

        self.assertEqual(read(expected), expected)
        for key, field in [((4, "B"), 0), ((6, "W1"), 4), ((9, "M"), 2),
                           ((4, "P"), 2), ((4, "P"), 6), ((4, "P"), 8), ((4, "P"), 9)]:
            with self.subTest(key=key, field=field):
                changed = list(expected[key])
                changed[field] ^= 1
                with self.assertRaises(ValueError):
                    read({**expected, key: tuple(changed)})
        with self.assertRaises(ValueError):
            read({**expected, (6, "M"): (1, 4, 0)})
        with self.assertRaises(ValueError):
            read({k: v for k, v in expected.items() if k != (4, "P")})


if __name__ == "__main__":
    unittest.main()
