// Timing comparison only. Both reductions see their own four-lane slice
// of the same registered operands, and drive the same partial-sum flops.
module parallel_dot (
    input wire [63:0] word,
    output wire [19:0] halves
);
    for (genvar h = 0; h < 2; h++) begin : half
        wire [15:0] a = word[16*h +: 16];
        wire [15:0] b = word[32+16*h +: 16];
        wire [7:0] p0 = a[3:0]   * b[3:0];
        wire [7:0] p1 = a[7:4]   * b[7:4];
        wire [7:0] p2 = a[11:8]  * b[11:8];
        wire [7:0] p3 = a[15:12] * b[15:12];
        assign halves[10*h +: 10] = ({2'b0, p0} + p1) + ({2'b0, p2} + p3);
    end
endmodule
