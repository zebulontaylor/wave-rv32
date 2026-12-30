`timescale 1ns/1ps

// A valid launch produces one asserted rail per bit. A bubble is all spacers.
module rv32_surf_exec #(
    parameter integer LATENCY = 3
) (
    input  logic        clk, reset, launch, sub,
    input  logic [31:0] a, b,
    output logic        valid,
    output logic [31:0] result
);
    logic [64:0] launch_t, launch_f;
    wire [31:0] sum_t, sum_f;

    always_ff @(posedge clk) begin
        if (reset || !launch) begin
            launch_t <= '0;
            launch_f <= '0;
        end else begin
            launch_t <= {sub, b, a};
            launch_f <= ~{sub, b, a};
        end
    end

    rv32_surf_graph #(.LATENCY(LATENCY)) graph (
        .clk, .reset, .launch_t, .launch_f, .sum_t, .sum_f
    );
    assign result = sum_t;
    assign valid = &(sum_t ^ sum_f);
endmodule
