module ordinary_proof (input wire [64:0] tx, output wire matches);
    wire [31:0] a = tx[31:0];
    wire [31:0] b = tx[63:32];
    wire [31:0] scalar, target;
    ordinary_add execute (.tx(tx), .stored(scalar));
    conventional_target branch (.tx(tx), .stored(target));

    // The branch target always adds, independent of the operation bit.
    assign matches = (scalar == (tx[64] ? a - b : a + b)) && (target == a + b);
endmodule
