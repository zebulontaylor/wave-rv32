module pair_proof(
    input wire [31:0] first_a, first_b, second_a, second_b,
    input wire first_sub, second_sub,
    output wire matches
);
    wire [31:0] first_q, second_q;
    rv32_surf_pair arithmetic(.clk(1'b0), .first_a, .first_b, .first_sub,
                              .second_a, .second_b, .second_sub, .first_q, .second_q);
    wire [31:0] expected_first = first_sub ? first_a - first_b : first_a + first_b;
`ifdef SECOND
    wire [31:0] expected_second = second_sub ? second_a - second_b : second_a + second_b;
`else
    wire [31:0] expected_second = 0;
`endif
    assign matches = first_q == expected_first && second_q == expected_second;
endmodule
