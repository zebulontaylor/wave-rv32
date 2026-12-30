`timescale 1ns/1ps

module rv32_logic_reference (
    input  logic [4:0]  op,
    input  logic [31:0] a, b,
    output logic [31:0] result
);
    always_comb begin
        case (op)
            5'd3:  result = a << b[4:0];
            5'd4:  result = {31'b0, $signed(a) < $signed(b)};
            5'd5:  result = {31'b0, a < b};
            5'd6:  result = a ^ b;
            5'd7:  result = a >> b[4:0];
            5'd8:  result = $signed(a) >>> b[4:0];
            5'd9:  result = a | b;
            5'd10: result = a & b;
            5'd11: result = b;
            5'd15: result = {31'b0, a == b};
            5'd16: result = {31'b0, a != b};
            5'd17: result = {31'b0, $signed(a) < $signed(b)};
            5'd18: result = {31'b0, $signed(a) >= $signed(b)};
            5'd19: result = {31'b0, a < b};
            5'd20: result = {31'b0, a >= b};
            default: result = 32'b0;
        endcase
    end
endmodule
