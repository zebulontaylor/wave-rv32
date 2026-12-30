`timescale 1ps/1fs

// The register banks define the function for surfing.lower. The executable
// core connects to the resulting graph without instantiating these banks.
module rv32_cut_full (
    input wire clk,
    input wire [29:0] pc,
    input wire [31:0] insn,
    input wire [991:0] regs,
    output logic [29:0] next_pc,
    output logic [30:0] enables,
    output logic [31:0] result, store_data,
    output logic [4:0] rd,
    output logic load, store, fault, redirect
);
    logic [29:0] address;
    logic [31:0] word;
    logic [991:0] bank;
    wire [31:0] left, right;
    wire [133:0] effects;
    always_ff @(posedge clk) begin
        {address, word, bank} <= {pc, insn, regs};
        {next_pc, enables, result, store_data, rd, load, store, fault, redirect} <= effects;
    end
    rv32_cut_read ports (.regs(bank), .rs1(word[19:15]), .rs2(word[24:20]), .left, .right);
    rv32_cut_effects cpu (.pc(address), .insn(word), .left, .right, .effects);
endmodule

module rv32_cut_ports (
    input wire clk,
    input wire [29:0] pc,
    input wire [31:0] insn, left, right,
    output logic [29:0] next_pc,
    output logic [30:0] enables,
    output logic [31:0] result, store_data,
    output logic [4:0] rd,
    output logic load, store, fault, redirect
);
    logic [29:0] address;
    logic [31:0] word, a, b;
    wire [133:0] effects;
    always_ff @(posedge clk) begin
        {address, word, a, b} <= {pc, insn, left, right};
        {next_pc, enables, result, store_data, rd, load, store, fault, redirect} <= effects;
    end
    rv32_cut_effects cpu (.pc(address), .insn(word), .left(a), .right(b), .effects);
endmodule

module rv32_cut_effects (
    input wire [29:0] pc,
    input wire [31:0] insn, left, right,
    output wire [133:0] effects
);
    wire [29:0] next_pc;
    wire [30:0] enables;
    wire [31:0] result, store_data;
    wire [4:0] rd;
    wire load, store, fault, redirect;
    rv32_cut_step decode (.*);
    assign effects = {next_pc, enables, result, store_data, rd, load, store, fault, redirect};
endmodule

module rv32_cut_writeback (
    input wire clk, load,
    input wire [31:0] result, response,
    output logic [31:0] data
);
    logic read_word;
    logic [31:0] alu, ram;
    always_ff @(posedge clk) begin
        {read_word, alu, ram} <= {load, result, response};
        data <= read_word ? ram : alu;
    end
endmodule
