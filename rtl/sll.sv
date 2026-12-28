`timescale 1ns/1ps

// The same shift network sits between the CPU's execute-stage boundaries
// and between the launch and capture registers of sll_wave.
module sll_comb (
    input  logic [31:0] data,
    input  logic  [4:0] shamt,
    output logic [31:0] result
);
    assign result = data << shamt;
endmodule

module sll_wave (
    input  logic        clk,
    input  logic [31:0] data,
    input  logic  [4:0] shamt,
    output logic [31:0] result
);
    logic [31:0] data_q, shifted;
    logic  [4:0] shamt_q;

    sll_comb shifter (.data(data_q), .shamt(shamt_q), .result(shifted));

    // RTL captures the previous launch. Capturing an older launch would
    // depend on physical path delays, which zero-delay RTL cannot model.
    always_ff @(posedge clk) begin
        data_q  <= data;
        shamt_q <= shamt;
        result  <= shifted;
    end
endmodule

module sll_pipe (
    input  logic        clk,
    input  logic [31:0] data,
    input  logic  [4:0] shamt,
    output logic [31:0] result
);
    logic [31:0] data_q, partial_q;
    logic  [4:0] shamt_q;
    logic  [1:0] upper_q;

    always_ff @(posedge clk) begin
        data_q    <= data;
        shamt_q   <= shamt;
        partial_q <= data_q << shamt_q[2:0];
        upper_q   <= shamt_q[4:3];
        result    <= partial_q << {upper_q, 3'b000};
    end
endmodule
