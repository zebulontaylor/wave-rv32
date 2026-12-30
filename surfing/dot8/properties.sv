`timescale 1ps/1fs

// The combinational network has its own certificate. Check its exact
// input and the return path with independent 10-bit data on each edge.
module dot_sequence (
    input wire clk, reset, launch,
    input wire [31:0] a, b,
    input wire [9:0] answer,
    output wire ok
);
    wire [9:0] lo, hi;
    wire [31:0] arg;
    wire valid;
    rv32_surf_dot_exec dut (.clk, .reset, .launch, .a, .b, .valid, .lo, .hi, .answer, .arg);
    logic accepted, expected;
    logic [31:0] low_word, high_word;
    logic [9:0] first;
    logic [19:0] result;
    always_ff @(negedge clk) first <= answer;
    always_ff @(posedge clk) begin
        accepted <= !reset && launch;
        low_word <= {b[15:0], a[15:0]};
        high_word <= {b[31:16], a[31:16]};
        expected <= !reset && accepted;
        result <= !reset && accepted ? {answer, first} : '0;
    end
    assign ok = (!accepted || arg == (clk ? low_word : high_word))
                && valid == expected && {hi, lo} == result;
endmodule
