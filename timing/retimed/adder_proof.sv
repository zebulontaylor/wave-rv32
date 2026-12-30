module adder_proof(input wire [64:0] tx, output wire matches);
    wire [31:0] stored;
    carry_select dut (.tx(tx), .stored(stored));
    wire [31:0] a = tx[31:0];
    wire [31:0] b = tx[63:32];
    assign matches = stored == (tx[64] ? a - b : a + b);
endmodule
