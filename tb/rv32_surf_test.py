"""Exercise the RV32 checker using hand-written traces, without simulating RTL."""

from io import StringIO
from pathlib import Path
import tarfile
import unittest

from rv32_surf import check_root, compare, execute, image, metrics, schedule
from rv32_surf_programs import (branch, directed, dot, dot_burst, dot_directed, dot_kernel, imm,
                                original, reg, shadow_hazards, store)

ARCHIVE = Path(__file__).resolve().parents[2] / "wave-lab/traceview/rv32/traces.tar.xz"


class ReferenceTest(unittest.TestCase):
    def test_dot8_masks_and_result_timing(self):
        words = [imm("xori", 1, 0, -1), imm("ori", 2, 0, 3),
                 dot(2, 1, 1), dot(3, 1, 2), store(3, 0, 4)]
        self.assertEqual(sum(s.fault for s in execute(words)), 2)
        events = schedule(execute(words, dot8=True), 1)
        self.assertEqual(events[5, "D"], (8, 0xffffffff, 0xffffffff))
        self.assertEqual(events[7, "P"], (900, 900))
        self.assertEqual(events[8, "W"][-1], 1800)
        for cycle in (6, 7):
            self.assertEqual(events[cycle, "S"], (12, 0, 1))
        self.assertEqual(events[8, "E"], (12, 0, 4))
        # 1800 = 0x708, so only the low four lanes contribute.
        self.assertEqual(events[10, "P"], (225, 0))
        self.assertEqual(events[11, "M"], (16, 1, 4, 225))
        self.assertEqual(metrics(events, 1)["wb_to_store"], 1)

    def test_dot8_programs(self):
        burst = metrics(schedule(execute(dot_burst(), dot8=True), 1), 1)
        self.assertEqual((burst["dots"], burst["dot_pairs"], burst["stalls"]), (4096, 4095, 0))
        active = metrics(schedule(execute(dot_directed(), dot8=True), 1), 1)
        self.assertEqual((active["dots"], active["faults"], active["redirects"]), (19, 135, 1))
        kernel = dot_kernel()
        self.assertEqual(list(execute(kernel, dot8=True))[-1].request, (1, 4, 45805))
        image({"dot_kernel": kernel}, dot8=True)
        kernel[-1] = store(0, 0, 4)
        with self.assertRaisesRegex(ValueError, "dot product"):
            image({"dot_kernel": kernel}, dot8=True)

    def test_skip_only_inactive_clocks(self):
        runs = {"example": {"cycles": 10, "launches": 5}}
        self.assertEqual(check_root("SURF_ROOT slots=20 pulses=9", runs, 3)["pulses"], 9)
        for pulses in (8, 10, 20):
            with self.assertRaisesRegex(ValueError, "root pulses"):
                check_root(f"SURF_ROOT slots=20 pulses={pulses}", runs, 3)

    def test_known_reference_counts(self):
        for name, end, count, cycles, requests in (
                ("original", 240, 58, 85, 8), ("shift", 84, 18, 28, 3)):
            stats = metrics(schedule(execute(original(name, end)), 0), 0)
            self.assertEqual((stats["commits"], stats["cycles"], stats["requests"]),
                             (count, cycles, requests))

    def test_wait_for_new_writer_on_both_ports(self):
        words = [imm("ori", 1, 0, 4), imm("addi", 1, 0, -1), reg("add", 2, 1, 1)]
        events = schedule(execute(words), 3)
        for cycle in (5, 6, 7):
            self.assertEqual(events[cycle, "S"], (8, 1, 1))
        self.assertEqual(events[8, "E"], (8, 8, 8))
        self.assertEqual(events[8, "L"], (8, 0, 0xffffffff, 0xffffffff))
        self.assertEqual(events[13, "W"][-1], 0xfffffffe)

    def test_bad_load_reveals_older_wb(self):
        words = [imm("addi", 1, 0, 17), imm("lw", 1, 0, 2), reg("sub", 3, 0, 1)]
        events = schedule(execute(words), 3)
        self.assertNotIn((8, "M"), events)
        self.assertEqual(events[8, "E"], (8, 0, 16))
        self.assertEqual(events[8, "L"], (8, 1, 0, 17))
        self.assertEqual(events[9, "W"][2:], (1, 0, 0))

    def test_failed_load_unmasks_rf_while_other_port_is_waiting(self):
        words = [imm("addi", 1, 0, 19), imm("lw", 1, 0, 2), imm("lw", 2, 0, 4),
                 reg("sub", 3, 1, 2)]
        events = schedule(execute(words), 3)
        self.assertEqual(events[7, "S"], (12, 1, 1))
        self.assertEqual(events[8, "S"], (12, 0, 1))
        self.assertEqual(events[9, "S"], (12, 0, 1))
        self.assertEqual(events[10, "E"], (12, 0, 16))
        self.assertEqual(events[10, "L"][2], 19)

    def test_fault_matrix(self):
        steps = list(execute(shadow_hazards()))
        self.assertEqual(len(steps), 7560)
        self.assertEqual(sum(step.fault for step in steps), 972)
        self.assertEqual(sum(step.request is not None for step in steps), 828)
        self.assertTrue(all(not step.fault for step in steps if step.request))

    def test_misaligned_target_needs_branch_sources(self):
        words = [imm("addi", 2, 0, 1), branch("bne", 2, 0, 2), branch("beq", 2, 0, 2)]
        events = schedule(execute(words), 3)
        self.assertEqual(events[7, "E"], (4, 8, 0))
        self.assertEqual(events[12, "W"][2], 1)
        self.assertEqual(events[13, "W"][2], 0)
        self.assertEqual(metrics(events, 3)["redirects"], 0)

    @unittest.skipUnless(ARCHIVE.is_file(), "requires the sibling wave-lab trace archive")
    def test_older_ready_writer_is_rejected_in_vcs_trace(self):
        with tarfile.open(ARCHIVE, "r:xz") as archive:
            raw = archive.extractfile("rv32_surf_3.log").read().decode()
        name = "program directed\n"
        actual = name + raw.split(name)[1].split("program ")[0]
        events = schedule(execute(directed()), 3)
        compare(StringIO(actual), "directed", events)
        for correct, stale in (("8 E 00000008 8 8", "8 E 00000008 10 8"),
                               ("8 L 00000008 0 fffffff9", "8 L 00000008 0 00000003")):
            with self.assertRaisesRegex(ValueError, "directed: 8"):
                compare(StringIO(actual.replace(correct, stale, 1)), "directed", events)

    def test_exact_trace_rejects_corruption(self):
        words = [imm("addi", 1, 0, 9), store(1, 0, 0)]
        events = schedule(execute(words), 2)
        text = """program example
3 E 0 0 0
3 L 0 0 0 9
4 E 4 0 0
4 L 4 0 0 0
6 V 9
7 W 0 00900093 0 1 9
7 V 0
7 M 4 1 0 9
8 W 4 00102023 0 0 0
"""
        self.assertEqual(compare(StringIO(text), "example", events), events)
        self.assertEqual(metrics(events, 2)["wb_to_store"], 1)
        mutations = {
            "extra store": text.replace("6 V", "5 M 4 1 0 0\n6 V"),
            "missing valid": text.replace("6 V 9\n", ""),
            "valid on bubble": text.replace("6 V 9", "5 V 9\n6 V 9"),
            "wrong EX bypass": text.replace("4 E 4 0 0", "4 E 4 1 0"),
            "bad WB to SW": text.replace("7 M 4 1 0 9", "7 M 4 1 0 0"),
            "unknown PC": text.replace("8 W 4", "8 W x"),
            "truncated": text.split("8 W")[0],
        }
        for kind, bad in mutations.items():
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                compare(StringIO(bad), "example", events)


if __name__ == "__main__":
    unittest.main()
