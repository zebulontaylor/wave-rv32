"""Bind the CPU operation codes to the two independent logic implementations."""

import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from .lower import HERE, RTL, check_reference, compile_logic, digest


class OperationCodes(unittest.TestCase):
    def test_supported_codes_match_controller(self):
        src = (HERE.parents[1]/"rtl/rv32_surf_ops.sv").read_text()
        enum = re.search(r"typedef enum logic\s*\[4:0\]\s*\{([^}]+)\}\s*op_t;", src)
        self.assertIsNotNone(enum)
        names = [name.strip() for name in enum[1].split(",")]
        expected = "SLL SLT SLTU XOR_OP SRL SRA OR_OP AND_OP LUI BEQ BNE BLT BGE BLTU BGEU".split()
        codes = [names.index(name) for name in expected]
        actual = re.findall(r"5'd(\d+):\s*result\s*=", (HERE/"reference.sv").read_text())
        self.assertEqual(list(map(int, actual)), codes)


@unittest.skipUnless(shutil.which("yosys"), "Yosys required for RTL SAT")
class LogicProof(unittest.TestCase):
    def test_both_rails_and_launch_order(self):
        with TemporaryDirectory() as tmp:
            graph = compile_logic(Path(tmp), [RTL])
        stats = json.loads((HERE/"logic_stats.json").read_text())
        self.assertEqual(digest(graph), stats["graph_sha256"])
        self.assertEqual(graph["launch"], [f"{p}[{i}]" for p, n in (("op", 5), ("a", 32), ("b", 32))
                                           for i in range(n)])
        self.assertEqual(graph["capture"], [f"result[{i}]" for i in range(32)])
        levels = {n["id"]: n["level"] for n in graph["nodes"]}
        self.assertEqual({levels[i] for i in graph["outputs"]}, {graph["depth"]})

    def test_reference_rejects_shift_and_sign_mutations(self):
        check_reference()
        with TemporaryDirectory() as tmp:
            changed = Path(tmp)/"changed.sv"
            for before, after in ((">>>", ">>"), ("left[31] !=", "left[31] ==")):
                with self.subTest(change=before):
                    changed.write_text(RTL.read_text().replace(before, after, 1))
                    with self.assertRaises(subprocess.CalledProcessError) as error:
                        check_reference(changed)
                    self.assertIn("proof did fail", error.exception.stderr)
