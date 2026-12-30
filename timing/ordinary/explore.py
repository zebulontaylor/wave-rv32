"""Compare carry-select slice widths between the CPU's SKY130 launch and capture cells."""

import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "surf"))
from screen import CHECKS, CORNERS, digest, run

PARTITIONS = [
    (8, 8, 8, 8), (4, 6, 6, 8, 8), (4, 8, 10, 10), (5, 7, 9, 11),
    (6, 7, 8, 11), (4,) * 8, (6, 6, 6, 7, 7), (4, 4, 5, 6, 6, 7),
    (3, 4, 5, 6, 7, 7), (5, 8, 9, 10), (6, 8, 8, 10), (7, 7, 9, 9),
    (5, 6, 7, 7, 7), (6, 8, 9, 9), (6, 6, 7, 7, 6), (7, 8, 8, 9),
]
SELECTED = {
    "scalar": (HERE.parent / "control/ordinary_add.sv", (7, 7, 9, 9)),
    "target": (HERE / "target.sv", (4, 6, 6, 8, 8)),
}
TOP = {"scalar": "ordinary_add", "target": "conventional_target"}


def generate(unit, widths, parallel):
    """Emit the two RTL families, including the target's constant operation input."""
    module = "ordinary_add" if unit == "scalar" else "target_slices"
    rtl = f"""module {module}(input wire [64:0] tx,output wire [31:0] stored);
    wire [31:0] a = tx[31:0];
    wire [31:0] b = tx[63:32];
    wire sub = tx[64];
"""
    if parallel:
        chains = [("add", "b", "1'b0"), ("subtract", "~b", "1'b1")]
        expression = "sub ? subtract : add"
    else:
        rtl += "    wire [31:0] y = b ^ {32{sub}};\n"
        chains = [("result", "y", "sub")]
        expression = "result"

    for name, operand, carry in chains:
        rtl += f"    wire [31:0] {name};\n    wire [31:0] {name}_b = {operand};\n"
        lo = 0
        for width in widths:
            hi = lo + width - 1
            group = f"{name}_{lo}"
            rtl += f"""    wire [{width}:0] {group}_x = {{1'b0,a[{hi}:{lo}]}};
    wire [{width}:0] {group}_y = {{1'b0,{name}_b[{hi}:{lo}]}};
    wire [{width}:0] {group}_zero = {group}_x + {group}_y;
    wire [{width}:0] {group}_one = {group}_x + {group}_y + 1'b1;
    wire {group}_cout;
    assign {{{group}_cout, {name}[{hi}:{lo}]}} = {carry} ? {group}_one : {group}_zero;
"""
            carry = group + "_cout"
            lo += width
        if lo != 32:
            raise ValueError(f"wrong operand width in {widths}")
    rtl += f"    assign stored = {expression};\nendmodule\n"
    if unit == "target":
        rtl += """
module conventional_target(input wire [64:0] tx, output wire [31:0] stored);
    target_slices addition (.tx({1'b0, tx[63:0]}), .stored(stored));
endmodule
"""
    return rtl


def banks(top):
    # JALR clears bit zero. The target bank captures only bits 1 through 31.
    low = int(top == TOP["target"])
    rtl = f"""module banks(input clk, input [64:0] tx, output [31:{low}] stored);
    wire [64:0] q;
    wire [31:0] d;
    {top} scalar_unit (.tx(q), .stored(d));
"""
    for name, bits, src, dst in (("l", range(65), "tx", "q"), ("c", range(low, 32), "d", "stored")):
        for i in bits:
            rtl += (f"    sky130_fd_sc_hd__dfxtp_1 {name}{i} "
                    f"(.CLK(clk), .D({src}[{i}]), .Q({dst}[{i}]));\n")
    return rtl + "endmodule\n"


def measure(path, lib, unit):
    path.mkdir()
    log = run(["sta", "-threads", "1", "-no_init", "-exit", str(HERE / "banks.tcl")],
              path, "sta.log", LIB=str(lib), CAPTURES="31" if unit == "target" else "32")
    if re.search(r"^(Error|Warning):", log, re.M):
        raise ValueError(f"STA diagnostics in {path}")
    checks = {k: (path / f"{k}.rpt").read_text().count("(VIOLATED)") for k in CHECKS}
    paths = {sense: (int(slack), start, end) for sense, slack, start, end in
             re.findall(r"^PATH (min|max) (-?\d+) (\S+) (\S+)", log, re.M)}
    setup, start, end = paths["max"]
    slew, pin = re.search(r"^SLEW (\d+) (\S+)", log, re.M).groups()
    pulse = re.search(r"\((high|low)\)\s+[.\d]+\s+[.\d]+\s+([-\d.]+)",
                      (path / "margins.rpt").read_text())
    return dict(setup_ps=4600 - setup, hold_ps=paths["min"][0], start=start, end=end,
                peak_slew_ps=int(slew), peak_pin=pin, violations=checks,
                pulse=pulse[1], pulse_margin_ps=math.floor(1000 * float(pulse[2])))


def trial(path, libs, unit, rtl):
    path.mkdir()
    top = TOP[unit]
    tt = libs[CORNERS[0]]
    (path / "adder.sv").write_text(rtl)
    (path / "banks.v").write_text(banks(top))
    (path / "abc.constr").write_text("set_driving_cell sky130_fd_sc_hd__buf_2\nset_load 0\n")
    (path / "map.ys").write_text(f"""read_verilog -sv adder.sv
synth -top {top} -flatten -noabc
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{tt}" -constr abc.constr
clean -purge
write_verilog -noattr -noexpr mapped.v
read_liberty -lib -ignore_miss_func "{tt}"
check -assert
tee -o area.json stat -json -liberty "{tt}"
""")
    run(["yosys", "-s", "map.ys"], path, "map.log")
    stats = json.loads((path / "area.json").read_text())["design"]
    if stats.get("sequential_area", 0):
        raise ValueError(f"unexpected storage in {path}")
    corners = {corner: measure(path / corner, lib, unit) for corner, lib in libs.items()}
    print(path.name, {k: c["setup_ps"] for k, c in corners.items()}, flush=True)
    return dict(area_um2=stats["area"], mapped_sha256=digest(path / "mapped.v"), corners=corners)


def prove(out, tt):
    # Use the Liberty Boolean functions to check both selected maps together.
    (out / "proof.ys").write_text(f"""read_liberty -ignore_miss_func "{tt}"
read_verilog -sv scalar/mapped.v target/mapped.v "{HERE / 'proof.sv'}"
prep -top ordinary_proof -flatten
check -assert
sat -verify -prove matches 1 -show tx
""")
    run(["yosys", "-s", "proof.ys"], out, "proof.log")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sweep", action="store_true", help="also map the other partitions at TT")
    args = parser.parse_args()
    out = Path(tempfile.mkdtemp(prefix="ordinary."))
    print(out, flush=True)
    libs = {c: Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{c}.lib" for c in CORNERS}
    sources = [Path(__file__), HERE / "banks.tcl", HERE / "proof.sv", HERE / "check.ys",
               HERE.parent / "surf/screen.py", *(f for f, _ in SELECTED.values())]
    data = dict(sources={str(f.relative_to(ROOT)): digest(f) for f in sources},
                libraries={lib.name: digest(lib) for lib in libs.values()},
                yosys=run(["yosys", "-V"], out, "yosys.version").strip(),
                sta=run(["sta", "-version"], out, "sta.version").strip())
    for unit, (source, selected) in SELECTED.items():
        if source.read_text() != generate(unit, selected, True):
            raise ValueError(f"{source} differs from the selected partition")
        data[unit] = trial(out / unit, libs, unit, source.read_text())
    prove(out, libs[CORNERS[0]])
    if args.sweep:
        for unit, (_, selected) in SELECTED.items():
            rows = {}
            for widths in PARTITIONS:
                for family in ("invert", "parallel"):
                    parallel = family == "parallel"
                    label = family + "-" + "-".join(map(str, widths))
                    if parallel and widths == selected:
                        entry = data[unit]
                    else:
                        entry = trial(out / f"{unit}-{label}", {CORNERS[0]: libs[CORNERS[0]]},
                                      unit, generate(unit, widths, parallel))
                    tt = entry["corners"][CORNERS[0]]
                    rows[label] = dict(setup_ps=tt["setup_ps"], hold_ps=tt["hold_ps"],
                                       peak_slew_ps=tt["peak_slew_ps"], area_um2=entry["area_um2"],
                                       mapped_sha256=entry["mapped_sha256"])
            data[unit]["sweep_tt"] = rows
    (out / "summary.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
