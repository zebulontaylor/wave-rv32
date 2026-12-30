"""Certify both rails of the shared DOT4 and the alternating-edge CPU protocol."""

from collections import Counter
from pathlib import Path
import subprocess
import tempfile

from emit import emit, load
from extract import HERE, validate
from generate import EDA
from surfing.lower import Region
from surfing.lower.arithmetic import _substitute, terms
from surfing.lower.prove import prove_cells


def certify(graph):
    region = Region.read(EDA / "frontend/dot4.json", [EDA.parent / "wave-array/rtl/dot4.sv"])
    validate(graph, region)
    if any(graph["output_invert"]) or any(any(n["invert"]) for n in graph["nodes"]):
        raise ValueError("weighted proof requires positive inputs")
    if list(graph["input_bits"]) != [i//2 for i in range(64)]:
        raise ValueError("wrong duplicate input packing")
    # Map physical polynomial variables back to RTL bits only after
    # substituting every actual carry, parity and partial product.
    poly = _substitute(graph, enumerate(graph["outputs"]), 10)
    actual = Counter()
    for inputs, weight in poly.items():
        actual[tuple(graph["input_bits"][x] for x in inputs)] += weight
    [(offset, width, reference)] = terms(region)
    if offset or width != 10 or sum(reference.values()) != 900 or reference != actual:
        raise ValueError("physical product coefficients differ from the wave-array RTL")


def reference(graph):
    # Use ordinary one-bit operations to independently check the emitted
    # dual-rail pin order, including the two copies of every TX.
    lines = ["module dot_miter(input [31:0] word, output ok);",
             "    wire [9:0] sum_t, sum_f;", "    wire [305:0] z;",
             "    rv32_surf_dot4 dut (.word, .sum_t, .sum_f);"]
    for i, bit in enumerate(graph["input_bits"]):
        lines.append(f"    assign z[{i}] = word[{bit}];")
    for node in graph["nodes"]:
        inputs = [f"z[{i}]" for i in node["args"]]
        if node["op"] == "smaj":
            x, y, z = inputs
            expr = f"({x}&{y}) | ({z}&({x}|{y}))"
        else:
            expr = (" & " if node["op"] == "sand" else " ^ ").join(inputs)
        lines.append(f"    assign z[{node['id']}] = {expr};")
    gold = ", ".join(f"z[{i}]" for i in reversed(graph["outputs"]))
    lines += ["    assign ok = (sum_t == {" + gold + "}) && (sum_f == ~sum_t);", "endmodule"]
    return "\n".join(lines)


def check(graph):
    dut = HERE / "rv32_surf_dot_exec.sv"

    def prove(top, extra, commands, source=dut):
        program = (f"hierarchy -check -top {top}; proc; flatten; techmap; opt; "
                   "abc -g simple; opt; check -assert; " + commands)
        subprocess.run(["yosys", "-q", "-f", "verilog -sv -noautowire", "-p", program,
                        source, extra], check=True)

    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)/"reference.sv"
        path.write_text(reference(graph))
        prove("dot_miter", path, "sat -prove ok 1 -verify -timeout 30")
    print("PASS emitted shared hardware, both rails", flush=True)
    # Expose the two ports of the one proven combinational instance.
    # This preserves the DUT's actual flops, controls and operand mux.
    text = dut.read_text()
    instance = "rv32_surf_dot4 shared_dot (.word, .sum_t, .sum_f);"
    header = "module rv32_surf_dot_exec ("
    if text.count(instance) != 1 or text.count(header) != 1:
        raise ValueError("expected one shared DOT4")
    text = text.replace(header, header+"input [9:0] answer, output [31:0] arg,")
    text = text.replace(instance, "assign arg=word; assign sum_t=answer; assign sum_f=~answer;")
    # clk2fflogic samples inputs from the preceding step. At step 2
    # the first rising edge therefore consumes reset from step 1.
    clocks = " ".join(f"-set-at {i} clk {1-i%2}" for i in range(1, 10))
    with tempfile.TemporaryDirectory() as temp:
        source = Path(temp) / "interface.sv"
        source.write_text(text)
        prove("dot_sequence", HERE / "properties.sv",
              f"clk2fflogic; opt; sat -seq 9 {clocks} -set-at 1 reset 1 "
              "-prove-skip 1 -prove ok 1 -verify -timeout 30; "
              f"sat -seq 9 {clocks} -prove-skip 3 -prove ok 1 -verify -timeout 30", source)
    print("PASS one-cycle return, reset and arbitrary-state windows")


if __name__ == "__main__":
    emit(check=True)
    g, _ = load()
    prove_cells()
    certify(g)
    print("PASS RTL certificate, 64 weighted products, 900 maximum per half", flush=True)
    check(g)
