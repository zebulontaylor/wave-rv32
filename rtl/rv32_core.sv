`timescale 1ns/1ps

module rv32_core #(
    parameter bit PIPELINED_SLL = 0
) (
    input  logic        clk,
    input  logic        reset,

    output logic [31:0] imem_addr,
    input  logic [31:0] imem_rdata,
    output logic        dmem_read,
    output logic        dmem_write,
    output logic [31:0] dmem_addr,
    output logic [31:0] dmem_wdata,
    input  logic [31:0] dmem_rdata,

    output logic        commit_valid,
    output logic [31:0] commit_pc,
    output logic [31:0] commit_insn,
    output logic        commit_fault,
    output logic  [4:0] commit_rd,
    output logic [31:0] commit_data,
    output logic        stall,
    output logic        redirect
);
    typedef enum logic [4:0] {
        BAD, ADD, SUB, SLL, SLT, SLTU, XOR_OP, SRL, SRA, OR_OP, AND_OP,
        LW, SW, BEQ, BNE, BLT, BGE, BLTU, BGEU, JAL, JALR
    } op_t;

    typedef struct packed {
        logic valid;
        logic [31:0] pc, insn;
    } instruction_t;

    typedef struct packed {
        instruction_t instr;
        op_t op;
        logic [4:0] rs1, rs2, rd;
        logic [31:0] a, b, offset;
    } execute_t;

    typedef struct packed {
        instruction_t instr;
        logic load, store, fault, shift;
        logic [4:0] rd;
        logic [31:0] result, store_data;
    } memory_t;

    instruction_t id;
    execute_t decoded, ex;
    memory_t executed, mem;
    instruction_t shift_mid;
    logic [4:0] shift_mid_rd;
    logic shift_launch, shift_wb, reads_ex, reads_mem;
    logic [31:0] wb_data;
    logic [31:0] regs [0:31];
    logic [31:0] pc, insn, imm_i, imm_b, imm_j, imm_s;
    logic [31:0] a, b, shifted, target;
    logic taken, fault, writes_rd;

    assign imem_addr = pc;
    assign insn = id.insn;
    assign imm_i = {{20{insn[31]}}, insn[31:20]};
    assign imm_s = {{20{insn[31]}}, insn[31:25], insn[11:7]};
    assign imm_b = {{19{insn[31]}}, insn[31], insn[7], insn[30:25], insn[11:8], 1'b0};
    assign imm_j = {{11{insn[31]}}, insn[31], insn[19:12], insn[20], insn[30:21], 1'b0};

    // Unused source tags stay zero so immediate fields cannot cause stalls.
    always_comb begin
        decoded = '0;
        decoded.instr = id;
        decoded.op = BAD;
        decoded.rd = insn[11:7];
        case (insn[6:0])
            7'b0110111, 7'b0010111: begin // LUI, AUIPC
                decoded.op = ADD;
                decoded.a = insn[5] ? 0 : id.pc;
                decoded.b = {insn[31:12], 12'b0};
            end
            7'b0110011, 7'b0010011: begin // OP, OP-IMM
                decoded.rs1 = insn[19:15];
                if (insn[5]) decoded.rs2 = insn[24:20];
                else decoded.b = imm_i;
                case (insn[14:12])
                    3'b000: decoded.op = insn[5] && insn[30] ? SUB : ADD;
                    3'b001: decoded.op = SLL;
                    3'b010: decoded.op = SLT;
                    3'b011: decoded.op = SLTU;
                    3'b100: decoded.op = XOR_OP;
                    3'b101: decoded.op = insn[30] ? SRA : SRL;
                    3'b110: decoded.op = OR_OP;
                    3'b111: decoded.op = AND_OP;
                endcase
                // Only SUB and arithmetic right shift may set funct7[5].
                if (insn[5] || insn[14:12] == 3'b001 || insn[14:12] == 3'b101)
                    if (insn[31:25] != 0 &&
                        !(insn[31:25] == 7'b0100000 && (decoded.op == SUB || decoded.op == SRA)))
                        decoded.op = BAD;
            end
            7'b0000011: begin
                if (insn[14:12] == 3'b010) decoded.op = LW;
                decoded.rs1 = insn[19:15];
                decoded.offset = imm_i;
            end
            7'b0100011: begin
                if (insn[14:12] == 3'b010) decoded.op = SW;
                decoded.rs1 = insn[19:15];
                decoded.rs2 = insn[24:20];
                decoded.rd = 0;
                decoded.offset = imm_s;
            end
            7'b1100011: begin
                decoded.rs1 = insn[19:15];
                decoded.rs2 = insn[24:20];
                decoded.rd = 0;
                decoded.offset = imm_b;
                case (insn[14:12])
                    3'b000: decoded.op = BEQ;
                    3'b001: decoded.op = BNE;
                    3'b100: decoded.op = BLT;
                    3'b101: decoded.op = BGE;
                    3'b110: decoded.op = BLTU;
                    3'b111: decoded.op = BGEU;
                    default: decoded.op = BAD;
                endcase
            end
            7'b1101111: begin
                decoded.op = JAL;
                decoded.offset = imm_j;
            end
            7'b1100111: begin
                if (insn[14:12] == 0) decoded.op = JALR;
                decoded.rs1 = insn[19:15];
                decoded.offset = imm_i;
            end
            default: decoded.op = BAD;
        endcase
        // Decode sees the write occurring at its sampling edge.
        if (decoded.rs1 != 0)
            decoded.a = writes_rd && commit_rd == decoded.rs1 ? commit_data : regs[decoded.rs1];
        if (decoded.rs2 != 0)
            decoded.b = writes_rd && commit_rd == decoded.rs2 ? commit_data : regs[decoded.rs2];
    end

    assign reads_ex = ex.rd != 0 && (ex.rd == decoded.rs1 || ex.rd == decoded.rs2);
    assign reads_mem = mem.rd != 0 && (mem.rd == decoded.rs1 || mem.rd == decoded.rs2);

    // A shift launched at n owns WB at n+3. A normal EX at n+1 would
    // collide with it. Another shift can use the following slot instead.
    assign shift_launch = PIPELINED_SLL && !reset && ex.instr.valid && ex.op == SLL;
    assign stall = id.valid && (
        (ex.instr.valid && ex.op == LW && reads_ex) ||
        (shift_launch && (decoded.op != SLL || reads_ex)) ||
        (mem.shift && reads_mem)
    );

    // MEM wins when two older instructions write the same register.
    always_comb begin
        a = ex.a;
        b = ex.b;
        if (writes_rd && commit_rd == ex.rs1) a = commit_data;
        if (writes_rd && commit_rd == ex.rs2) b = commit_data;
        if (mem.instr.valid && !mem.load && !mem.shift && mem.rd != 0) begin
            if (mem.rd == ex.rs1) a = mem.result;
            if (mem.rd == ex.rs2) b = mem.result;
        end
    end

    if (PIPELINED_SLL) begin : gen_pipe
        sll_pipe shifter (.clk, .data(a), .shamt(b[4:0]), .result(shifted));
    end else begin : gen_comb
        sll_comb shifter (.data(a), .shamt(b[4:0]), .result(shifted));
    end

    always_comb begin
        executed = '0;
        executed.instr = ex.instr;
        executed.rd = ex.rd;
        executed.store_data = b;
        target = ex.instr.pc + ex.offset;
        taken = 0;
        fault = 0;
        case (ex.op)
            ADD:    executed.result = a + b;
            SUB:    executed.result = a - b;
            SLL: begin
                executed.shift = shift_launch;
                if (!PIPELINED_SLL) executed.result = shifted;
            end
            SLT:    executed.result = {31'b0, $signed(a) < $signed(b)};
            SLTU:   executed.result = {31'b0, a < b};
            XOR_OP: executed.result = a ^ b;
            SRL:    executed.result = a >> b[4:0];
            SRA:    executed.result = $signed(a) >>> b[4:0];
            OR_OP:  executed.result = a | b;
            AND_OP: executed.result = a & b;
            LW, SW: begin
                executed.result = a + ex.offset;
                executed.store = ex.op == SW;
                executed.load = ex.op == LW;
                fault = executed.result[1:0] != 0;
            end
            BEQ:  taken = a == b;
            BNE:  taken = a != b;
            BLT:  taken = $signed(a) < $signed(b);
            BGE:  taken = $signed(a) >= $signed(b);
            BLTU: taken = a < b;
            BGEU: taken = a >= b;
            JAL, JALR: begin
                taken = 1;
                executed.result = ex.instr.pc + 4;
                if (ex.op == JALR) target = (a + ex.offset) & 32'hffff_fffe;
            end
            default: fault = 1;
        endcase
        executed.fault = fault || (taken && target[1:0] != 0);
        if (executed.fault) executed.rd = 0;
        redirect = ex.instr.valid && taken && !executed.fault;
    end

    assign dmem_addr = mem.result;
    assign dmem_wdata = mem.store_data;
    assign dmem_read = !reset && mem.instr.valid && !mem.fault && mem.load;
    assign dmem_write = !reset && mem.instr.valid && !mem.fault && mem.store;
    assign writes_rd = commit_valid && commit_rd != 0;
    assign commit_data = PIPELINED_SLL && shift_wb ? shifted : wb_data;

    always_ff @(posedge clk) begin
        if (reset) begin
            pc <= 0;
            id <= '0;
            ex <= '0;
            mem <= '0;
            commit_valid <= 0;
            commit_pc <= 0;
            commit_insn <= 0;
            commit_fault <= 0;
            commit_rd <= 0;
            wb_data <= 0;
            shift_mid <= '0;
            shift_mid_rd <= 0;
            shift_wb <= 0;
            for (int i = 0; i < 32; i++) regs[i] <= 0;
        end else begin
            if (redirect) begin
                pc <= target;
                id <= '0;
                ex <= '0;
            end else if (stall) begin
                ex <= '0;
            end else begin
                pc <= pc + 4;
                id.valid <= 1;
                id.pc <= pc;
                id.insn <= imem_rdata;
                ex <= decoded;
            end
            mem <= executed;

            // Only reset can kill a launched shift. EX redirects discard
            // younger fetch/decode work and leave older tags in flight.
            shift_mid <= mem.instr;
            shift_mid.valid <= mem.shift;
            shift_mid_rd <= mem.rd;
            shift_wb <= shift_mid.valid;
            commit_valid <= shift_mid.valid || (mem.instr.valid && !mem.shift);
            commit_pc <= shift_mid.valid ? shift_mid.pc : mem.instr.pc;
            commit_insn <= shift_mid.valid ? shift_mid.insn : mem.instr.insn;
            commit_fault <= !shift_mid.valid && mem.fault;
            commit_rd <= shift_mid.valid ? shift_mid_rd : mem.rd;
            wb_data <= mem.load ? dmem_rdata : mem.result;
            if (writes_rd) regs[commit_rd] <= commit_data;
        end
    end
endmodule
