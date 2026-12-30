`timescale 1ns/1ps

// Arithmetic specification for the registered region compiler.
module rv32_surf_operation (
    input  logic        clk,
    input  logic [31:0] a, b,
    input  logic        sub,
    output logic [31:0] result
);
    logic [31:0] left, right;
    logic subtract;

    always_ff @(posedge clk) begin
        left <= a;
        right <= b;
        subtract <= sub;
        result <= left + (right ^ {32{subtract}}) + subtract;
    end
endmodule
