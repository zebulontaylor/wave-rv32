`timescale 1ns/1ps

// Give the independent operation expressions the same registered boundary.
module rv32_logic_direct (
    input  logic        clk,
    input  logic [4:0]  op,
    input  logic [31:0] a, b,
    output logic [31:0] result
);
    logic [4:0] code;
    logic [31:0] left, right;
    wire [31:0] next_value;

    rv32_logic_reference operations (code, left, right, next_value);

    always_ff @(posedge clk) begin
        code <= op;
        left <= a;
        right <= b;
        result <= next_value;
    end
endmodule
