`timescale 1ns/1ps

module rv32_surf_exec_miter #(
    parameter integer LATENCY = 3
) (
    input wire clk, reset, launch, sub,
    input wire [31:0] a, b,
    output wire ok
);
    wire valid;
    wire [31:0] result;
    rv32_surf_exec #(.LATENCY(LATENCY)) dut (
        .clk, .reset, .launch, .sub, .a, .b, .valid, .result
    );

    logic [LATENCY:0] issued;
    logic [31:0] expected [0:LATENCY];
    always_ff @(posedge clk) begin
        issued[0] <= !reset && launch;
        expected[0] <= sub ? a - b : a + b;
        for (integer i = 1; i <= LATENCY; i = i + 1) begin
            issued[i] <= !reset && issued[i-1];
            expected[i] <= expected[i-1];
        end
    end

    assign ok = valid == issued[LATENCY] &&
                result == (issued[LATENCY] ? expected[LATENCY] : 32'd0);
endmodule
