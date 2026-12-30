// The macro owns the operand holding bank, serializer, DOT4 and temporary
// low result. The CPU samples both partials on the following core edge.
(* blackbox *)
module rv32_dot_region (
    input wire [63:0] word,
    input wire request,
    output wire [19:0] halves
);
endmodule

module rv32_surf_dot_exec (
    input  logic clk, reset, launch,
    input  logic [31:0] a, b,
    output logic valid,
    output logic [9:0] lo, hi
);
    logic [63:0] operands;
    logic [19:0] partials;
    logic pending;
    wire [19:0] halves;
    rv32_dot_region region (.word(operands), .request(launch), .halves(halves));
    always_ff @(posedge clk) begin
        operands <= {b, a};
        partials <= halves;
        pending <= !reset && launch;
        valid <= !reset && pending;
    end
    assign {hi, lo} = partials;
endmodule
