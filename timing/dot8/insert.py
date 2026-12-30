"""Replace only the serialized DOT4 region in a mapped DOT8 controller."""
import json
import re


def insert(path, rtl, lib, core, run, digest):
    (path / "parallel.ys").write_text(f"""read_verilog -sv "{rtl}"
synth -top parallel_dot -flatten -noabc
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{lib}" -constr abc.constr
clean -purge
write_verilog -noattr -noexpr parallel.v
read_liberty -lib -ignore_miss_func "{lib}"
check -assert
tee -o parallel.json stat -json -liberty "{lib}"
""")
    run(["yosys", "-s", "parallel.ys"], path, "parallel.log")
    stats = json.loads((path / "parallel.json").read_text())["design"]
    if stats.get("sequential_area", 0) != 0:
        raise ValueError("Parallel arithmetic includes additional registers")

    # Make the dot ports local nets while keeping all launch and capture
    # cells. The scalar macro and every controller cell stay connected.
    old = path / "controller.v"
    mapped = path / "mapped.v"
    mapped.rename(old)
    text = old.read_text()
    for pattern, after in (
        (r", dot_halves, dot_request\s*, dot_word\);", ");"),
        (r"  input \[19:0\] dot_halves;\n", ""),
        (r"  output \[63:0\] dot_word;\n", ""),
        (r"  output dot_request;\n", ""),
        (r"endmodule", "  parallel_dot unit (.word(dot_word), .halves(dot_halves));\nendmodule"),
    ):
        text, n = re.subn(pattern, after, text)
        if n != 1:
            raise ValueError(f"Expected one netlist match for {pattern}")
    mapped.write_text((path / "parallel.v").read_text() + "\n" + text)
    core["controller_sha256"] = core["mapped_sha256"]
    core["mapped_sha256"] = digest(mapped)
    core["parallel_um2"] = stats["area"]
    core["area_um2"] += stats["area"]
