`timescale 1ns/1ps

// Compare the next source against advancing producers in ID. Zeroed
// destinations in EX remove killed and faulting writes from the matches.
// Refresh the fallback word at every matching write, even while stalled.
module rv32_surf_read #(
    parameter integer SLOTS = 5
) (
    input  logic                clk, reset, stall,
    input  logic [4:0]          ex_rd, src,
    input  logic [31:0]         rf_data,
    input  logic [5*SLOTS-1:0]  rd,
    input  logic [SLOTS-1:0]    ready,
    input  logic [32*SLOTS-1:0] values,
    output logic                blocked,
    output logic [31:0]         value
);
    localparam integer WB = SLOTS - 1;
    logic [SLOTS-1:0] hit, select_slot, match_q, match_d;
    logic [31:0] snapshot;
    wire [5*SLOTS-1:0] next_rd = {rd[5*WB-1:0], ex_rd};
    wire [4:0] wb_rd = rd[5*WB +: 5];
    wire [31:0] wb_data = values[32*WB +: 32];

    always_ff @(posedge clk) begin
        if (reset) begin
            match_q <= 0;
            snapshot <= 0;
        end else if (stall) begin
            match_q <= {match_q[WB-1:0], 1'b0};
            if (hit[WB]) snapshot <= wb_data;
        end else begin
            match_q <= match_d;
            snapshot <= src == 0 ? 0 : src == wb_rd ? wb_data : rf_data;
        end
    end

    for (genvar i = 0; i < SLOTS; i++) begin : compare
        assign match_d[i] = src != 0 && src == next_rd[5*i +: 5];
        assign hit[i] = match_q[i] && rd[5*i +: 5] != 0;
        if (i == 0)
            assign select_slot[i] = hit[i];
        else
            assign select_slot[i] = hit[i] && !(|hit[i-1:0]);
    end

    assign blocked = |(select_slot & ~ready);
    always_comb begin
        value = !(|hit) ? snapshot : 0;
        for (int i = 0; i < SLOTS; i++)
            value = value | ({32{select_slot[i]}} & values[32*i +: 32]);
    end
endmodule

module rv32_surf_retimed #(
    parameter integer LATENCY = 3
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
        LUI, AUIPC, LW, SW, BEQ, BNE, BLT, BGE, BLTU, BGEU, JAL, JALR
    } op_t;

    typedef struct packed {
        logic valid;
        logic [31:0] pc, insn;
    } instruction_t;

    typedef struct packed {
        instruction_t instr;
        op_t op;
        logic [4:0] rs1, rs2, rd;
        logic [31:0] imm, target, link;
    } execute_t;

    typedef struct packed {
        instruction_t instr;
        logic surf, load, store, fault;
        logic [4:0] rd;
        logic [31:0] result;
    } tag_t;

    instruction_t id;
    execute_t decoded, ex;
    tag_t issued, mem;
    // Use packed words so native Yosys preserves the full tag at each index.
    logic [$bits(issued)-1:0] tags [0:LATENCY];
    logic [31:0] regs [0:31];
    logic [31:0] pc, insn, imm_i;
    logic [31:0] a, rs2_data, b, target;
    logic wait_a, wait_b, issue, taken;
    logic surf_launch, surf_sub, surf_valid;
    logic [31:0] surf_a, surf_b, surf_result;
    logic mem_fault, writes_rd;
    logic [4:0] store_rs2;

    assign imem_addr = pc;
    assign insn = id.insn;
    assign imm_i = {{20{insn[31]}}, insn[31:20]};

    // Only sources needed at launch participate in the interlock. Stores
    // read their data in MEM, after all older writes have reached WB.
    always_comb begin
        decoded = '0;
        decoded.instr = id;
        decoded.op = BAD;
        decoded.rd = insn[11:7];
        case (insn[6:0])
            7'b0110111, 7'b0010111: begin
                if (insn[5]) decoded.op = LUI;
                else decoded.op = AUIPC;
                decoded.imm = {insn[31:12], 12'b0};
            end
            7'b0110011, 7'b0010011: begin // OP, OP-IMM
                decoded.rs1 = insn[19:15];
                if (insn[5]) decoded.rs2 = insn[24:20];
                else decoded.imm = imm_i;
                case (insn[14:12])
                    3'b000: if (insn[5] && insn[30]) decoded.op = SUB;
                            else decoded.op = ADD;
                    3'b001: decoded.op = SLL;
                    3'b010: decoded.op = SLT;
                    3'b011: decoded.op = SLTU;
                    3'b100: decoded.op = XOR_OP;
                    3'b101: if (insn[30]) decoded.op = SRA;
                            else decoded.op = SRL;
                    3'b110: decoded.op = OR_OP;
                    3'b111: decoded.op = AND_OP;
                endcase
                if (insn[5] || insn[14:12] == 3'b001 || insn[14:12] == 3'b101)
                    if (insn[31:25] != 0 &&
                        !(insn[31:25] == 7'b0100000 && (decoded.op == SUB || decoded.op == SRA)))
                        decoded.op = BAD;
            end
            7'b0000011: begin
                if (insn[14:12] == 3'b010) decoded.op = LW;
                decoded.rs1 = insn[19:15];
                decoded.imm = imm_i;
            end
            7'b0100011: begin
                if (insn[14:12] == 3'b010) decoded.op = SW;
                decoded.rs1 = insn[19:15];
                decoded.rd = 0;
                decoded.imm = {{20{insn[31]}}, insn[31:25], insn[11:7]};
            end
            7'b1100011: begin
                decoded.rs1 = insn[19:15];
                decoded.rs2 = insn[24:20];
                decoded.rd = 0;
                decoded.imm = {{20{insn[31]}}, insn[7], insn[30:25], insn[11:8], 1'b0};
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
                decoded.imm = {{12{insn[31]}}, insn[19:12], insn[20], insn[30:21], 1'b0};
            end
            7'b1100111: begin
                if (insn[14:12] == 0) decoded.op = JALR;
                decoded.rs1 = insn[19:15];
                decoded.imm = imm_i;
            end
            default: decoded.op = BAD;
        endcase
        decoded.target = id.pc + decoded.imm;
        decoded.link = id.pc + 4;
        if (decoded.op == BAD) begin
            decoded.rs1 = 0;
            decoded.rs2 = 0;
        end
    end

    // All instructions reserve the same path to WB. Logic results are
    // available from slot 0. A pulse result needs the last slot. A load
    // first has its word in WB, one cycle after its address arrives.
    localparam integer WB = LATENCY + 1;
    localparam integer SLOTS = WB + 1;
    logic [SLOTS*5-1:0] rd;
    logic [SLOTS-1:0] ready;
    logic [SLOTS*32-1:0] values;

    for (genvar i = 0; i <= LATENCY; i++) begin : bypass
        tag_t slot;
        assign slot = tags[i];
        assign rd[5*i +: 5] = slot.instr.valid && !(i == LATENCY && mem_fault) ? slot.rd : 0;
        assign ready[i] = !slot.surf || (i == LATENCY && surf_valid && !slot.load);
        assign values[32*i +: 32] = i == LATENCY && slot.surf ? surf_result : slot.result;
    end
    assign rd[5*WB +: 5] = commit_valid ? commit_rd : 0;
    assign ready[WB] = 1;
    assign values[32*WB +: 32] = commit_data;

    rv32_surf_read #(.SLOTS(SLOTS)) src_a (
        .clk, .reset, .stall, .ex_rd(ex.rd), .src(decoded.rs1),
        .rf_data(regs[decoded.rs1]), .rd, .ready, .values,
        .blocked(wait_a), .value(a)
    );
    rv32_surf_read #(.SLOTS(SLOTS)) src_b (
        .clk, .reset, .stall, .ex_rd(ex.rd), .src(decoded.rs2),
        .rf_data(regs[decoded.rs2]), .rd, .ready, .values,
        .blocked(wait_b), .value(rs2_data)
    );

    assign b = ex.instr.insn[6:0] == 7'b0010011 ? ex.imm : rs2_data;
    assign stall = !reset && ex.instr.valid && (wait_a || wait_b);
    assign issue = !reset && ex.instr.valid && !stall;

    // The signed 12-bit JALR offset changes the high part by at most one.
    // Compute both possible carries while the low twelve bits settle.
    wire [12:0] jump_lo = {1'b0, a[11:0]} + {1'b0, ex.imm[11:0]};
    wire [19:0] jump_hi = ex.imm[11] == jump_lo[12] ? a[31:12] :
                          ex.imm[11] ? a[31:12] - 20'd1 : a[31:12] + 20'd1;

    // Redirects resolve before either younger instruction can launch.
    // The regular PC and link incrementers do not produce ALU results.
    always_comb begin
        issued = '0;
        issued.instr = ex.instr;
        issued.instr.valid = issue;
        issued.rd = ex.rd;
        taken = 0;
        target = ex.op == JALR ? {jump_hi, jump_lo[11:1], 1'b0} : ex.target;
        case (ex.op)
            ADD, SUB, AUIPC, LW, SW: begin
                issued.surf = issue;
                issued.load = ex.op == LW;
                issued.store = ex.op == SW;
            end
            LUI:    issued.result = ex.imm;
            SLL:    issued.result = a << b[4:0];
            SLT:    issued.result = {31'b0, $signed(a) < $signed(b)};
            SLTU:   issued.result = {31'b0, a < b};
            XOR_OP: issued.result = a ^ b;
            SRL:    issued.result = a >> b[4:0];
            SRA:    issued.result = $signed(a) >>> b[4:0];
            OR_OP:  issued.result = a | b;
            AND_OP: issued.result = a & b;
            BEQ:  taken = a == b;
            BNE:  taken = a != b;
            BLT:  taken = $signed(a) < $signed(b);
            BGE:  taken = $signed(a) >= $signed(b);
            BLTU: taken = a < b;
            BGEU: taken = a >= b;
            JAL, JALR: begin
                taken = 1;
                issued.result = ex.link;
            end
            default: issued.fault = 1;
        endcase
        if (taken && target[1:0] != 0) issued.fault = 1;
        if (issued.fault) issued.rd = 0;
        redirect = issue && taken && !issued.fault;
    end

    assign surf_launch = issued.surf;
    assign surf_sub = ex.op == SUB;
    assign surf_a = ex.op == AUIPC ? ex.instr.pc : a;
    assign surf_b = ex.op == ADD || ex.op == SUB ? b : ex.imm;
    rv32_surf_exec #(.LATENCY(LATENCY)) arithmetic (
        .clk, .reset, .launch(surf_launch), .sub(surf_sub),
        .a(surf_a), .b(surf_b), .valid(surf_valid), .result(surf_result)
    );

    // A misaligned load ceases to shadow the previous writer as soon as
    // the address is known. No memory operation can escape on a reset.
    assign mem = tags[LATENCY];
    assign mem_fault = mem.fault || (mem.surf && !surf_valid)
                       || ((mem.load || mem.store) && surf_result[1:0] != 0);
    assign dmem_addr = surf_result;
    assign dmem_read = !reset && mem.instr.valid && mem.load && !mem_fault;
    assign dmem_write = !reset && mem.instr.valid && mem.store && !mem_fault;
    assign store_rs2 = mem.instr.insn[24:20];
    assign writes_rd = commit_valid && commit_rd != 0;
    assign dmem_wdata = writes_rd && commit_rd == store_rs2 ? commit_data : regs[store_rs2];

    always_ff @(posedge clk) begin
        if (reset) begin
            pc <= 0;
            id <= '0;
            ex <= '0;
            for (int i = 0; i <= LATENCY; i++) tags[i] <= '0;
            commit_valid <= 0;
            commit_pc <= 0;
            commit_insn <= 0;
            commit_fault <= 0;
            commit_rd <= 0;
            commit_data <= 0;
            for (int i = 0; i < 32; i++) regs[i] <= 0;
        end else begin
            if (!stall) begin
                pc <= redirect ? target : pc + 4;
                id.valid <= !redirect;
                id.pc <= pc;
                id.insn <= imem_rdata;
                ex <= decoded;
                ex.instr.valid <= id.valid && !redirect;
            end

            // The receiver always advances. A blocked EX holds the front
            // end and sends an invalid tag while older results drain.
            tags[0] <= issued;
            for (int i = 1; i <= LATENCY; i++) tags[i] <= tags[i-1];

            commit_valid <= mem.instr.valid;
            commit_pc <= mem.instr.pc;
            commit_insn <= mem.instr.insn;
            commit_fault <= mem.instr.valid && mem_fault;
            commit_rd <= mem.instr.valid && !mem_fault ? mem.rd : 0;
            commit_data <= mem.load ? dmem_rdata : mem.surf ? surf_result : mem.result;
            if (writes_rd) regs[commit_rd] <= commit_data;
        end
    end
endmodule
