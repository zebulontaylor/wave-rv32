"""Cross-check target launch, readiness, and redirect costs on short instruction streams."""

import unittest

from rv32_surf import execute, schedule
from rv32_surf_control import targets
from rv32_surf_programs import branch, imm, jal, reg, store


class TargetTest(unittest.TestCase):
    def test_indirect_link_ages_out(self):
        # The jump at PC 4 receives 13, clears bit zero and lands at PC 12.
        words = [imm("addi", 1, 0, 13), imm("jalr", 2, 1, 0), store(2, 0, 0),
                 imm("addi", 3, 2, 1)]
        steps = list(execute(words))
        self.assertEqual(schedule(steps, 1)[8, "E"], (12, 4, 0))
        events, _, _ = targets(steps)
        self.assertEqual(events[5, "C"], (13, 0))
        self.assertEqual(events[7, "U"], (13,))
        self.assertEqual(events[8, "T"], (12,))
        self.assertEqual(events[10, "E"], (12, 0, 0))
        self.assertFalse(any(k == "M" for n, k in events))

    def test_saved_candidate_while_branch_waits(self):
        words = [imm("lw", 1, 0, 4), branch("bne", 1, 0, 12), store(0, 0, 4),
                 jal(1, 8), imm("ori", 2, 0, 4)]
        events, meta, _ = targets(list(execute(words)), wide=True)
        self.assertEqual(meta, {3: (4, "pc", 4, 12)})
        self.assertEqual(events[5, "U"], (16,))
        self.assertEqual(events[5, "S"], (4, 1, 0))
        self.assertEqual(events[6, "E"], (4, 4, 0))
        self.assertEqual(events[8, "Q"], (1,))
        self.assertIn((8, "K"), events)
        self.assertEqual(events[9, "T"], (16,))

    def test_bad_target_and_untaken_branch(self):
        words = [imm("jalr", 3, 0, 3), branch("bne", 0, 0, -2), jal(1, 2)]
        steps = list(execute(words))
        self.assertEqual([s.fault for s in steps], [True, False, True])
        for burst in (True, False):
            events, meta, _ = targets(steps, burst=burst)
            self.assertEqual(len(meta), 0 if burst else 2)
            self.assertFalse(any(k in ("K", "R") for n, k in events))

    def test_logic_input_and_x0(self):
        words = [imm("xori", 1, 0, -1), imm("srai", 0, 1, 31), reg("sltu", 2, 0, 1)]
        steps = list(execute(words))
        events, _, classes = targets(steps, wide=True)
        self.assertEqual(events[4, "S"], (4, 1, 0))
        self.assertEqual(events[5, "O"], (4, 8, 0xffffffff, 0x41f))
        self.assertEqual(events[7, "Q"], (0xffffffff,))
        self.assertEqual(events[8, "Q"], (1,))
        self.assertEqual(classes, {"logic.sltu": 1, "logic.xor": 1})


if __name__ == "__main__":
    unittest.main()
