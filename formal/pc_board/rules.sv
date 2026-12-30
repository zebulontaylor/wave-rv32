// Possible sources and destination by opcode, before legality or alignment
// is known. Use equality checks on tags independently of the RTL busy RAM.
module tags (
    input wire [31:0] word,
    output reg serial, use_a, use_b, reserve,
    output wire [4:0] a, b, rd,
    output wire [30:0] mask
);
    always @* begin
        {serial, use_a, use_b, reserve} = 4'b0000;
        case (word[6:0])
            7'h33: {serial, use_a, use_b, reserve} = 4'b0111;
            7'h13: {serial, use_a, use_b, reserve} = 4'b0101;
            7'h17, 7'h37: {serial, use_a, use_b, reserve} = 4'b0001;
            7'h03, 7'h67: {serial, use_a, use_b, reserve} = 4'b1101;
            7'h23, 7'h63: {serial, use_a, use_b, reserve} = 4'b1110;
            7'h6f: {serial, use_a, use_b, reserve} = 4'b1001;
        endcase
    end
    assign a = use_a ? word[19:15] : 0;
    assign b = use_b ? word[24:20] : 0;
    assign rd = reserve ? word[11:7] : 0;
    for (genvar i = 0; i < 31; i++)
        assign mask[i] = rd == i+1;
endmodule

module rules (
    input wire [31:0] word, left, right, other_a, other_b,
    input wire [29:0] pc,
    output wire destination, control_flow, unchanged, ok
);
    wire serial, use_a, use_b;
    wire [4:0] possible;
    tags decode (.word, .serial, .use_a, .use_b, .rd(possible));
    wire [29:0] target [0:1];
    wire [30:0] enable [0:1];
    wire [31:0] result [0:1], store_data [0:1];
    wire [4:0] rd [0:1];
    wire [1:0] load, store, fault, redirect;
    for (genvar i = 0; i < 2; i++)
        rv32_cut_step execute (
            .pc, .insn(word), .left(i == 0 || use_a ? left : other_a),
            .right(i == 0 || use_b ? right : other_b),
            .next_pc(target[i]), .enables(enable[i]), .result(result[i]),
            .store_data(store_data[i]), .rd(rd[i]), .load(load[i]),
            .store(store[i]), .fault(fault[i]), .redirect(redirect[i])
        );
    wire [30:0] writes;
    for (genvar j = 0; j < 31; j++)
        assign writes[j] = rd[0] == j+1;
    assign destination = (rd[0] == 0 || rd[0] == possible) && writes == enable[0];
    assign control_flow = serial || (!load[0] && !store[0] && !redirect[0] && target[0] == pc+1'b1);
    assign unchanged =
        {target[0], enable[0], rd[0], load[0], store[0], fault[0], redirect[0]} ==
        {target[1], enable[1], rd[1], load[1], store[1], fault[1], redirect[1]} &&
        (!(load[0] || store[0] || rd[0] != 0) || result[0] == result[1]) &&
        (!store[0] || store_data[0] == store_data[1]);
    assign ok = destination && control_flow && unchanged;
endmodule
