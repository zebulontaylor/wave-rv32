    // The packed types bind to the CPU's live pipeline slots.
    typedef struct packed {
        logic valid;
        logic [31:0] pc, insn;
    } instruction_t;
    typedef struct packed {
        instruction_t instr;
        logic [4:0] op, rs1, rs2, rd;
        logic [31:0] imm;
        logic surf, memory, pairable;
    } execute_t;
    typedef struct packed {
        instruction_t instr;
        logic surf, load, store, fault;
        logic [4:0] rd;
        logic [31:0] result;
    } tag_t;
    typedef struct packed {
        logic valid;
        logic [31:0] pc, insn;
        logic fault;
        logic [4:0] rd;
        logic [31:0] data;
    } wb_t;
    typedef struct packed {
        logic sub;
        logic [31:0] a, b;
    } launch_t;

    localparam logic [4:0] BAD = 0, ADD = 1, SUB = 2, SLL = 3, SLT = 4,
        SLTU = 5, XOR_OP = 6, SRL = 7, SRA = 8, OR_OP = 9, AND_OP = 10,
        LUI = 11, AUIPC = 12, LW = 13, SW = 14, BEQ = 15, BNE = 16,
        BLT = 17, BGE = 18, BLTU = 19, BGEU = 20, JAL = 21, JALR = 22;

    // Match legal encodings directly. This also checks the shift-immediate
    // upper bits and rejects unsupported load/store widths and RV32M.
    function automatic [4:0] operation(input logic [31:0] w);
        casez ({w[31:25], w[14:12], w[6:0]})
            17'b0000000_000_0110011, 17'b???????_000_0010011: operation = ADD;
            17'b0100000_000_0110011: operation = SUB;
            17'b0000000_001_0?10011: operation = SLL;
            17'b0000000_010_0110011, 17'b???????_010_0010011: operation = SLT;
            17'b0000000_011_0110011, 17'b???????_011_0010011: operation = SLTU;
            17'b0000000_100_0110011, 17'b???????_100_0010011: operation = XOR_OP;
            17'b0000000_101_0?10011: operation = SRL;
            17'b0100000_101_0?10011: operation = SRA;
            17'b0000000_110_0110011, 17'b???????_110_0010011: operation = OR_OP;
            17'b0000000_111_0110011, 17'b???????_111_0010011: operation = AND_OP;
            17'b???????_???_0110111: operation = LUI;
            17'b???????_???_0010111: operation = AUIPC;
            17'b???????_010_0000011: operation = LW;
            17'b???????_010_0100011: operation = SW;
            17'b???????_000_1100011: operation = BEQ;
            17'b???????_001_1100011: operation = BNE;
            17'b???????_100_1100011: operation = BLT;
            17'b???????_101_1100011: operation = BGE;
            17'b???????_110_1100011: operation = BLTU;
            17'b???????_111_1100011: operation = BGEU;
            17'b???????_???_1101111: operation = JAL;
            17'b???????_000_1100111: operation = JALR;
            default: operation = BAD;
        endcase
    endfunction

    function automatic logic encoded(input execute_t d, input logic second_lane);
        logic [31:0] w, imm;
        logic [4:0] op, src_a, src_b, dest;
        logic branch, memory, arithmetic;
        w = d.instr.insn;
        op = operation(w);
        branch = op >= BEQ && op <= BGEU;
        memory = op == LW || op == SW;
        arithmetic = memory || op == AUIPC || op == ADD || op == SUB;
        src_a = op == BAD || op == AUIPC || op == LUI || op == JAL ? 0 : w[19:15];
        src_b = branch || (op != BAD && w[6:0] == 7'h33) ? w[24:20] : 0;
        dest = op == BAD || branch || op == SW ? 0 : w[11:7];
        case (w[6:0])
            7'h33: imm = 0;
            7'h17, 7'h37: imm = {w[31:12], 12'b0};
            7'h23: imm = {{21{w[31]}}, w[30:25], w[11:7]};
            7'h63: imm = {{20{w[31]}}, w[7], w[30:25], w[11:8], 1'b0};
            7'h6f: imm = {{12{w[31]}}, w[19:12], w[20], w[30:21], 1'b0};
            default: imm = {{21{w[31]}}, w[30:20]};
        endcase
        encoded = d.op == op && d.rs1 == src_a && d.rs2 == src_b && d.rd == dest &&
                  (op == BAD || d.imm == imm) && d.surf == arithmetic && d.memory == memory &&
                  d.pairable == (op != BAD && (op <= SW || (second_lane && branch)));
    endfunction

    function automatic logic transfer(input logic [4:0] op, input logic [31:0] a, b);
        case (op)
            BEQ: transfer = a == b;
            BNE: transfer = a != b;
            BLT: transfer = $signed(a) < $signed(b);
            BGE: transfer = $signed(a) >= $signed(b);
            BLTU: transfer = a < b;
            BGEU: transfer = a >= b;
            default: transfer = op == JAL || op == JALR;
        endcase
    endfunction

    function automatic [31:0] logic_result(input execute_t e, input logic [31:0] a, b);
        case (e.op)
            SLL: logic_result = a << b[4:0];
            SRL: logic_result = a >> b[4:0];
            SRA: logic_result = $signed(a) >>> b[4:0];
            SLT: logic_result = {31'b0, $signed(a) < $signed(b)};
            SLTU: logic_result = {31'b0, a < b};
            XOR_OP: logic_result = a ^ b;
            AND_OP: logic_result = a & b;
            OR_OP: logic_result = a | b;
            LUI: logic_result = e.imm;
            JAL, JALR: logic_result = e.instr.pc + 4;
            default: logic_result = 0;
        endcase
    endfunction

    function automatic [64:0] operands(input execute_t e, input logic [31:0] a, b);
        case (e.op)
            ADD, SUB: operands = {e.op == SUB, a, b};
            AUIPC: operands = {1'b0, e.instr.pc, e.imm};
            LW, SW: operands = {1'b0, a, e.imm};
            default: operands = 0;
        endcase
    endfunction
