// The same launch and return flops surround each independent adder.
module rv32_surf_pair (
    input wire clk,
    input wire [31:0] first_a, first_b, second_a, second_b,
    input wire first_sub, second_sub,
    output wire [31:0] first_q, second_q
);
    ordinary_add first (.tx({first_sub, first_b, first_a}), .stored(first_q));
`ifdef SECOND
    ordinary_add second (.tx({second_sub, second_b, second_a}), .stored(second_q));
`else
    assign second_q = 0;
`endif
endmodule
