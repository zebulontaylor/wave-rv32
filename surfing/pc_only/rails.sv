`timescale 1ps/1fs

// The settled model exposes every terminal polarity for the full CPU step
// and independently checks writeback for arbitrary data and select inputs.
module rv32_pc_rails (
    input wire [29:0] pc,
    input wire [991:0] regs,
    input wire [31:0] insn, result, response,
    input wire load,
    output wire ok
);
    wire [31:0] left, right;
    wire [133:0] expected, one, zero;
    wire [31:0] value, inverse;
    rv32_cut_read ports (.regs, .rs1(insn[19:15]), .rs2(insn[24:20]), .left, .right);
    rv32_cut_step step (
        .pc, .insn, .left, .right, .next_pc(expected[29:0]), .enables(expected[60:30]),
        .result(expected[92:61]), .store_data(expected[124:93]), .rd(expected[129:125]),
        .load(expected[130]), .store(expected[131]), .fault(expected[132]), .redirect(expected[133])
    );
    rv32_pc_primary primary (.launch(1'b1), .pc, .regs, .insn, .one, .zero);
    rv32_pc_return wb (.launch(1'b1), .load, .result, .response, .one(value), .zero(inverse));
    assign ok = one == expected && zero == ~expected &&
                value == (load ? response : result) && inverse == ~value;
endmodule
