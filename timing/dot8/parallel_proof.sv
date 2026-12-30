module parallel_proof(input logic [31:0] a, b, output wire ok);
    wire [19:0] halves;
    parallel_dot dut (.word({b, a}), .halves);
    logic [9:0] lo, hi;
    always_comb begin
        lo = 0;
        hi = 0;
        for (int i = 0; i < 4; i++) begin
            lo = lo + a[4*i +: 4] * b[4*i +: 4];
            hi = hi + a[16+4*i +: 4] * b[16+4*i +: 4];
        end
    end
    assign ok = halves == {hi, lo} && lo <= 900 && hi <= 900;
endmodule
