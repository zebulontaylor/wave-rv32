module rv32_logic_proof (
    input  wire        clk,
    input  wire [4:0]  op,
    input  wire [31:0] a, b,
    output wire        ok
);
    wire [31:0] actual, expected;
    reg [31:0] first, second;

    rv32_surf_logic dut (clk, op, a, b, actual);
    rv32_logic_reference reference (op, a, b, expected);
    always @(posedge clk) begin
        first <= expected;
        second <= first;
    end
    assign ok = actual == second;
endmodule
