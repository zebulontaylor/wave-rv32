`timescale 1ps/1fs

module target_miter (
    input wire clk, reset, launch,
    input wire [31:0] base, offset,
    output wire ok
);
    wire valid;
    wire [31:0] result;
    rv32_surf_target target (.clk, .reset, .launch, .base, .offset, .valid, .result);
    logic accepted, expected_valid;
    logic [31:0] request, expected;
    logic [1:0] low, alignment;
    always_ff @(posedge clk) begin
        accepted <= !reset && launch;
        request <= base + offset;
        low <= base[1:0] + offset[1:0];
        expected_valid <= !reset && accepted;
        expected <= !reset && accepted ? request : '0;
        alignment <= !reset && accepted ? low : '0;
    end
    assign ok = valid == expected_valid && result == expected && result[1:0] == alignment;
endmodule
