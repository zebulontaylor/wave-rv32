// Time the 69 logic inputs and 32 registered outputs at the same
// electrical boundary as the arithmetic graphs. No transit flops.
(* blackbox *)
module rv32_logic_region (
    input wire [68:0] tx,
    output wire [31:0] stored
);
endmodule

module rv32_surf_logic_exec #(parameter integer LATENCY = 1) (
    input logic clk, reset, launch,
    input logic [4:0] op,
    input logic [31:0] a, b,
    output logic valid,
    output logic [31:0] result
);
    wire [68:0] word = launch ? {op, b, a} : '0;
    wire [68:0] launch_d;
    wire [31:0] stored;
    logic [68:0] tx;
    logic [31:0] captured;
    logic pending;
    for (genvar i = 0; i < 69; i++) begin : drive
        sky130_fd_sc_hd__buf_12 driver (.A(word[i]), .X(launch_d[i]));
    end
    for (genvar i = 0; i < 32; i++) begin : isolate
        sky130_fd_sc_hd__buf_2 driver (.A(captured[i]), .X(result[i]));
    end
    rv32_logic_region region (.tx, .stored);
    always_ff @(posedge clk) begin
        tx <= launch_d;
        captured <= stored;
        pending <= !reset && launch;
        valid <= !reset && pending;
    end
endmodule
