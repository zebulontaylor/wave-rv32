`timescale 1ps/1fs

// The proof script exposes the state wires on the flattened core. They
// begin unconstrained, so step two checks an arbitrary transition.
module rv32_cut_proof (
    input wire clk, reset,
    input wire [31:0] imem_rdata, dmem_rdata,
    output wire ok
);
    wire [29:0] pc, next_pc;
    wire [991:0] regs;
    wire [31:0] imem_addr, dmem_addr, dmem_wdata, commit_pc, commit_insn, commit_data;
    wire dmem_read, dmem_write, commit_valid, commit_fault, stall, redirect;
    wire [4:0] commit_rd, rd;
    rv32_state_cut dut (.*);

    wire [31:0] left, right, result, store_data;
    wire [30:0] enables;
    wire load, store, fault, taken;
    rv32_cut_read ports (.regs, .rs1(imem_rdata[19:15]), .rs2(imem_rdata[24:20]), .left, .right);
    rv32_cut_step step (.insn(imem_rdata), .redirect(taken), .*);
    wire [31:0] data = load ? dmem_rdata : result;
    reg [29:0] expected_pc;
    reg [991:0] expected_regs;
    reg effects_ok;
    always @(posedge clk) begin
        expected_pc <= reset ? 0 : next_pc;
        for (integer i = 0; i < 31; i = i+1)
            expected_regs[32*i +: 32] <= reset ? 0 :
                (rd == i+1 ? data : regs[32*i +: 32]);
        effects_ok <= imem_addr == {pc, 2'b00} && !stall && commit_valid == !reset &&
            dmem_read == (!reset && load) && dmem_write == (!reset && store) &&
            redirect == (!reset && taken) && (reset ||
            ({commit_pc, commit_insn, commit_fault, commit_rd, commit_data, dmem_addr, dmem_wdata}
             == {imem_addr, imem_rdata, fault, rd, data, result, store_data}));
    end
    assign ok = effects_ok && pc == expected_pc && regs == expected_regs;
endmodule
