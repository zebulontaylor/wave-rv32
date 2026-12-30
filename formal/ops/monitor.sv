module monitor (
    input wire clk, reset,
    input wire [31:0] imem_rdata, dmem_rdata,
    output wire invariant, encoding, tracks, pending, reads, branches, lane_tags,
    output wire dispatch, resolve, request, advance, quiet
);
    typedef struct packed {
        logic valid;
        logic [31:0] pc, insn;
    } instr_t;
    typedef struct packed {
        instr_t instr;
        logic [4:0] op, rs1, rs2, rd;
        logic [31:0] imm;
    } execute_t;
    typedef struct packed {
        instr_t instr;
        logic use_logic, branch, load, store, fault;
        logic [4:0] rd;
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
    wire logic_clk, logic_reset, logic_launch, add_clk, add_reset, sub;
    wire [4:0] logic_op;
    wire [31:0] logic_a, logic_b, add_a, add_b, logic_answer;
    logic logic_pending, logic_valid, add_pending, add_valid;
    logic [31:0] logic_first, logic_result, add_first, add_result;
    logic first, returned;
    logic [31:0] sum, result;

`ifdef FAST
    localparam logic FAST_PATH = 1;
    rv32_surf_fast dut (
`else
    localparam logic FAST_PATH = 0;
    rv32_surf_ops dut (
`endif
        .clk, .reset, .imem_addr(pc), .imem_rdata, .dmem_rdata, .dmem_read, .dmem_write,
        .dmem_addr, .dmem_wdata, .id, .ex, .issued, .\tags[0] (young), .\tags[1] (mem),
        .a, .rs2_data, .wait_a, .wait_b, .stall, .issue, .kill, .redirect,
        .ctrl_tags, .ctrl_held, .ctrl_saved, .redirect_pending, .wait_jalr,
        .commit_valid(wb.valid), .commit_pc(wb.pc), .commit_insn(wb.insn),
        .commit_fault(wb.fault), .commit_rd(wb.rd), .commit_data(wb.data),
        .\src_a.match_q (match_a), .\src_b.match_q (match_b),
        .\src_a.snapshot (snapshot_a), .\src_b.snapshot (snapshot_b),
        .\arithmetic.valid (add_valid), .\arithmetic.result (add_result),
        .\arithmetic.launch (scalar_launch), .\arithmetic.clk (add_clk),
        .\arithmetic.reset (add_reset), .\arithmetic.sub (sub),
        .\arithmetic.a (add_a), .\arithmetic.b (add_b),
        .\operations.valid (logic_valid), .\operations.result (logic_result),
        .\operations.launch (logic_launch), .\operations.clk (logic_clk),
        .\operations.reset (logic_reset), .\operations.op (logic_op),
        .\operations.a (logic_a), .\operations.b (logic_b),
        .\control.clk (tx_clk), .\control.reset (tx_reset),
        .\control.launch (launch), .\control.base (base), .\control.offset (offset),
        .\control.valid (returned), .\control.result (result),
        `include "regfile.svh"
    );

    // Each graph accepts a launch at n and updates its output after n+1.
    rv32_logic_reference operations (.op(logic_op), .a(logic_a), .b(logic_b), .result(logic_answer));
    always_ff @(posedge clk) begin
        logic_pending <= !logic_reset && logic_launch;
        logic_valid <= !logic_reset && logic_pending;
        logic_first <= logic_answer;
        logic_result <= !logic_reset && logic_pending ? logic_first : 0;
        add_pending <= !add_reset && scalar_launch;
        add_valid <= !add_reset && add_pending;
        add_first <= sub ? add_a - add_b : add_a + add_b;
        add_result <= !add_reset && add_pending ? add_first : 0;
    end
    always_ff @(posedge clk) begin
        first <= !tx_reset && launch;
        sum <= base + offset;
        returned <= !tx_reset && first;
        result <= !tx_reset && first ? sum : 0;
    end

    localparam logic [4:0] BAD = 0, ADD = 1, SUB = 2, SLL = 3, LUI = 11, AUIPC = 12, LW = 13, SW = 14;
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
    wire branch = transfer && !jump;
    assign encoding = pc[1:0] == 0 && (!id.valid || id.pc[1:0] == 0) &&
        (!valid || (ex.instr.pc[1:0] == 0 &&
        (transfer ? ex.op == op && ex.imm == displacement(word) &&
            ex.rs1 == (op == JAL ? 0 : word[19:15]) && ex.rs2 == (jump ? 0 : word[24:20]) &&
            ex.rd == (jump ? word[11:7] : 0) : ex.op < BEQ)));

    wire wb_write = wb.valid && wb.rd != 0;
    // Independently follow the branch from issue through the comparison
    // return. The reference decision never reads the controller's target.
    logic [1:0] branch_delay;
    logic predicate;
    logic [31:0] branch_pc;
    wire early = branch_delay == 2;
    wire decide = branch_delay == 1;
    wire entering = issue && branch;
    wire bad_branch = decide && predicate && |branch_pc[1:0];
    wire branch_redirect = !reset && decide && predicate && !bad_branch;
    wire [31:0] answer = mem.use_logic ? logic_result : add_result;
    // Recompute alignment from the full returned address. A fast-path
    // branch tag carries misalignment even when the branch falls through.
    wire mem_fault = (!mem.branch && !mem.load && !mem.store && mem.fault) || bad_branch ||
                     ((mem.load || mem.store) && |add_result[1:0]);

    // Every valid instruction except BAD selects one data graph. A
    // misaligned jump still launches PC+4 but suppresses its destination.
    function automatic logic aligned_tag(input tag_t t, input logic logic_v, add_v,
                                         input logic [31:0] address);
        logic indirect_or_jal;
        logic [4:0] kind;
        kind = branch_op(t.instr.insn);
        indirect_or_jal = kind == JAL || kind == JALR;
        aligned_tag = logic_v == (t.instr.valid && t.use_logic) &&
            add_v == (t.instr.valid && !t.use_logic && (!t.fault || indirect_or_jal || t.load || t.store)) &&
            (!t.instr.valid || (
                (t.branch == (kind >= BEQ && kind <= BGEU)) &&
                (!t.branch || (t.use_logic && !t.load && !t.store && !t.rd)) &&
                (!(t.load || t.store) ||
                    (!t.use_logic && t.fault == (FAST_PATH && |address[1:0]))) &&
                (!t.fault || t.branch || t.load || t.store || (!t.use_logic && !t.rd))));
    endfunction
    assign lane_tags = aligned_tag(young, logic_pending, add_pending, add_first) &&
                       aligned_tag(mem, logic_valid, add_valid, add_result);
    function automatic logic read_ok(input logic [4:0] src, input logic [2:0] match,
                                     input logic [31:0] snapshot);
        read_ok = snapshot == regs[32*src +: 32] &&
            (!young.instr.valid || young.rd == 0 || match[0] == (src == young.rd)) &&
            (!mem.instr.valid || mem.rd == 0 || match[1] == (src == mem.rd)) &&
            (!wb_write || match[2] == (src == wb.rd));
    endfunction
    assign reads = regs[31:0] == 0 &&
        (!valid || (read_ok(ex.rs1, match_a, snapshot_a) && read_ok(ex.rs2, match_b, snapshot_b)));

    // An unavailable younger value must block a branch or JALR even
    // when an older value of the same register is already readable.
    function automatic [32:0] newest(input logic [4:0] src);
        newest = {1'b0, regs[32*src +: 32]};
        if (wb_write && wb.rd == src) newest = {1'b0, wb.data};
        if (mem.instr.valid && mem.rd == src && !mem_fault)
            newest = {mem.load, answer};
        if (young.instr.valid && young.rd == src)
            newest = {1'b1, 32'b0};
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
    wire misaligned = jump && |destination[1:0];
    wire jump_kill = issue && jump && !misaligned;
    wire squash = jump_kill || branch_redirect;
    always_ff @(posedge clk) begin
        if (reset) branch_delay <= 0;
        else if (entering) begin
            branch_delay <= 2;
            predicate <= taken;
            branch_pc <= destination;
        end else if (early || decide) branch_delay <= branch_delay - 1;
    end

    // Track when a redirect is due and where it must go independently
    // of the controller's saved candidate, tag bits and wait flag.
    logic [1:0] delay_left;
    logic [31:0] wanted;
    wire due = delay_left == 1;
    wire waiting = delay_left != 0;
    always_ff @(posedge clk) begin
        if (reset) delay_left <= 0;
        else if (jump_kill) begin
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
    assign branches = branch_delay != 3 && early == (young.instr.valid && young.branch) &&
        decide == (mem.instr.valid && mem.branch) &&
        (!(early || decide) || (!waiting && !valid && !first && (returned || ctrl_held) &&
          candidate == branch_pc && !branch_pc[0] &&
          (early ? (logic_first[0] == predicate && young.fault == (FAST_PATH && branch_pc[1])) :
                   (logic_result[0] == predicate && mem.fault == (FAST_PATH && branch_pc[1]) &&
                    !returned && ctrl_held))));
    assign invariant = encoding && tracks && pending && reads && lane_tags && branches;

    wire use_logic = branch || (ex.op >= SLL && ex.op <= LUI);
    wire [31:0] rhs = word[6:0] == 7'h13 ? ex.imm : rs2_data;
    wire operands = (!logic_launch || (logic_op == ex.op && logic_a == a &&
                     logic_b == (ex.op == LUI ? ex.imm : rhs))) &&
        (!scalar_launch || (sub == (ex.op == SUB) && add_a == (jump || ex.op == AUIPC ? ex.instr.pc : a) &&
         add_b == (jump ? 32'd4 : ex.op == ADD || ex.op == SUB ? rhs : ex.imm)));
    wire bad = ex.op == BAD || misaligned;
    wire [31:0] address = a + ex.imm;
    wire fast_fault = (branch && |destination[1:0]) ||
                      ((ex.op == LW || ex.op == SW) && |address[1:0]);
    // A bad LW keeps its destination in the first slot to preserve
    // the one-cycle shadow. MEM removes it from the bypass.
    wire marked = bad || (FAST_PATH && fast_fault);
    assign resolve = kill == squash && redirect == (branch_redirect || (!reset && due)) &&
        issued.instr.valid == issue &&
        (!issue || (issued.instr == ex.instr && issued.use_logic == use_logic &&
            issued.branch == branch && issued.load == (ex.op == LW) && issued.store == (ex.op == SW) &&
            issued.fault == marked && issued.rd == (bad ? 0 : ex.rd))) &&
        scalar_launch == (issue && !use_logic && ex.op != BAD) &&
        logic_launch == (issue && use_logic) && operands &&
        logic_clk == clk && add_clk == clk && logic_reset == reset && add_reset == reset;

    wire indirect = jump_kill && op == JALR;
    wire freeze = entering || early;
    wire relative = !reset && !stall && !squash && !waiting && !freeze &&
                    id.valid && id_op != 0 && id_op != JALR;
    assign request = tx_clk == clk && tx_reset == reset && launch == (indirect || relative) &&
        (!indirect || (base == a && offset == ex.imm)) &&
        (!relative || (base == id.pc && offset == displacement(id.insn)));
    assign quiet = !(issue || kill || stall || launch || scalar_launch || logic_launch ||
                     redirect || dmem_read || dmem_write);

    // Branch issue and its first transit cycle hold ID and inject a
    // bubble into EX. Only a fall-through can release ID on the decision edge.
    instr_t next_id, next_ex;
    logic [31:0] next_pc;
    tag_t next_young, next_mem;
    wb_t next_wb;
    always_ff @(posedge clk) begin
        next_pc <= reset ? 0 : branch_redirect ? branch_pc : due ? wanted :
                   squash || waiting || stall || freeze ? pc : pc + 4;
        next_id <= reset || squash || waiting ? '0 : stall || freeze ? id : {1'b1, pc, imem_rdata};
        next_ex <= reset || squash || waiting || freeze ? '0 : stall ? ex.instr : id;
        next_young <= reset ? '0 : issued;
        next_mem <= reset ? '0 : young;
        next_wb.valid <= !reset && mem.instr.valid;
        next_wb.pc <= mem.instr.pc;
        next_wb.insn <= mem.instr.insn;
        next_wb.fault <= !reset && mem.instr.valid && mem_fault;
        next_wb.rd <= !reset && mem.instr.valid && !mem_fault ? mem.rd : 0;
        next_wb.data <= mem.load ? dmem_rdata : answer;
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
                     (!(dmem_read || dmem_write) || dmem_addr == add_result) &&
                     (!dmem_write || dmem_wdata == store_data);
    assign advance = next_pc == pc && same_instr(id, next_id) && same_instr(ex.instr, next_ex) &&
                     young == next_young && mem == next_mem && wb.valid == next_wb.valid &&
                     (!wb.valid || wb == next_wb) && memory_ok && &rf_ok;
endmodule
