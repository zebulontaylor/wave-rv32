`timescale 1ps/1fs

// The low two bits of every committed PC are zero. A fault selects PC+4.
module rv32_cut_step (
    input wire [29:0] pc,
    input wire [31:0] insn, left, right,
    output wire [29:0] next_pc,
    output wire [30:0] enables,
    output wire [31:0] result, store_data,
    output wire [4:0] rd,
    output wire load, store, fault, redirect
);
    wire [6:0] opcode = insn[6:0];
    wire [2:0] funct = insn[14:12];
    wire [6:0] upper = insn[31:25];
    wire lui = opcode == 7'h37;
    wire auipc = opcode == 7'h17;
    wire op = opcode == 7'h33;
    wire imm = opcode == 7'h13;
    wire lw = opcode == 7'h03 && funct == 2;
    wire sw = opcode == 7'h23 && funct == 2;
    wire branch = opcode == 7'h63 && funct[2:1] != 1;
    wire jal = opcode == 7'h6f;
    wire jalr = opcode == 7'h67 && funct == 0;
    wire check_upper = op || funct == 1 || funct == 5;
    wire arithmetic = (op || imm) && (!check_upper || upper == 0 ||
                      (upper == 7'h20 && ((op && funct == 0) || funct == 5)));
    wire legal = lui || auipc || arithmetic || lw || sw || branch || jal || jalr;

    // A branch compares both registers while the shared adder forms its target.
    wire [31:0] pc_bytes = {pc, 2'b00};
    wire [29:0] sequential = pc + 30'd1;
    wire [31:0] i_imm = {{20{insn[31]}}, insn[31:20]};
    wire [31:0] s_imm = {{20{insn[31]}}, upper, insn[11:7]};
    wire [31:0] b_imm = {{20{insn[31]}}, insn[7], insn[30:25], insn[11:8], 1'b0};
    wire [31:0] u_imm = {insn[31:12], 12'b0};
    wire [31:0] j_imm = {{12{insn[31]}}, insn[19:12], insn[20], insn[30:21], 1'b0};
    wire [31:0] rhs = imm ? i_imm : right;
    wire [31:0] a = (branch || auipc || jal) ? pc_bytes : left;
    wire [31:0] b = branch ? b_imm : jal ? j_imm : auipc ? u_imm :
                    sw ? s_imm : op ? right : i_imm;
    wire subtract = op && funct == 0 && insn[30];
    wire [31:0] sum = a + (b ^ {32{subtract}}) + {31'b0, subtract};

    wire unsigned_less = left < rhs;
    wire signed_less = left[31] != rhs[31] ? left[31] : unsigned_less;
    wire condition = funct[2] ? (funct[1] ? unsigned_less : signed_less) : left == rhs;
    wire taken = jal || jalr || (branch && (condition ^ funct[0]));
    wire bad_target = sum[1] || (!jalr && sum[0]);
    assign fault = !legal || (taken && bad_target) || ((lw || sw) && |sum[1:0]);
    assign redirect = taken && !fault;
    assign next_pc = redirect ? sum[31:2] : sequential;
    assign load = lw && !fault;
    assign store = sw && !fault;

    wire signed [32:0] extended = {left[31] & insn[30], left};
    wire [32:0] shifted = extended >>> rhs[4:0];
    wire [31:0] low = funct[1] ? {31'b0, funct[0] ? unsigned_less : signed_less} :
                      funct[0] ? left << rhs[4:0] : sum;
    wire [31:0] high = funct[1] ? (funct[0] ? left & rhs : left | rhs) :
                       funct[0] ? shifted[31:0] : left ^ rhs;
    wire [31:0] value = funct[2] ? high : low;

    // LW and SW present the effective address on the result bus.
    assign result = arithmetic ? value : lui ? u_imm :
                    (jal || jalr) ? {sequential, 2'b00} : sum;
    assign store_data = right;
    assign rd = (fault || branch || sw) ? 5'd0 : insn[11:7];
    for (genvar index = 1; index <= 31; index++)
        assign enables[index-1] = rd == index;
endmodule

module rv32_cut_read (
    input wire [991:0] regs,
    input wire [4:0] rs1, rs2,
    output wire [31:0] left, right
);
    wire [1023:0] words = {regs, 32'b0};
    assign left = words[32*rs1 +: 32];
    assign right = words[32*rs2 +: 32];
endmodule
