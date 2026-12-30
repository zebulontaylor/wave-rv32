module monitor (
    input wire clk, reset, rx_valid,
    input wire [31:0] imem_rdata, dmem_rdata, rx_result,
    output wire invariant, encoding, tracks, pending, reads,
    output wire dispatch, resolve, request, advance, quiet
);
    typedef struct packed {
        logic valid;
        logic [31:0] pc, insn;
    } instr_t;
    typedef struct packed {
        instr_t instr;
        logic [4:0] op, rs1, rs2, rd;
        logic [31:0] imm, link;
    } execute_t;
    typedef struct packed {
        instr_t instr;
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
    instr_t id;
    execute_t ex;
    tag_t issued, young, mem;
    wb_t wb;
    wire [31:0] pc, a, rs2_data, ctrl_saved, base, offset, dmem_addr, dmem_wdata;
    wire [31:0] snapshot_a, snapshot_b;
    wire [2:0] match_a, match_b;
    wire [1023:0] regs;
    wire [1:0] ctrl_tags;
    wire wait_a, wait_b, stall, issue, kill, redirect_pending, wait_jalr, ctrl_held;
    wire tx_clk, tx_reset, launch, scalar_launch, redirect, dmem_read, dmem_write;
    logic first, returned;
    logic [31:0] sum, result;

    rv32_surf_control dut (
        .clk, .reset, .imem_addr(pc), .imem_rdata, .dmem_rdata, .dmem_read, .dmem_write,
        .dmem_addr, .dmem_wdata, .id, .ex, .issued, .\tags[0] (young), .\tags[1] (mem),
        .a, .rs2_data, .wait_a, .wait_b, .stall, .issue, .kill, .redirect,
        .ctrl_tags, .ctrl_held, .ctrl_saved, .redirect_pending, .wait_jalr,
        .commit_valid(wb.valid), .commit_pc(wb.pc), .commit_insn(wb.insn),
        .commit_fault(wb.fault), .commit_rd(wb.rd), .commit_data(wb.data),
        .\src_a.match_q (match_a), .\src_b.match_q (match_b),
        .\src_a.snapshot (snapshot_a), .\src_b.snapshot (snapshot_b),
        .\arithmetic.valid (rx_valid), .\arithmetic.result (rx_result),
        .\arithmetic.launch (scalar_launch),
        .\control.clk (tx_clk), .\control.reset (tx_reset),
        .\control.launch (launch), .\control.base (base), .\control.offset (offset),
        .\control.valid (returned), .\control.result (result),
        `include "regfile.svh"
    );

    // Contract of the separately checked one-cycle target graph.
    always_ff @(posedge clk) begin
        first <= !tx_reset && launch;
        sum <= base + offset;
        returned <= !tx_reset && first;
        result <= !tx_reset && first ? sum : 0;
    end

    localparam logic [4:0] BEQ = 15, BNE = 16, BLT = 17, BGE = 18,
                           BLTU = 19, BGEU = 20, JAL = 21, JALR = 22;
    function automatic [4:0] branch_op(input logic [31:0] w);
        branch_op = 0;
        if (w[6:0] == 7'h6f)
            branch_op = JAL;
        if (w[6:0] == 7'h67 && w[14:12] == 0)
            branch_op = JALR;
        if (w[6:0] == 7'h63)
            case (w[14:12])
                0: branch_op = BEQ;
                1: branch_op = BNE;
                4: branch_op = BLT;
                5: branch_op = BGE;
                6: branch_op = BLTU;
                7: branch_op = BGEU;
                default: branch_op = 0;
            endcase
    endfunction
    function automatic [31:0] displacement(input logic [31:0] w);
        case (w[6:0])
            7'h6f: displacement = {{12{w[31]}}, w[19:12], w[20], w[30:21], 1'b0};
            7'h67: displacement = {{20{w[31]}}, w[31:20]};
            default: displacement = {{20{w[31]}}, w[7], w[30:25], w[11:8], 1'b0};
        endcase
    endfunction

    wire [4:0] id_op = branch_op(id.insn);
    wire [31:0] word = ex.instr.insn;
    wire [4:0] op = branch_op(word);
    wire valid = ex.instr.valid;
    wire jump = op == JAL || op == JALR;
    wire transfer = op != 0;
    assign encoding = pc[1:0] == 0 && (!id.valid || id.pc[1:0] == 0) &&
        (!valid || (ex.instr.pc[1:0] == 0 &&
        (transfer ? ex.op == op && ex.imm == displacement(word) &&
            ex.rs1 == (op == JAL ? 0 : word[19:15]) && ex.rs2 == (jump ? 0 : word[24:20]) &&
            ex.rd == (jump ? word[11:7] : 0) && ex.link == ex.instr.pc + 4 : ex.op < BEQ)));

    wire wb_write = wb.valid && wb.rd != 0;
    wire mem_fault = mem.fault || (mem.surf && !rx_valid) ||
                     ((mem.load || mem.store) && |rx_result[1:0]);
    function automatic logic read_ok(input logic [4:0] src, input logic [2:0] match,
                                     input logic [31:0] snapshot);
        read_ok = snapshot == regs[32*src +: 32] &&
            (!young.instr.valid || young.rd == 0 || match[0] == (src == young.rd)) &&
            (!mem.instr.valid || mem.rd == 0 || match[1] == (src == mem.rd)) &&
            (!wb_write || match[2] == (src == wb.rd));
    endfunction
    assign reads = regs[31:0] == 0 &&
        (!young.instr.valid || !young.load || young.surf) &&
        (!mem.instr.valid || !mem.load || mem.surf) &&
        (!valid || (read_ok(ex.rs1, match_a, snapshot_a) && read_ok(ex.rs2, match_b, snapshot_b)));

    // An unavailable younger value must block a branch or JALR even
    // when an older value of the same register is already readable.
    function automatic [32:0] newest(input logic [4:0] src);
        newest = {1'b0, regs[32*src +: 32]};
        if (wb_write && wb.rd == src) newest = {1'b0, wb.data};
        if (mem.instr.valid && mem.rd == src && !mem_fault)
            newest = {mem.load, mem.surf ? rx_result : mem.result};
        if (young.instr.valid && young.rd == src)
            newest = {young.surf, young.result};
        if (src == 0) newest = 0;
    endfunction
    wire [32:0] va = newest(ex.rs1);
    wire [32:0] vb = newest(ex.rs2);
    wire blocked = va[32] || vb[32];
    assign dispatch = issue == (!reset && valid && !blocked) &&
        stall == (!reset && valid && blocked) &&
        (!valid || (wait_a == va[32] && wait_b == vb[32] &&
         (wait_a || a == va[31:0]) && (wait_b || rs2_data == vb[31:0])));

    logic taken;
    always_comb begin
        case (op)
            BEQ: taken = a == rs2_data;
            BNE: taken = a != rs2_data;
            BLT: taken = $signed(a) < $signed(rs2_data);
            BGE: taken = $signed(a) >= $signed(rs2_data);
            BLTU: taken = a < rs2_data;
            BGEU: taken = a >= rs2_data;
            default: taken = jump;
        endcase
    end
    wire [31:0] destination = ((op == JALR ? a : ex.instr.pc) + ex.imm) &
                              (op == JALR ? 32'hffff_fffe : 32'hffff_ffff);
    wire misaligned = taken && |destination[1:0];
    wire squash = issue && taken && !misaligned;

    // Track when a redirect is due and where it must go independently
    // of the controller's saved candidate, tag bits and wait flag.
    logic [1:0] delay_left;
    logic [31:0] wanted;
    wire due = delay_left == 1;
    wire waiting = delay_left != 0;
    always_ff @(posedge clk) begin
        if (reset) delay_left <= 0;
        else if (squash) begin
            delay_left <= op == JALR ? 2 : 1;
            wanted <= destination;
        end else if (waiting) delay_left <= delay_left - 1;
    end

    wire [31:0] candidate = first ? sum : returned ? result : ctrl_saved;
    assign tracks = ctrl_tags == {returned, first} &&
        (!(valid && transfer && op != JALR) ||
            ((first || returned || ctrl_held) && candidate == ex.instr.pc + ex.imm));
    assign pending = delay_left != 3 && redirect_pending == waiting && wait_jalr == (delay_left == 2) &&
        (!waiting || (!id.valid && !valid && wanted[1:0] == 0 &&
         (candidate & 32'hffff_fffe) == wanted &&
         (due ? !first && (returned || ctrl_held) : first)));
    assign invariant = encoding && tracks && pending && reads;
    assign resolve = kill == squash && redirect == (!reset && due) &&
        issued.instr.valid == issue &&
        (!issue || (issued.instr == ex.instr && (!transfer ||
            (!issued.surf && !issued.load && !issued.store && issued.fault == misaligned &&
             issued.rd == (jump && !misaligned ? ex.rd : 0) && (!jump || issued.result == ex.link))))) &&
        scalar_launch == issued.surf && (!scalar_launch || issue);

    wire indirect = squash && op == JALR;
    wire relative = !reset && !stall && !squash && !waiting && id.valid && id_op != 0 && id_op != JALR;
    assign request = tx_clk == clk && tx_reset == reset && launch == (indirect || relative) &&
        (!indirect || (base == a && offset == ex.imm)) &&
        (!relative || (base == id.pc && offset == displacement(id.insn)));
    assign quiet = !(issue || kill || stall || launch || scalar_launch || redirect || dmem_read || dmem_write);

    // A taken transfer discards both younger instructions on the issue
    // edge. While waiting for its target the older tags still advance.
    instr_t next_id, next_ex;
    logic [31:0] next_pc;
    tag_t next_young, next_mem;
    wb_t next_wb;
    always_ff @(posedge clk) begin
        next_pc <= reset ? 0 : due ? wanted : squash || waiting || stall ? pc : pc + 4;
        next_id <= reset || squash || waiting ? '0 : stall ? id : {1'b1, pc, imem_rdata};
        next_ex <= reset || squash || waiting ? '0 : stall ? ex.instr : id;
        next_young <= reset ? '0 : issued;
        next_mem <= reset ? '0 : young;
        next_wb.valid <= !reset && mem.instr.valid;
        next_wb.pc <= mem.instr.pc;
        next_wb.insn <= mem.instr.insn;
        next_wb.fault <= !reset && mem.instr.valid && mem_fault;
        next_wb.rd <= !reset && mem.instr.valid && !mem_fault ? mem.rd : 0;
        next_wb.data <= mem.load ? dmem_rdata : mem.surf ? rx_result : mem.result;
    end
    function automatic logic same_instr(input instr_t u, input instr_t v);
        same_instr = u.valid == v.valid && (!u.valid || u == v);
    endfunction
    wire [31:0] rf_ok;
    for (genvar i = 0; i < 32; i++) begin : check_regs
        logic [31:0] expected;
        always_ff @(posedge clk)
            expected <= reset ? 0 : wb_write && wb.rd == i ? wb.data : regs[32*i +: 32];
        assign rf_ok[i] = expected == regs[32*i +: 32];
    end
    wire [4:0] store_rs2 = mem.instr.insn[24:20];
    wire [31:0] store_data = wb_write && wb.rd == store_rs2 ? wb.data : regs[32*store_rs2 +: 32];
    wire memory_ok = dmem_read == (!reset && mem.instr.valid && mem.load && !mem_fault) &&
                     dmem_write == (!reset && mem.instr.valid && mem.store && !mem_fault) &&
                     (!(dmem_read || dmem_write) || dmem_addr == rx_result) &&
                     (!dmem_write || dmem_wdata == store_data);
    assign advance = next_pc == pc && same_instr(id, next_id) && same_instr(ex.instr, next_ex) &&
                     young == next_young && mem == next_mem && wb.valid == next_wb.valid &&
                     (!wb.valid || wb == next_wb) && memory_ok && &rf_ok;
endmodule
