`timescale 1ps/1fs

module rv32_state_cut (
    input  wire clk, reset,
    output wire [31:0] imem_addr,
    input  wire [31:0] imem_rdata,
    output wire dmem_read, dmem_write,
    output wire [31:0] dmem_addr, dmem_wdata,
    input  wire [31:0] dmem_rdata,
    output wire commit_valid,
    output wire [31:0] commit_pc, commit_insn,
    output wire commit_fault,
    output wire [4:0] commit_rd,
    output wire [31:0] commit_data,
    output wire stall, redirect
);
    logic [29:0] pc;
    logic [991:0] regs;
    wire [29:0] next_pc;
    wire [30:0] enables;
    wire load, store, taken;

    rv32_cut_path path (
        .clk, .pc, .regs, .insn(imem_rdata), .response(dmem_rdata),
        .next_pc, .enables, .rd(commit_rd), .data(commit_data),
        .address(dmem_addr), .store_data(dmem_wdata),
        .load, .store, .fault(commit_fault), .redirect(taken)
    );
    assign imem_addr = {pc, 2'b00};
    assign commit_pc = imem_addr;
    assign commit_insn = imem_rdata;
    assign commit_valid = !reset;
    assign dmem_read = !reset && load;
    assign dmem_write = !reset && store;
    assign redirect = !reset && taken;
    assign stall = 1'b0;

    // The next launch reads the result of this edge, including an LW response.
    always_ff @(posedge clk) begin
        if (reset) begin
            pc <= 0;
            regs <= 0;
        end else begin
            pc <= next_pc;
            for (int i = 0; i < 31; i++)
                if (enables[i]) regs[32*i +: 32] <= commit_data;
        end
    end
endmodule

module rv32_cut_path (
    input wire clk,
    input wire [29:0] pc,
    input wire [991:0] regs,
    input wire [31:0] insn, response,
    output wire [29:0] next_pc,
    output wire [30:0] enables,
    output wire [4:0] rd,
    output wire [31:0] data, address, store_data,
    output wire load, store, fault, redirect
);
    wire [133:0] one, zero;
    rv32_cut_primary first (.clk, .pc, .insn, .regs, .one, .zero);

    // In manifest order the address/result occupies bits 61..92 and load bit 130.
    // These 33 receivers hold the memory port stable through the writeback wave.
    rv32_cut_hold memory (
        .one({one[130], one[92:61]}), .zero({zero[130], zero[92:61]}),
        .held({load, address})
    );
    wire [100:0] other_t, other_f;
    rv32_cut_bridge align (
        .clk, .in_t({one[133:131], one[129:93], one[60:0]}),
        .in_f({zero[133:131], zero[129:93], zero[60:0]}),
        .one(other_t), .zero(other_f)
    );
    assign {redirect, fault, store, rd, store_data, enables, next_pc} = other_t;

    // An idle data port can return X. Encode a known zero at its transmitters.
    wire [31:0] unused_false;
    rv32_cut_return writeback (
        .clk, .load, .result(address), .response(load ? response : 32'b0),
        .one(data), .zero(unused_false)
    );
endmodule
