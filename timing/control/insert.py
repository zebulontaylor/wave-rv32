"""Connect conventional logic between the exact same mapped interface banks."""
import json
import re


def insert(path, root, lib, core, run, digest, ops):
    # Only addition is reachable here. Tying the selector at synthesis
    # avoids timing an impossible subtract transition across the adder.
    target = path / "addition.sv"
    target.write_text((root / "timing/retimed/carry_select.sv").read_text() + """
module conventional_target(input wire [64:0] tx, output wire [31:0] stored);
    carry_select addition (.tx({1'b0, tx[63:0]}), .stored(stored));
endmodule
""")
    functions = [("ctrl", "conventional_target", target, 65)]
    if ops:
        # The cone's independent RV32 reference is purely combinational.
        rtl = path / "operations.sv"
        rtl.write_text((root / "surfing/ops/reference.sv").read_text() + """
module conventional_logic(input wire [68:0] tx, output wire [31:0] stored);
    rv32_logic_reference logic_path (
        .op(tx[68:64]), .a(tx[31:0]), .b(tx[63:32]), .result(stored)
    );
endmodule
""")
        functions.append(("logic", "conventional_logic", rtl, 69))

    mapped = path / "mapped.v"
    old = path / "controller.v"
    mapped.rename(old)
    text = old.read_text()
    modules = []
    for key, top, rtl, width in functions:
        (path / f"{key}.ys").write_text(f"""read_verilog -sv "{rtl}"
synth -top {top} -flatten -noabc
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{lib}" -constr abc.constr
clean -purge
write_verilog -noattr -noexpr {key}.v
read_liberty -lib -ignore_miss_func "{lib}"
check -assert
tee -o {key}.json stat -json -liberty "{lib}"
""")
        run(["yosys", "-s", f"{key}.ys"], path, key + ".log")
        stats = json.loads((path / f"{key}.json").read_text())["design"]
        if stats.get("sequential_area", 0) != 0:
            raise ValueError("comparison circuit gained a register")
        core[key + "_um2"] = stats["area"]
        core["area_um2"] += stats["area"]
        for pattern in (rf",\s*{key}_stored\s*,\s*{key}_tx", rf"  input \[31:0\] {key}_stored;\n",
                        rf"  output \[{width-1}:0\] {key}_tx;\n"):
            text, n = re.subn(pattern, "", text)
            if n != 1:
                raise ValueError(f"unexpected netlist for {pattern}")
        instance = f"  {top} {key}_unit (.tx({key}_tx), .stored({key}_stored));"
        text = text.replace("endmodule", instance + "\nendmodule")
        modules.append((path / f"{key}.v").read_text())
    mapped.write_text("\n".join(modules + [text]))
    core["mapped_sha256"] = digest(mapped)
