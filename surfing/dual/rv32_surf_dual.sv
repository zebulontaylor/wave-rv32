`timescale 1ns/1ps

// Decode chooses the producer that will be newest at the next EX edge.
// Slot 0 is the younger member of the newest pair. A busy winner hides
// all older values, including a simultaneous register file write.
module rv32_dual_read (
    input  logic        clk,
    input  logic  [4:0] src, wb_rd, wb_rd2,
    input  logic [31:0] rf_data, wb_data, wb_data2,
    input  logic [29:0] destinations,
    input  logic  [5:0] pending,
    input  logic [191:0] values,
    output logic        blocked,
    output logic [31:0] value
);
    logic [5:0] hit, winner, select_q;
    logic [31:0] snapshot;

    for (genvar i = 0; i < 6; i++) begin : compare
        assign hit[i] = src != 0 && src == destinations[5*i +: 5];
        if (i == 0) assign winner[i] = hit[i];
        else assign winner[i] = hit[i] && !(|hit[i-1:0]);
    end
    assign blocked = |(winner & pending);

    always_ff @(posedge clk) begin
        select_q <= winner;
        snapshot <= (|hit) || src == 0 ? 0 : src == wb_rd2 ? wb_data2 :
                    src == wb_rd ? wb_data : rf_data;
    end

    always_comb begin
        value = snapshot;
        for (int i = 0; i < 6; i++)
            value = value | ({32{select_q[i]}} & values[32*i +: 32]);
    end
endmodule

module rv32_surf_dual #(
    parameter integer DUAL = 1
) (
    input  logic        clk, reset,

    output logic [31:0] imem_addr,
    input  logic [31:0] imem_rdata, imem_rdata2,
    output logic        dmem_read, dmem_write,
    output logic [31:0] dmem_addr, dmem_wdata,
    input  logic [31:0] dmem_rdata,

    output logic        commit_valid, commit_valid2,
    output logic [31:0] commit_pc, commit_pc2,
    output logic [31:0] commit_insn, commit_insn2,
    output logic        commit_fault, commit_fault2,
    output logic  [4:0] commit_rd, commit_rd2,
    output logic [31:0] commit_data, commit_data2,
    output logic        stall, redirect,
    output logic        issue, issue2, surf_launch, surf_launch2,
    output logic  [2:0] pair_reason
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
        logic [31:0] imm;
        logic surf, memory, pairable;
    } execute_t;

    typedef struct packed {
        instruction_t instr;
        logic surf, load, store, fault;
        logic [4:0] rd;
        logic [31:0] result;
    } tag_t;

    logic [31:0] regs [0:31];
    logic [31:0] pc, target, direct_target, branch_target2, link, base;
    instruction_t id, id2;
    execute_t decoded, decoded2, ex, ex2;
    tag_t issued, issued2, burst, burst2, mem, mem2;
    logic [29:0] destinations;
    logic [5:0] pending;
    logic [191:0] values;
    logic [1:0] blocked;
    logic take, take2, stalled, fault, fault2;
    logic [2:0] reason, reason_q;
    logic [31:0] first_a, first_b, second_a, second_b, first_q, second_q;
    logic first_sub, second_sub;

    assign imem_addr = pc;
    assign issue = !reset && ex.instr.valid;
    assign issue2 = DUAL != 0 && !reset && ex2.instr.valid;
    assign surf_launch = issue && ex.surf;
    assign surf_launch2 = issue2 && ex2.surf;
    assign pair_reason = issue ? reason_q : 0;
    assign stall = !reset && stalled;

    // On the next edge the current EX tags become burst tags, the
    // current burst reaches MEM and MEM advances to WB. A load still
    // in the burst conservatively blocks readers until alignment is known.
    assign destinations = {
        fault ? 5'd0 : mem.rd, fault2 ? 5'd0 : mem2.rd,
        burst.rd, burst2.rd, issued.rd, issued2.rd
    };
    assign pending = {2'b00, burst.load, burst2.load, ex.surf, ex2.surf};
    assign values = {commit_data, commit_data2, mem.result, mem2.result,
                     burst.result, burst2.result};

    // A single issue leaves the second word at the head of the queue.
    // Store data is read later, so only its base participates in RAW checks.
    always_comb begin
        reason = 0;
        if (DUAL == 0) reason = 1;
        else if (!decoded.pairable) reason = 2;
        else if (!decoded2.pairable || (decoded.memory && decoded2.memory)) reason = 3;
        else if (decoded.rd != 0 &&
                 (decoded.rd == decoded2.rs1 || decoded.rd == decoded2.rs2)) reason = 4;
        else if (blocked[1]) reason = 5;
    end
    assign take = id.valid && !blocked[0];
    assign take2 = take && reason == 0;

    // The longest direct offset (JAL) is signed and 21 bits wide.
    // Compute the carry while forming both high-word adjustments.
    wire [21:0] direct_lo = {1'b0, id.pc[20:0]} + {1'b0, decoded.imm[20:0]};
    wire [10:0] direct_hi = decoded.imm[20] == direct_lo[21] ? id.pc[31:21] :
                            decoded.imm[20] ? id.pc[31:21] - 11'd1 : id.pc[31:21] + 11'd1;

    // Only conditional branches can redirect from the second lane.
    wire [12:0] branch_offset = decoded2.imm[12:0];
    wire [13:0] branch_lo = {1'b0, id2.pc[12:0]} + {1'b0, branch_offset};
    wire [18:0] branch_hi = branch_offset[12] == branch_lo[13] ? id2.pc[31:13] :
                            branch_offset[12] ? id2.pc[31:13] - 19'd1 : id2.pc[31:13] + 19'd1;

    always_ff @(posedge clk) begin
        if (reset || redirect) begin
            pc <= reset ? 0 : target;
            id <= '0;
            id2 <= '0;
            stalled <= 0;
        end else begin
            stalled <= id.valid && !take;
            if (!id.valid || take) begin
                if (DUAL != 0 && id.valid && !take2) begin
                    pc <= pc + 4;
                    id <= id2;
                    id2 <= {1'b1, pc, imem_rdata};
                end else begin
                    pc <= DUAL != 0 ? pc + 8 : pc + 4;
                    id <= {1'b1, pc, imem_rdata};
                    id2 <= {DUAL != 0, pc + 32'd4, imem_rdata2};
                end
            end
        end
        reason_q <= reason;
        direct_target <= {direct_hi, direct_lo[20:0]};
        branch_target2 <= {branch_hi, branch_lo[12:0]};
        link <= id2.pc;
    end

    // JALR's signed twelve-bit offset changes the upper bits by at
    // most one. The direct branch and jump targets were formed in ID.
    wire [12:0] jump_lo = {1'b0, base[11:0]} + {1'b0, ex.imm[11:0]};
    wire [19:0] jump_hi = ex.imm[11] == jump_lo[12] ? base[31:12] :
                          ex.imm[11] ? base[31:12] - 20'd1 : base[31:12] + 20'd1;
    logic [1:0] transfer;
    assign redirect = |transfer;
    assign target = issue2 ? branch_target2 :
                    ex.op == JALR ? {jump_hi, jump_lo[11:1], 1'b0} : direct_target;

    for (genvar i = 0; i < 2; i++) begin : lane
        instruction_t word;
        execute_t decode, execute;
        tag_t send, in_flight, returned;
        logic [31:0] a, b, rs2_data, tx_a, tx_b;
        logic wait_a, wait_b, taken, tx_sub;
        wire [31:0] insn = word.insn;
        wire [31:0] imm_i = {{20{insn[31]}}, insn[31:20]};
        wire accept = i == 0 ? take : take2;
        wire launch = i == 0 ? surf_launch : surf_launch2;
        assign word = i == 0 ? id : DUAL != 0 ? id2 : '0;

        always_comb begin
            decode = '0;
            decode.instr = word;
            decode.op = BAD;
            decode.rd = insn[11:7];
            case (insn[6:0])
                7'b0110111, 7'b0010111: begin
                    if (insn[5]) decode.op = LUI;
                    else decode.op = AUIPC;
                    decode.imm = {insn[31:12], 12'b0};
                end
                7'b0110011, 7'b0010011: begin // OP, OP-IMM
                    decode.rs1 = insn[19:15];
                    if (insn[5]) decode.rs2 = insn[24:20];
                    else decode.imm = imm_i;
                    case (insn[14:12])
                        3'b000: if (insn[5] && insn[30]) decode.op = SUB;
                                else decode.op = ADD;
                        3'b001: decode.op = SLL;
                        3'b010: decode.op = SLT;
                        3'b011: decode.op = SLTU;
                        3'b100: decode.op = XOR_OP;
                        3'b101: if (insn[30]) decode.op = SRA;
                                else decode.op = SRL;
                        3'b110: decode.op = OR_OP;
                        3'b111: decode.op = AND_OP;
                    endcase
                    if (insn[5] || insn[14:12] == 3'b001 || insn[14:12] == 3'b101)
                        if (insn[31:25] != 0 &&
                            !(insn[31:25] == 7'b0100000 && (decode.op == SUB || decode.op == SRA)))
                            decode.op = BAD;
                end
                7'b0000011: begin
                    if (insn[14:12] == 3'b010) decode.op = LW;
                    decode.rs1 = insn[19:15];
                    decode.imm = imm_i;
                end
                7'b0100011: begin
                    if (insn[14:12] == 3'b010) decode.op = SW;
                    decode.rs1 = insn[19:15];
                    decode.rd = 0;
                    decode.imm = {{20{insn[31]}}, insn[31:25], insn[11:7]};
                end
                7'b1100011: begin
                    decode.rs1 = insn[19:15];
                    decode.rs2 = insn[24:20];
                    decode.rd = 0;
                    decode.imm = {{20{insn[31]}}, insn[7], insn[30:25], insn[11:8], 1'b0};
                    case (insn[14:12])
                        3'b000: decode.op = BEQ;
                        3'b001: decode.op = BNE;
                        3'b100: decode.op = BLT;
                        3'b101: decode.op = BGE;
                        3'b110: decode.op = BLTU;
                        3'b111: decode.op = BGEU;
                        default: decode.op = BAD;
                    endcase
                end
                7'b1101111: begin
                    decode.op = JAL;
                    decode.imm = {{12{insn[31]}}, insn[19:12], insn[20], insn[30:21], 1'b0};
                end
                7'b1100111: begin
                    if (insn[14:12] == 0) decode.op = JALR;
                    decode.rs1 = insn[19:15];
                    decode.imm = imm_i;
                end
                default: decode.op = BAD;
            endcase
            if (decode.op == BAD) begin
                decode.rs1 = 0;
                decode.rs2 = 0;
                decode.rd = 0;
            end
            decode.memory = decode.op == LW || decode.op == SW;
            decode.surf = decode.op == ADD || decode.op == SUB ||
                          decode.op == AUIPC || decode.memory;
            decode.pairable = decode.op != BAD && decode.op < (i == 0 ? BEQ : JAL);
        end

        rv32_dual_read src_a (
            .clk, .src(decode.rs1), .rf_data(regs[decode.rs1]),
            .wb_rd(commit_rd), .wb_rd2(commit_rd2),
            .wb_data(commit_data), .wb_data2(commit_data2),
            .destinations, .pending, .values, .blocked(wait_a), .value(a)
        );
        rv32_dual_read src_b (
            .clk, .src(decode.rs2), .rf_data(regs[decode.rs2]),
            .wb_rd(commit_rd), .wb_rd2(commit_rd2),
            .wb_data(commit_data), .wb_data2(commit_data2),
            .destinations, .pending, .values, .blocked(wait_b), .value(rs2_data)
        );
        assign blocked[i] = wait_a || wait_b;
        assign b = execute.instr.insn[6:0] == 7'b0010011 ? execute.imm : rs2_data;

        always_comb begin
            send = '0;
            send.instr = execute.instr;
            send.rd = execute.instr.valid ? execute.rd : 0;
            send.surf = launch;
            send.load = launch && execute.op == LW;
            send.store = launch && execute.op == SW;
            taken = 0;
            case (execute.op)
                LUI:    send.result = execute.imm;
                SLL:    send.result = a << b[4:0];
                SLT:    send.result = {31'b0, $signed(a) < $signed(b)};
                SLTU:   send.result = {31'b0, a < b};
                XOR_OP: send.result = a ^ b;
                SRL:    send.result = a >> b[4:0];
                SRA:    send.result = $signed(a) >>> b[4:0];
                OR_OP:  send.result = a | b;
                AND_OP: send.result = a & b;
                BEQ:  taken = a == b;
                BNE:  taken = a != b;
                BLT:  taken = $signed(a) < $signed(b);
                BGE:  taken = $signed(a) >= $signed(b);
                BLTU: taken = a < b;
                BGEU: taken = a >= b;
                JAL, JALR: begin
                    taken = 1;
                    send.result = link;
                end
                BAD: send.fault = 1;
                default: ;
            endcase
            if (taken && target[1:0] != 0) send.fault = 1;
            // Branches already suppress rd in decode. Only a jump
            // can cancel a link, independent of the branch comparator.
            if (i == 0 && (execute.op == JAL || execute.op == JALR) && target[1:0] != 0)
                send.rd = 0;
        end

        // Both input banks hold a known word throughout the five fast
        // pulses. Invalid and conventional slots inject zero operands.
        always_ff @(posedge clk) begin
            execute <= decode;
            execute.instr.valid <= !reset && !redirect && accept;
            tx_a <= !launch ? 0 : execute.op == AUIPC ? execute.instr.pc : a;
            tx_b <= !launch ? 0 : execute.op == ADD || execute.op == SUB ? b : execute.imm;
            tx_sub <= launch && execute.op == SUB;
            if (reset) begin
                in_flight <= '0;
                returned <= '0;
            end else begin
                in_flight <= send;
                returned <= in_flight;
                if (in_flight.surf) returned.result <= i == 0 ? first_q : second_q;
            end
        end

        if (i == 0) begin
            assign decoded = decode;
            assign ex = execute;
            assign issued = send;
            assign burst = in_flight;
            assign mem = returned;
            assign first_a = tx_a;
            assign first_b = tx_b;
            assign first_sub = tx_sub;
            assign base = a;
            assign transfer[0] = issue && taken && !send.fault;
        end else begin
            assign decoded2 = decode;
            assign ex2 = execute;
            assign issued2 = send;
            assign burst2 = in_flight;
            assign mem2 = returned;
            assign second_a = tx_a;
            assign second_b = tx_b;
            assign second_sub = tx_sub;
            assign transfer[1] = issue2 && taken && !send.fault;
        end
    end

    rv32_surf_pair arithmetic (
        .clk, .first_a, .first_b, .first_sub, .second_a, .second_b, .second_sub,
        .first_q, .second_q
    );

    assign fault = mem.fault || ((mem.load || mem.store) && mem.result[1:0] != 0);
    assign fault2 = mem2.fault || ((mem2.load || mem2.store) && mem2.result[1:0] != 0);
    assign dmem_addr = mem2.load || mem2.store ? mem2.result : mem.result;
    assign dmem_read = !reset && ((mem.load && !fault) || (mem2.load && !fault2));
    assign dmem_write = !reset && ((mem.store && !fault) || (mem2.store && !fault2));

    // A younger store can consume its partner's result here. An older
    // store must ignore its younger partner, even if it writes the same rd.
    wire [4:0] store_rs2 = burst2.store ? burst2.instr.insn[24:20] : burst.instr.insn[24:20];
    logic [31:0] store_word;
    logic partner, from_wb, from_wb2;
    always_ff @(posedge clk) begin
        partner <= burst2.store && store_rs2 != 0 && burst.rd == store_rs2;
        from_wb <= !fault && store_rs2 != 0 && mem.rd == store_rs2;
        from_wb2 <= !fault2 && store_rs2 != 0 && mem2.rd == store_rs2;
        store_word <= store_rs2 == 0 ? 0 :
                      commit_rd2 == store_rs2 ? commit_data2 :
                      commit_rd == store_rs2 ? commit_data : regs[store_rs2];
    end
    assign dmem_wdata = partner ? mem.result : from_wb2 ? commit_data2 :
                        from_wb ? commit_data : store_word;

    always_ff @(posedge clk) begin
        if (reset) begin
            commit_valid <= 0;
            commit_valid2 <= 0;
            commit_rd <= 0;
            commit_rd2 <= 0;
            commit_fault <= 0;
            commit_fault2 <= 0;
            for (int j = 0; j < 32; j++) regs[j] <= 0;
        end else begin
            commit_valid <= mem.instr.valid;
            commit_valid2 <= mem2.instr.valid;
            commit_pc <= mem.instr.pc;
            commit_pc2 <= DUAL != 0 ? mem2.instr.pc : 0;
            commit_insn <= mem.instr.insn;
            commit_insn2 <= DUAL != 0 ? mem2.instr.insn : 0;
            commit_fault <= mem.instr.valid && fault;
            commit_fault2 <= mem2.instr.valid && fault2;
            commit_rd <= fault ? 0 : mem.rd;
            commit_rd2 <= fault2 ? 0 : mem2.rd;
            commit_data <= mem.load ? dmem_rdata : mem.result;
            commit_data2 <= DUAL == 0 ? 0 : mem2.load ? dmem_rdata : mem2.result;
            if (commit_rd != 0) regs[commit_rd] <= commit_data;
            if (commit_rd2 != 0) regs[commit_rd2] <= commit_data2;
        end
    end
endmodule
