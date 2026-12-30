"""Build the shared PC and execution variant from the retimed RV32 source."""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE = ROOT / "rtl/rv32_surf_retimed.sv"
OUTPUT = HERE / "rv32_surf_burst.sv"


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"expected exactly one insertion point for {old!r}")
    return text.replace(old, new)


def controller():
    text = SOURCE.read_text().replace("rv32_surf_read", "rv32_burst_read")
    text = replace(text, """module rv32_surf_retimed #(
    parameter integer LATENCY = 3
) (""", "module rv32_surf_burst (")
    text = replace(text, "    typedef enum logic [4:0] {", """    localparam integer LATENCY = 1;
    typedef enum logic [4:0] {""")
    text = replace(text, "logic [31:0] imm, target, link;", "logic [31:0] imm;")
    text = replace(text, """        decoded.target = id.pc + decoded.imm;
        decoded.link = id.pc + 4;
""", "")
    start = text.index("    // The signed 12-bit JALR offset")
    end = text.index("    always_comb begin", start)
    text = text[:start] + """    // On a taken transfer, stop younger instructions at issue. The
    // offset and forwarded JALR operand travel together to the next burst.
    logic kill, redirect_pending, ctrl_launch, ctrl_valid;
    logic [1:0] low_target;
    logic [31:0] ctrl_base, ctrl_offset, ctrl_result;
    assign ctrl_base = ex.op == JALR ? a : ex.instr.pc;
    assign ctrl_offset = ex.imm;
    assign low_target = (ctrl_base[1:0] + ctrl_offset[1:0]) &
                        (ex.op == JALR ? 2'b10 : 2'b11);
    assign ctrl_launch = kill;
    assign ctrl_valid = redirect_pending;
    assign redirect = !reset && redirect_pending;
    assign target = ctrl_result & 32'hffff_fffe;

""" + text[end:]
    text = replace(text, "        target = ex.op == JALR ? {jump_hi, jump_lo[11:1], 1'b0} : ex.target;\n", "")
    text = replace(text, "            JAL, JALR: begin\n                taken = 1;\n                issued.result = ex.link;\n            end",
                   "            JAL, JALR: taken = 1;")
    text = replace(text, "        if (taken && target[1:0] != 0) issued.fault = 1;",
                   "        if (taken && low_target != 0) issued.fault = 1;")
    text = replace(text, "        redirect = issue && taken && !issued.fault;",
                   "        kill = issue && taken && !issued.fault;")
    start = text.index("    rv32_surf_exec #")
    end = text.index("    // A misaligned load", start)
    text = text[:start] + """    // The first wave advances fetch or forms the link of a jump.
    // The second computes the preceding issue's ALU result, address
    // or redirect. Both inputs stay fixed throughout the burst.
    tag_t current, captured;
    logic [31:0] first_a, second_a, second_b, first_q, second_q;
    logic second_sub;
    assign current = tags[0];
    assign first_a = pc;
    always_ff @(posedge clk) begin
        if (reset) begin
            redirect_pending <= 0;
            second_a <= 0;
            second_b <= 0;
            second_sub <= 0;
        end else begin
            redirect_pending <= kill;
            if (kill || surf_launch) begin
                second_a <= kill ? ctrl_base : surf_a;
                second_b <= kill ? ctrl_offset : surf_b;
                second_sub <= surf_sub;
            end
        end
    end
    rv32_surf_pair arithmetic (
        .clk, .first_a, .first_b(32'd4), .first_sub(1'b0),
        .second_a, .second_b, .second_sub, .first_q, .second_q
    );

    // Reuse the result field at MEM. A jump's link is ready here
    // before any instruction at its target can need the destination.
    always_comb begin
        captured = current;
        if (current.surf) captured.result = second_q;
        else if (redirect_pending) captured.result = first_q;
    end
    assign ctrl_result = second_q;
    assign surf_valid = mem.instr.valid && mem.surf;
    assign surf_result = mem.result;

""" + text[end:]
    text = replace(text, """            if (!stall) begin
                pc <= redirect ? target : pc + 4;
                id.valid <= !redirect;
                id.pc <= pc;
                id.insn <= imem_rdata;
                ex <= decoded;
                ex.instr.valid <= id.valid && !redirect;
            end""", """            if (kill || redirect_pending) begin
                // Fetch is invalid until the target arrives. Reuse the
                // PC register to supply the link base without a late mux.
                if (redirect) pc <= target;
                else pc <= ex.instr.pc;
                id.valid <= 0;
                ex.instr.valid <= 0;
            end else if (!stall) begin
                pc <= first_q;
                id.valid <= 1;
                id.pc <= pc;
                id.insn <= imem_rdata;
                ex <= decoded;
            end""")
    text = replace(text, "            for (int i = 1; i <= LATENCY; i++) tags[i] <= tags[i-1];",
                   "            tags[1] <= captured;")
    text = replace(text, "    assign mem_fault = mem.fault || (mem.surf && !surf_valid)",
                   "    assign mem_fault = mem.fault")
    text = replace(text, "i == LATENCY && slot.surf ? surf_result : slot.result;", "slot.result;")
    text = replace(text, "mem.load ? dmem_rdata : mem.surf ? surf_result : mem.result;",
                   "mem.load ? dmem_rdata : mem.result;")
    return "// Generated by surfing/control_burst/generate.py from rtl/rv32_surf_retimed.sv.\n" + text


def pulses():
    sys.path.insert(0, str(HERE.parent / "exec"))
    import pulses as generator

    profile, _ = generator.recipe("calibrated")
    p = json.loads(profile.read_bytes())
    graph = json.loads((HERE.parent / "exec/graph.json").read_bytes())
    if (p["period_ps"], p["latency"], p["receiver_ps"]) != (760, 3, 2116):
        raise ValueError("recheck burst phases for the new profile")
    text = generator.emit(graph, p)
    text = replace(text, "module rv32_surf_exec #", "module rv32_burst_graph #")
    # Only the fifth-to-first interval is long. In-flight assists still
    # propagate without gaps and the three drains repeat the last word.
    text = replace(text, "    time previous = 0;", """    time previous = 0;
    integer phase = 0;
    wire local_capture;
    assign #215 local_capture = clk;
    always @(posedge local_capture) result <= #335 receiver;""")
    text = replace(text, "        if (previous != 0 && $time - previous != PERIOD_PS)",
                   "        if (previous != 0 && $time - previous != (phase == 0 ? 3160 : PERIOD_PS))")
    text = replace(text, "        previous = $time;", """        previous = $time;
        phase = phase == 4 ? 0 : phase+1;""")
    text = replace(text, "        result <= !reset && issued[LATENCY-1] ? receiver : 32'd0;", "")
    # Count the two selected words in pair.sv, excluding repeated drain
    # inputs from the continuous-stream monitor.
    start = text.index("    always @(posedge inspect) begin")
    end = text.index("    assign {sum_t[0]", start)
    return text[:start] + text[end:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="regenerate the controller")
    parser.add_argument("--pulses", type=Path, help="emit the simulation-only five-pulse graph")
    args = parser.parse_args()
    expected = controller()
    if args.write:
        OUTPUT.write_text(expected)
    if not OUTPUT.is_file() or OUTPUT.read_text() != expected:
        parser.error("run python3 -B surfing/control_burst/generate.py --write")
    if args.pulses:
        if args.pulses.is_symlink() or args.pulses.resolve() in (SOURCE, OUTPUT):
            parser.error("use a separate build file for the pulse graph")
        args.pulses.parent.mkdir(parents=True, exist_ok=True)
        args.pulses.write_text(pulses())
    print("PASS shared controller matches retimed source and burst schedule")


if __name__ == "__main__":
    main()
