"""Check that each generated controller preserves the shared hardware boundaries."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import alternatives, generate
else:
    import alternatives
    import generate


HERE = Path(__file__).resolve().parent
PAIR = HERE.parents[1] / "control_burst/pair.sv"


def elaborate(source, serial=None):
    top = source.stem
    parameters = "" if serial is None else f"chparam -set SERIAL_WAW {serial} {top}"
    with tempfile.TemporaryDirectory() as tmp:
        script = f"""
read_verilog -lib -sv "{PAIR}"
read_verilog -sv "{source}"
{parameters}
hierarchy -check -top {top}
rename -top checked_core
proc
opt
check -assert
write_json design.json
"""
        run = subprocess.run(["yosys", "-Qq", "-p", script], cwd=tmp, text=True,
                             capture_output=True)
        if run.returncode:
            raise AssertionError(run.stderr)
        modules = json.loads((Path(tmp) / "design.json").read_text())["modules"]
    return modules["checked_core"], modules


class ControllerTest(unittest.TestCase):
    def test_checked_in_sources(self):
        self.assertEqual(generate.generate(), generate.OUTPUT.read_text())
        for variant in ("busy", "raw"):
            self.assertEqual(alternatives.alternate(variant),
                             (HERE / f"rv32_surf_{variant}.sv").read_text())

    def test_missing_decode_anchor_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "changed.sv"
            source.write_text(generate.SOURCE.read_text().replace("rv32_dual_read", "new_read"))
            for module, make in ((generate, generate.generate),
                                 (alternatives, lambda: alternatives.alternate("busy"))):
                with patch.object(module, "SOURCE", source), self.assertRaises(ValueError):
                    make()

    def test_one_shared_pair_and_matching_ports(self):
        def interface(top):
            return {name: (port["direction"], len(port["bits"]))
                    for name, port in top["ports"].items()}

        baseline, _ = elaborate(generate.SOURCE)
        for variant, serial in (("raw", None), ("busy", None), ("scoreboard", 0), ("scoreboard", 1)):
            with self.subTest(variant=variant, serial=serial):
                top, modules = elaborate(HERE / f"rv32_surf_{variant}.sv", serial)
                self.assertEqual(interface(top), interface(baseline))
                cells = top["cells"]
                self.assertEqual([k for k, v in cells.items() if v["type"] == "rv32_surf_pair"],
                                 ["arithmetic"])
                readers = [modules[cell["type"]]["ports"] for cell in cells.values()
                           if "_read" in cell["type"] and not cell["type"].startswith("$mem")]
                self.assertEqual(len(readers), 4)
                for ports in readers:
                    self.assertEqual("destinations" in ports, variant != "scoreboard")
                    self.assertEqual("blocked" in ports, variant != "busy")
                    self.assertEqual("raw" in ports, variant == "raw")
                nets = top["netnames"]
                if variant == "busy":
                    bits = nets["waiting"]["bits"]
                    self.assertEqual(bits[0], "0")
                    self.assertEqual(len(set(bits[1:])), 31)
                if variant == "scoreboard":
                    rows = [nets[f"scoreboard[{r}]"]["bits"] for r in range(32)]
                    self.assertEqual(rows[0], ["0"] * 6)
                    self.assertEqual(len({bit for row in rows[1:] for bit in row}), 186)


if __name__ == "__main__":
    unittest.main()
