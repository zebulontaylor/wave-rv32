"""Time a synchronous adder inside the exact L1 controller gate netlist."""

import json
import os
import tempfile

from testmap import CORNERS, HERE, ROOT, Path, digest, map_core, measure, run


def replace_once(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"Unexpected mapped netlist for {before}")
    return text.replace(before, after)


def main():
    libs = [Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{c}.lib" for c in CORNERS]
    build = ROOT / "build" / "timing"
    build.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="retimed-fixed.", dir=build))
    print(out, flush=True)
    settings = dict(latency=1, conventional=True, period_ps=6200,
                    high_ps=380, capture_ps=0, advance_ps=0)
    scripts = ["timing/surf/screen.py", "timing/surf/paths.tcl",
               "timing/retimed/testmap.py", "timing/retimed/paths.tcl",
               "timing/retimed/insert.py"]
    result = dict(settings=settings, libraries={p.name: digest(p) for p in libs},
                  scripts={p: digest(ROOT / p) for p in scripts},
                  yosys=run(["yosys", "-V"], out, "yosys.version").strip(),
                  sta=run(["sta", "-version"], out, "sta.version").strip())

    _, names, core = map_core(out, False, 1, libs[0])
    src = HERE / "carry_select.sv"
    (out / "adder.ys").write_text(f"""read_verilog -sv "{src}"
synth -top carry_select -flatten -noabc
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{libs[0]}" -constr abc.constr
clean -purge
write_verilog -noattr -noexpr adder.v
read_liberty -lib -ignore_miss_func "{libs[0]}"
check -assert
tee -o adder.json stat -json -liberty "{libs[0]}"
""")
    run(["yosys", "-s", "adder.ys"], out, "adder.log")
    area = json.loads((out / "adder.json").read_text())["design"]
    if area.get("sequential_area", 0) != 0:
        raise ValueError("Combinational adder gained a register")
    core["adder_um2"] = area["area"]
    core["area_um2"] += core["adder_um2"]

    # Leave the mapped cells, net names, Q-pin groups and clock pins intact.
    # Only the top name, port directions and macro connection change.
    mapped = out / "mapped.v"
    controller = out / "controller.v"
    mapped.rename(controller)
    text = replace_once(controller.read_text(), "module rv32_surf_core(",
                        "module rv32_surf_retimed(")
    text = replace_once(text, ", macro_stored, macro_tx);", ");")
    text = replace_once(text, "  input [31:0] macro_stored;\n", "")
    text = replace_once(text, "  output [64:0] macro_tx;\n", "")
    text = replace_once(text, "endmodule",
                        "  carry_select alu (.tx(macro_tx), .stored(macro_stored));\nendmodule")
    mapped.write_text((out / "adder.v").read_text() + "\n" + text)
    core["inputs"]["controller.v"] = core["inputs"]["mapped.v"]
    core["inputs"][str(src.relative_to(ROOT))] = digest(src)
    core["inputs"]["mapped.v"] = digest(mapped)
    core["corners"] = {corner: measure(out / corner, "rv32_surf_retimed", names, lib, settings)
                       for corner, lib in zip(CORNERS, libs)}
    result["core"] = core
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
