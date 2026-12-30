module monitor #(parameter integer DUAL = 1, SERIAL_WAW = 0) (
    input wire clk, reset,
    input wire [31:0] imem_rdata, imem_rdata2, dmem_rdata,
    output wire quiet, decode, dispatch, execute, memory, contract,
    output wire owners, effective, unique_writer, lookup, select_ok, compact,
    output wire invariant, queue, encoding, slots, reads0, reads1,
    output wire front, tx, pipeline, retire, regfile, filled
);
    `include "isa.svh"

    instruction_t id, id2;
    execute_t decoded, decoded2, ex, ex2;
    tag_t issued, issued2, burst, burst2, mem, mem2;
    wb_t wb, wb2;
    launch_t first, second;
    wire pair_clk, issue, issue2, surf_launch, surf_launch2, stall, redirect;
    wire take, take2, dmem_write, dmem_read;
    wire [1:0] blocked;
    wire [31:0] pc, target, direct_target, branch_target2, link, a0, b0, a1, b1;
    wire [31:0] first_q, second_q, dmem_addr, dmem_wdata;
    wire [1023:0] regs;
    wire [2:0] pair_reason;
`ifdef SCOREBOARD
    wire [191:0] scoreboard;
    wire [5:0] live_slots, hit_a, hit_b, hit_c, hit_d;
    wire [5:0] winner_a, winner_b, winner_c, winner_d;
    wire waw, waw2;
`endif
`ifdef COMPACT
    wire [31:0] waiting;
`endif
    `CPU dut (
`ifdef SCOREBOARD
        .live_slots, .waw, .waw2,
        .\lane[0].src_a.hit (hit_a), .\lane[0].src_a.winner (winner_a),
        .\lane[0].src_b.hit (hit_b), .\lane[0].src_b.winner (winner_b),
        .\lane[1].src_a.hit (hit_c), .\lane[1].src_a.winner (winner_c),
        .\lane[1].src_b.hit (hit_d), .\lane[1].src_b.winner (winner_d),
`elsif COMPACT
        .waiting,
`endif
        .clk, .reset, .imem_rdata, .imem_rdata2, .imem_addr(pc),
        .dmem_rdata, .dmem_read, .dmem_write, .dmem_addr, .dmem_wdata,
        .issue, .issue2, .surf_launch, .surf_launch2, .stall, .redirect, .pair_reason,
        .id, .id2, .decoded, .decoded2, .take, .take2, .blocked,
        .ex, .ex2, .target, .direct_target, .branch_target2, .link, .issued, .issued2, .burst, .burst2, .mem, .mem2,
        .\lane[0].a (a0), .\lane[0].rs2_data (b0),
        .\lane[1].a (a1), .\lane[1].rs2_data (b1),
        .\arithmetic.clk (pair_clk),
        .\arithmetic.first_a (first.a), .\arithmetic.first_b (first.b),
        .\arithmetic.first_sub (first.sub), .\arithmetic.first_q (first_q),
        .\arithmetic.second_a (second.a), .\arithmetic.second_b (second.b),
        .\arithmetic.second_sub (second.sub), .\arithmetic.second_q (second_q),
        .commit_valid(wb.valid), .commit_pc(wb.pc), .commit_insn(wb.insn),
        .commit_fault(wb.fault), .commit_rd(wb.rd), .commit_data(wb.data),
        .commit_valid2(wb2.valid), .commit_pc2(wb2.pc), .commit_insn2(wb2.insn),
        .commit_fault2(wb2.fault), .commit_rd2(wb2.rd), .commit_data2(wb2.data),
        `include "regfile.svh"
    );

    // The first lane can pair with a conditional branch in the second.
    // The store base must be ready at issue. MEM consumes its data.
    function automatic logic raw(input execute_t older, younger);
        raw = older.rd != 0 && (younger.rs1 == older.rd || younger.rs2 == older.rd);
    endfunction
    assign queue = pc[1:0] == 0 && id2.valid == (DUAL && id.valid) &&
        (!id.valid || (id.pc[1:0] == 0 && id2.pc == id.pc + 4 &&
                       pc == id.pc + (DUAL ? 8 : 4)));
    assign encoding = (!ex.instr.valid || (encoded(ex, 1'b0) && ex.instr.pc[1:0] == 0 &&
        (ex.op < BEQ || ex.op == JALR || direct_target == ex.instr.pc + ex.imm) &&
        link == ex.instr.pc + 4)) &&
        (!ex2.instr.valid || (DUAL && ex.instr.valid && encoded(ex2, 1'b1) &&
          (ex2.op < BEQ || branch_target2 == ex2.instr.pc + ex2.imm) &&
          ex2.instr.pc == ex.instr.pc + 4 && ex.pairable && ex2.pairable &&
          !raw(ex, ex2) && !(ex.memory && ex2.memory)));

    function automatic logic consistent(input tag_t t);
        consistent = (!(t.load || t.store) || (t.surf && !t.fault && !(t.load && t.store))) &&
            (!t.surf || t.instr.valid) &&
            (t.rd == 0 || (t.instr.valid && !t.store && !t.fault));
    endfunction
    function automatic logic ordered(input tag_t older, younger);
        ordered = consistent(older) && consistent(younger) &&
            (!younger.instr.valid || (DUAL && older.instr.valid &&
              younger.instr.pc == older.instr.pc + 4 &&
              !((older.load || older.store) && (younger.load || younger.store))));
    endfunction
    assign slots = regs[31:0] == 0 && ordered(burst, burst2) && ordered(mem, mem2) &&
        (wb.rd == 0 || (wb.valid && !wb.fault)) && (wb2.rd == 0 || (wb2.valid && !wb2.fault)) &&
        (!wb2.valid || (DUAL && wb.valid && wb2.pc == wb.pc + 4));

    function automatic logic fault(input tag_t t);
        fault = t.fault || ((t.load || t.store) && |t.result[1:0]);
    endfunction

    // Replace the old candidate on every newer match. A pending writer
    // replaces readiness too. Faulted loads fall out when MEM resolves.
    function automatic [31:0] after_wb(input logic [4:0] src);
        after_wb = regs[32*src +: 32];
        if (wb.valid && !wb.fault && wb.rd == src) after_wb = wb.data;
        if (wb2.valid && !wb2.fault && wb2.rd == src) after_wb = wb2.data;
        if (src == 0) after_wb = 0;
    endfunction
    function automatic logic ready(input logic [4:0] src, input logic [31:0] actual);
        logic [32:0] want;
        want = {1'b0, after_wb(src)};
        if (mem.instr.valid && !fault(mem) && mem.rd == src) want = {mem.load, mem.result};
        if (mem2.instr.valid && !fault(mem2) && mem2.rd == src) want = {mem2.load, mem2.result};
        if (burst.instr.valid && burst.rd == src) want = {burst.surf, burst.result};
        if (burst2.instr.valid && burst2.rd == src) want = {burst2.surf, burst2.result};
        if (src == 0) want = 0;
        ready = want == {1'b0, actual};
    endfunction
    assign reads0 = !ex.instr.valid || (ready(ex.rs1, a0) && ready(ex.rs2, b0));
    assign reads1 = !ex2.instr.valid || (ready(ex2.rs1, a1) && ready(ex2.rs2, b1));
`ifdef SCOREBOARD
    `include "owners.svh"
`else
    assign owners = 1;
    assign effective = 1;
    assign unique_writer = 1;
    assign lookup = 1;
    assign select_ok = 1;
    wire collision = 0;
    wire collision2 = 0;
`endif
`ifdef COMPACT
    // A faulting jump leaves an older load visible. An aligned jump
    // squashes decode, so it never needs to clear a busy bit in EX.
    function automatic logic pending(input logic [4:0] src);
        pending = 0;
        if (burst.instr.valid && burst.rd == src) pending = burst.load;
        if (burst2.instr.valid && burst2.rd == src) pending = burst2.load;
        if (ex.instr.valid && ex.op != JAL && ex.op != JALR && ex.rd == src) pending = ex.surf;
        if (ex2.instr.valid && ex2.rd == src) pending = ex2.surf;
        if (src == 0) pending = 0;
    endfunction
    wire [31:0] expected_wait;
    for (genvar r = 0; r < 32; r++) assign expected_wait[r] = pending(r);
    assign compact = waiting == expected_wait;
    wire ignore_decision = reset || redirect;
`else
    assign compact = 1;
    wire ignore_decision = reset;
`endif
    assign invariant = queue && encoding && slots && reads0 && reads1 &&
                       owners && unique_writer && compact;

    // The ID interlock predicts availability one edge ahead. It still
    // treats an in-flight load as busy even if its address will fault.
    function automatic logic wait_next(input logic [4:0] src);
        wait_next = 0;
        if (burst.instr.valid && burst.rd == src) wait_next = burst.load;
        if (burst2.instr.valid && burst2.rd == src) wait_next = burst2.load;
        if (issued.instr.valid && issued.rd == src) wait_next = issued.surf;
        if (issued2.instr.valid && issued2.rd == src) wait_next = issued2.surf;
        if (src == 0) wait_next = 0;
    endfunction
    wire busy0 = wait_next(decoded.rs1) || wait_next(decoded.rs2);
    wire busy1 = wait_next(decoded2.rs1) || wait_next(decoded2.rs2);
    wire [2:0] why = !DUAL ? 1 : !decoded.pairable ? 2 :
        !decoded2.pairable || (decoded.memory && decoded2.memory) ? 3 :
        raw(decoded, decoded2) ? 4 : busy1 ? 5 : collision2 ? 6 : 0;
    assign decode = decoded.instr == id && decoded2.instr == (DUAL ? id2 : '0) &&
                    encoded(decoded, 1'b0) && encoded(decoded2, 1'b1);
    assign dispatch = ignore_decision || (blocked == {busy1, busy0} &&
        take == (id.valid && !busy0 && !collision) && take2 == (take && id2.valid && why == 0));

    wire [31:0] rhs0 = ex.instr.insn[6:0] == 7'h13 ? ex.imm : b0;
    wire [31:0] rhs1 = ex2.instr.insn[6:0] == 7'h13 ? ex2.imm : b1;
    wire taken = transfer(ex.op, a0, b0);
    wire taken2 = transfer(ex2.op, a1, b1);
    wire [31:0] dest0 = ex.op == JALR ? (a0 + ex.imm) & 32'hffff_fffe : ex.instr.pc + ex.imm;
    wire [31:0] dest1 = ex2.instr.pc + ex2.imm;
    wire [31:0] destination = issue && taken ? dest0 : dest1;
    wire misaligned = taken && |dest0[1:0];
    wire misaligned2 = taken2 && |dest1[1:0];
    wire squash = (issue && taken && !misaligned) || (issue2 && taken2 && !misaligned2);
    function automatic logic issue_ok(input execute_t e, input tag_t t, input logic bad,
                                     input logic [31:0] a, b);
        issue_ok = t.instr.valid == e.instr.valid &&
            (!t.instr.valid ? !t.surf && !t.load && !t.store && !t.rd :
             t.instr == e.instr && t.surf == e.surf && t.load == (e.op == LW) &&
             t.store == (e.op == SW) && t.fault == bad && t.rd == (bad ? 0 : e.rd) &&
             (e.surf || t.result == logic_result(e, a, b)));
    endfunction
    assign execute = issue == (!reset && ex.instr.valid) && issue2 == (!reset && ex2.instr.valid) &&
        surf_launch == (issue && ex.surf) && surf_launch2 == (issue2 && ex2.surf) &&
        redirect == squash && (!squash || target == destination) &&
        (reset || (issue_ok(ex, issued, ex.op == BAD || misaligned, a0, rhs0) &&
                   issue_ok(ex2, issued2, misaligned2, a1, rhs1)));

    // Sample only at CPU edges. The unmodified untimed pair defines the
    // two sums that must be present by the following capture edge.
    function automatic [31:0] sum(input launch_t op);
        sum = op.sub ? op.a - op.b : op.a + op.b;
    endfunction
    assign contract = pair_clk == clk && first_q == sum(first) && second_q == sum(second);
    launch_t next_first, next_second;
    tag_t next_burst, next_burst2, next_mem, next_mem2;
    always_ff @(posedge clk) begin
        next_first <= issue ? operands(ex, a0, rhs0) : 0;
        next_second <= issue2 ? operands(ex2, a1, rhs1) : 0;
        next_burst <= reset ? '0 : issued;
        next_burst2 <= reset ? '0 : issued2;
        next_mem <= reset ? '0 : burst;
        next_mem2 <= reset ? '0 : burst2;
        if (!reset && burst.surf) next_mem.result <= first_q;
        if (!reset && burst2.surf) next_mem2.result <= second_q;
    end
    assign tx = first == next_first && second == next_second;
    assign pipeline = burst == next_burst && burst2 == next_burst2 && mem == next_mem && mem2 == next_mem2;

    // The fetch inputs are separate arbitrary words each cycle. The
    // remaining word must be preserved after a one-wide acceptance.
    instruction_t next_id, next_id2;
    execute_t next_ex, next_ex2;
    logic [31:0] next_pc;
    logic next_stall;
    logic [2:0] next_reason;
    always_ff @(posedge clk) begin
        next_stall <= !reset && !squash && id.valid && (busy0 || collision);
        next_reason <= why;
        next_ex <= decoded;
        next_ex2 <= decoded2;
        next_ex.instr.valid <= !reset && !squash && take;
        next_ex2.instr.valid <= !reset && !squash && take2;
        if (reset || squash) begin
            next_pc <= reset ? 0 : destination;
            next_id <= '0;
            next_id2 <= '0;
        end else if (id.valid && !take) begin
            next_pc <= pc;
            next_id <= id;
            next_id2 <= id2;
        end else if (id2.valid && !take2) begin
            next_pc <= pc + 4;
            next_id <= id2;
            next_id2 <= {1'b1, pc, imem_rdata};
        end else begin
            next_pc <= pc + (DUAL ? 8 : 4);
            next_id <= {1'b1, pc, imem_rdata};
            next_id2 <= {DUAL != 0, pc + 32'd4, imem_rdata2};
        end
    end
    assign front = pc == next_pc && id == next_id && id2 == next_id2 &&
        ex.instr.valid == next_ex.instr.valid && (!ex.instr.valid || ex == next_ex) &&
        ex2.instr.valid == next_ex2.instr.valid && (!ex2.instr.valid || ex2 == next_ex2) &&
        stall == (!reset && next_stall) && pair_reason == (issue ? next_reason : 0);

    // Both WB slots are older than this store. Only a lane-1 store
    // may use its same-pair writer, which is younger than both WB slots.
    wire [4:0] src = mem2.store ? mem2.instr.insn[24:20] : mem.instr.insn[24:20];
    wire partner = mem2.store && mem.instr.valid && !fault(mem) && src != 0 && mem.rd == src;
    wire [31:0] store_data = partner ? mem.result : after_wb(src);
    wire active0 = !reset && mem.instr.valid && !fault(mem);
    wire active1 = !reset && mem2.instr.valid && !fault(mem2);
    assign memory = dmem_read == ((active0 && mem.load) || (active1 && mem2.load)) &&
        dmem_write == ((active0 && mem.store) || (active1 && mem2.store)) &&
        !(dmem_read && dmem_write) && (!dmem_write || dmem_wdata == store_data) &&
        (!(dmem_read || dmem_write) || dmem_addr == (mem.load || mem.store ? mem.result : mem2.result));
    assign quiet = !(dmem_read || dmem_write || redirect || stall || issue || issue2 ||
                     surf_launch || surf_launch2);

    function automatic [102:0] writeback(input tag_t t);
        wb_t w;
        w.valid = !reset && t.instr.valid;
        w.pc = t.instr.pc;
        w.insn = t.instr.insn;
        w.fault = w.valid && fault(t);
        w.rd = w.valid && !w.fault ? t.rd : 0;
        w.data = t.load ? dmem_rdata : t.result;
        writeback = w;
    endfunction
    wb_t next_wb, next_wb2;
    always_ff @(posedge clk) begin
        next_wb <= writeback(mem);
        next_wb2 <= writeback(mem2);
    end
    function automatic logic retired(input wb_t actual, expected);
        retired = actual.valid == expected.valid && actual.fault == expected.fault &&
            actual.rd == expected.rd && (!expected.valid || actual == expected);
    endfunction
    assign retire = retired(wb, next_wb) && retired(wb2, next_wb2);
    wire [31:0] updated;
    for (genvar i = 0; i < 32; i++) begin : register
        logic [31:0] expected;
        always_ff @(posedge clk) expected <= reset ? 0 : after_wb(i);
        assign updated[i] = expected == regs[32*i +: 32];
    end
    assign regfile = &updated;

    // Four consecutive groups of independent ADDIs. On the first
    // retirement edge every stage must hold a different group.
    localparam integer STRIDE = DUAL ? 8 : 4;
    assign filled = wb.valid && !wb.fault && wb.pc == 0 && wb.rd == 1 && wb.data == 5 &&
        mem.surf && mem.instr.pc == STRIDE && burst.surf && burst.instr.pc == 2*STRIDE &&
        surf_launch && ex.instr.pc == 3*STRIDE && !stall && !redirect &&
        (DUAL ? wb2.valid && !wb2.fault && wb2.pc == 4 && wb2.rd == 2 && wb2.data == 6 &&
                mem2.surf && mem2.instr.pc == STRIDE+4 && burst2.surf &&
                burst2.instr.pc == 2*STRIDE+4 && surf_launch2 && ex2.instr.pc == 3*STRIDE+4 :
                !(wb2.valid || mem2.instr.valid || burst2.instr.valid || issue2));
endmodule
