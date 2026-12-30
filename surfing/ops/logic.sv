`timescale 1ns/1ps

module rv32_surf_logic (
    input  logic        clk,
    input  logic [4:0]  op,
    input  logic [31:0] a, b,
    output logic [31:0] result
);
    logic [4:0]  code;
    logic [31:0] left, right;

    // Reversing the bit order around a right shifter implements SLL.
    function automatic [31:0] reverse_bits(input logic [31:0] value);
        for (int i = 0; i < 32; i++)
            reverse_bits[i] = value[31-i];
    endfunction

    wire [31:0] shift_in = code == 5'd3 ? reverse_bits(left) : left;
    wire signed [32:0] extended = {code == 5'd8 && left[31], shift_in};
    wire [32:0] shifted = extended >>> right[4:0];
    wire equal = left == right;
    wire less_unsigned = left < right;
    wire less_signed = left[31] != right[31] ? left[31] : less_unsigned;

    always_ff @(posedge clk) begin
        code <= op;
        left <= a;
        right <= b;
        case (code)
            5'd3:         result <= reverse_bits(shifted[31:0]);
            5'd4, 5'd17:  result <= {31'b0, less_signed};
            5'd5, 5'd19:  result <= {31'b0, less_unsigned};
            5'd6:         result <= left ^ right;
            5'd7, 5'd8:   result <= shifted[31:0];
            5'd9:         result <= left | right;
            5'd10:        result <= left & right;
            5'd11:        result <= right;
            5'd15:        result <= {31'b0, equal};
            5'd16:        result <= {31'b0, !equal};
            5'd18:        result <= {31'b0, !less_signed};
            5'd20:        result <= {31'b0, !less_unsigned};
            default:      result <= '0;
        endcase
    end
endmodule
