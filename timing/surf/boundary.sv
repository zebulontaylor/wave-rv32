// Timing model only. The mapping script exposes these ports to separate
// controller timing from the pulse circuit and its receiver latches.
(* blackbox *)
module rv32_surf_region (
    input wire [64:0] tx,
    output wire [31:0] stored
);
endmodule

module rv32_surf_exec #(
    parameter integer LATENCY = 3
) (
    input  logic clk, reset, launch, sub,
    input  logic [31:0] a, b,
    output logic valid,
    output logic [31:0] result
);
    logic [64:0] tx;
    wire [31:0] stored;
    logic [31:0] captured;
    logic [LATENCY:0] pending;

    wire [64:0] word = launch ? {sub, b, a} : '0;
    wire [64:0] launch_d;
`ifdef DRIVE_LAUNCH
    for (genvar i = 0; i < 65; i++) begin : drive
        sky130_fd_sc_hd__buf_12 driver (.A(word[i]), .X(launch_d[i]));
    end
    for (genvar i = 0; i < 32; i++) begin : isolate
        sky130_fd_sc_hd__buf_2 driver (.A(captured[i]), .X(result[i]));
    end
`else
    assign launch_d = word;
    assign result = captured;
`endif

    rv32_surf_region region (.tx, .stored);
    always_ff @(posedge clk) begin
        tx <= launch_d;
        captured <= stored;
        pending <= reset ? '0 : {pending[LATENCY-1:0], launch};
    end
    assign valid = pending[LATENCY];
endmodule
