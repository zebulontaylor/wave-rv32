// Timing control only. Keep the same edge contract and launch on the
// same instructions, with a conventional combinational add between flops.
module rv32_surf_exec #(
    parameter integer LATENCY = 1
) (
    input  logic clk, reset, launch, sub,
    input  logic [31:0] a, b,
    output logic valid,
    output logic [31:0] result
);
    (* keep *) logic [64:0] tx;
    (* keep *) logic [31:0] captured;
    logic pending;
    wire [31:0] operand = tx[63:32] ^ {32{tx[64]}};
    always_ff @(posedge clk) begin
        tx <= launch ? {sub, b, a} : '0;
        captured <= tx[31:0] + operand + {31'b0, tx[64]};
        pending <= !reset && launch;
        valid <= !reset && pending;
    end
    assign result = captured;
endmodule
