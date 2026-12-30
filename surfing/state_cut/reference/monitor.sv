`timescale 1ps/1fs

module monitor (
    input wire [29:0] pc,
    input wire [991:0] regs,
    input wire [31:0] instruction,
    input wire [159:0] responses,
    input wire [`STATE_BITS-1:0] arbitrary,
    output wire reset_ok, read_ok, fetch_ok, ex_ok, mem_ok, wb_ok, rf_ok, ok
);
    wire [31:0] left, right, result, store_data, a [0:4], b [0:4];
    wire [29:0] next_pc;
    wire [30:0] enables;
    wire [4:0] rd;
    wire load, store, fault, taken;
    rv32_cut_read ports (.regs, .rs1(instruction[19:15]), .rs2(instruction[24:20]), .left, .right);
    // Prove these substitutions at the same time as the execution check.
    // Sharing these already-selected operands keeps the ALU proof local.
    wire [6:0] opcode = instruction[6:0];
    wire has_b = opcode == 7'h33 || opcode == 7'h23 || opcode == 7'h63;
    wire has_a = has_b || opcode == 7'h13 || opcode == 7'h03 || opcode == 7'h67;
    assign read_ok = (!has_a || left == a[2]) && (!has_b || right == b[2]);
    rv32_cut_step step (.pc, .insn(instruction), .left(has_a ? a[2] : left),
                        .right(has_b ? b[2] : right), .next_pc, .enables,
                        .result, .store_data, .rd, .load, .store, .fault, .redirect(taken));
    wire [31:0] write_data = load ? responses[96 +: 32] : result;

    // Pack PC and x0..x31 low in the state vector. All other flops start empty.
    wire [`STATE_BITS-1:0] state [0:5];
    assign state[0] = {{(`STATE_BITS-1056){1'b0}}, regs, 32'b0, pc, 2'b00};
    wire [31:0] fetch [0:4], addr [0:4], data [0:4], commit_pc [0:4], insn [0:4], value [0:4];
    wire [4:0] dest [0:4];
    wire [4:0] stall, redirect, read, write, valid, bad, id_valid, ex_valid;
    wire [3:0] unchanged;
    for (genvar j = 0; j < 4; j++)
        assign unchanged[j] = state[j+1][32 +: 1024] == {regs, 32'd0};
    for (genvar n = 0; n < 5; n++) begin : cycles
        rv32_core cpu (
            .clk(1'b0), .reset(1'b0), .before_state(state[n]), .after_state(state[n+1]),
            .imem_rdata(n == 0 ? instruction : 32'h00000013), .imem_addr(fetch[n]),
            .dmem_addr(addr[n]), .dmem_wdata(data[n]), .dmem_rdata(responses[32*n +: 32]),
            .stall(stall[n]), .redirect(redirect[n]), .dmem_read(read[n]), .dmem_write(write[n]),
            .commit_valid(valid[n]), .commit_pc(commit_pc[n]), .commit_insn(insn[n]),
            .commit_fault(bad[n]), .commit_rd(dest[n]), .commit_data(value[n]),
            .id_valid(id_valid[n]), .ex_valid(ex_valid[n]), .operand_a(a[n]), .operand_b(b[n])
        );
    end

    // Fall-through was fetched at n=1. A redirect replaces both younger slots
    // and fetches the target at n=3.
    assign fetch_ok = fetch[0] == {pc, 2'b00} && stall == 0 &&
        (taken ? (!id_valid[3] && !ex_valid[3] && fetch[3] == {next_pc, 2'b00})
               : fetch[1] == {next_pc, 2'b00});
    assign ex_ok = redirect == {2'b0, taken, 2'b0};
    assign mem_ok = read == {1'b0, load, 3'b0} && write == {1'b0, store, 3'b0} &&
        (!(load || store) || addr[3] == result) && (!store || data[3] == store_data);
    assign wb_ok = valid == 5'b10000 &&
        {commit_pc[4], insn[4], bad[4], dest[4]} == {pc, 2'b00, instruction, fault, rd} &&
        (rd == 0 || value[4] == write_data);
    wire [991:0] expected_regs;
    wire [30:0] selected;
    for (genvar i = 0; i < 31; i++) begin
        assign selected[i] = dest[4] == i + 1;
        assign expected_regs[32*i +: 32] = enables[i] ? value[4] : regs[32*i +: 32];
    end
    assign rf_ok = (&unchanged) && selected == enables &&
        state[5][32 +: 1024] == {expected_regs, 32'd0};

    wire [`STATE_BITS-1:0] cleared;
    wire reading, writing;
    rv32_core reset_case (
        .clk(1'b0), .reset(1'b1), .before_state(arbitrary), .after_state(cleared),
        .imem_rdata(instruction), .dmem_rdata(responses[31:0]), .dmem_read(reading), .dmem_write(writing)
    );
    assign reset_ok = !reading && !writing && cleared == 0;
    assign ok = reset_ok && read_ok && fetch_ok && ex_ok && mem_ok && wb_ok && rf_ok;
endmodule
