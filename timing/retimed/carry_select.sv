// Timing control for the existing launch and capture flops. Four
// equal-sized slices compute both possible sums in parallel.
module carry_select (
    input wire [64:0] tx,
    output wire [31:0] stored
);
    wire [31:0] a = tx[31:0];
    wire [31:0] b = tx[63:32] ^ {32{tx[64]}};
    wire [4:0] carry;
    assign carry[0] = tx[64];
    for (genvar i = 0; i < 4; i++) begin : slice
        wire [8:0] x = {1'b0, a[8*i +: 8]};
        wire [8:0] y = {1'b0, b[8*i +: 8]};
        wire [8:0] zero = x + y;
        wire [8:0] one = x + y + 9'd1;
        assign {carry[i+1], stored[8*i +: 8]} = carry[i] ? one : zero;
    end
endmodule
