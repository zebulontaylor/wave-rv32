module miter #(parameter integer LATENCY = 3) (
    input wire clk, reset, rx_valid,
    input wire [31:0] rx_result, imem_rdata, dmem_rdata,
    output wire invariant, outputs, execution, forwarding, store, order, quiet,
    output wire same_front, same_tags, same_rf, same_wb, snapshots, matches, targets
);
    localparam integer WB = LATENCY + 1;
    localparam logic [4:0] JALR = 22;

    // Match the packed ID, EX and issue tags in rv32_surf_core. The
    // retimed core adds target and link at the low end of EX.
    typedef struct packed {
        logic valid;
        logic [31:0] pc, insn;
    } instruction_t;
    typedef struct packed {
        instruction_t instr;
        logic [4:0] op, rs1, rs2, rd;
        logic [31:0] imm;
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
    } writeback_t;
    typedef struct packed {
        logic clk, reset, launch, sub;
        logic [31:0] a, b;
    } launch_t;
    typedef struct packed {
        logic [31:0] imem_addr, dmem_addr, dmem_wdata;
        logic dmem_read, dmem_write, stall, redirect, issue;
        writeback_t wb;
        tag_t issued;
        logic [31:0] target;
        launch_t tx;
        instruction_t id;
        execute_t ex;
        logic [WB*106-1:0] tags;
        logic [1023:0] regs;
        logic [31:0] a, rs2_data;
        logic wait_a, wait_b;
    } cpu_t;
    cpu_t refcpu, dut;
    wire [31:0] ex_target, ex_link, snapshot_a, snapshot_b, rf_a, rf_b;
    wire [WB:0] match_a, match_b;
    `include "bindings.svh"

    // The final slot can lose a match to a fault on this very cycle.
    // Its registered comparison still describes the pre-fault destination.
    wire [WB:0] live, ok_a, ok_b, active, pending;
    wire [(WB+1)*32-1:0] data;
    wire [(WB+1)*5-1:0] destination;
    wire [(WB+1)*65-1:0] instruction;
    tag_t mem;
    assign mem = refcpu.tags[LATENCY*106 +: 106];
    wire fault = mem.fault || (mem.surf && !rx_valid) ||
                 ((mem.load || mem.store) && rx_result[1:0] != 0);
    wire [WB-1:0] equal_tag;
    wire valid = dut.ex.instr.valid;
    for (genvar i = 0; i <= WB; i++) begin : slot
        wire [4:0] rd;
        if (i < WB) begin
            tag_t r, d;
            assign r = refcpu.tags[i*106 +: 106];
            assign d = dut.tags[i*106 +: 106];
            assign rd = r.rd;
            assign active[i] = live[i] && (i != LATENCY || !fault);
            assign pending[i] = r.surf && (i != LATENCY || r.load);
            assign data[32*i +: 32] = i == LATENCY && r.surf ? rx_result : r.result;
            assign instruction[65*i +: 65] = d.instr;
            assign live[i] = r.instr.valid && rd != 0;
            assign equal_tag[i] = d.instr.valid == r.instr.valid && (!r.instr.valid || d == r);
        end else begin
            assign rd = refcpu.wb.rd;
            assign active[i] = live[i];
            assign pending[i] = 0;
            assign data[32*i +: 32] = refcpu.wb.data;
            assign instruction[65*i +: 65] = {dut.wb.valid, dut.wb.pc, dut.wb.insn};
            assign live[i] = refcpu.wb.valid && rd != 0;
        end
        assign destination[5*i +: 5] = rd;
        assign ok_a[i] = !live[i] || (match_a[i] == (refcpu.ex.rs1 == rd));
        assign ok_b[i] = !live[i] || (match_b[i] == (refcpu.ex.rs2 == rd));
    end

    // Payloads of invalid instructions may differ after a redirect.
    assign same_front = refcpu.imem_addr == dut.imem_addr &&
        refcpu.id.valid == dut.id.valid && (!dut.id.valid || refcpu.id == dut.id) &&
        refcpu.ex.instr.valid == valid && (!valid || refcpu.ex == dut.ex);
    assign same_tags = &equal_tag;
    assign same_rf = refcpu.regs == dut.regs && refcpu.regs[31:0] == 0;
    assign same_wb = refcpu.wb.valid == dut.wb.valid && (!dut.wb.valid || refcpu.wb == dut.wb);
    assign snapshots = !valid || (snapshot_a == rf_a && snapshot_b == rf_b);
    assign matches = !valid || (&ok_a && &ok_b);
    assign targets = !valid || (ex_target == refcpu.ex.instr.pc + refcpu.ex.imm &&
                               ex_link == refcpu.ex.instr.pc + 4 &&
                               (refcpu.ex.op != JALR || refcpu.ex.imm[31:12] == {20{refcpu.ex.imm[11]}}));
    assign invariant = same_front && same_tags && same_rf && same_wb && snapshots && matches && targets;

    wire read_ok = !valid || (dut.a == refcpu.a && dut.rs2_data == refcpu.rs2_data &&
                               dut.wait_a == refcpu.wait_a && dut.wait_b == refcpu.wait_b);
    wire tx_ok = dut.tx.clk == clk && refcpu.tx.clk == clk &&
                 dut.tx.reset == reset && refcpu.tx.reset == reset &&
                 dut.tx.launch == refcpu.tx.launch && (!dut.tx.launch || dut.tx == refcpu.tx);
    wire mem_ok = dut.dmem_read == refcpu.dmem_read && dut.dmem_write == refcpu.dmem_write &&
                  (!(dut.dmem_read || dut.dmem_write) || dut.dmem_addr == refcpu.dmem_addr) &&
                  (!dut.dmem_write || dut.dmem_wdata == refcpu.dmem_wdata);
    assign outputs = read_ok && tx_ok && mem_ok && dut.issue == refcpu.issue &&
                     dut.redirect == refcpu.redirect && dut.stall == refcpu.stall;
    assign execution = (!dut.redirect || dut.target == refcpu.target) &&
                       (!dut.issue || dut.issued == refcpu.issued);

    // An older result is overwritten by every younger active writer,
    // including one whose data is still in flight.
    function automatic [32:0] newest(input logic [4:0] src, input logic [31:0] fallback);
        newest = {1'b0, src == 0 ? 32'b0 : fallback};
        for (int j = WB; j >= 0; j--)
            if (active[j] && src == destination[5*j +: 5])
                newest = {pending[j], data[32*j +: 32]};
    endfunction
    wire [32:0] want_a = newest(refcpu.ex.rs1, rf_a);
    wire [32:0] want_b = newest(refcpu.ex.rs2, rf_b);
    wire blocked = want_a[32] || want_b[32];
    assign forwarding = (!valid || (
        dut.wait_a == want_a[32] && (dut.wait_a || dut.a == want_a[31:0]) &&
        dut.wait_b == want_b[32] && (dut.wait_b || dut.rs2_data == want_b[31:0]))) &&
        dut.stall == (!reset && valid && blocked) &&
        dut.issue == (!reset && valid && !blocked);

    // Stores sample rs2 at MEM. The only older producer still pending
    // is in WB. Younger tags must not participate in this lookup.
    wire [4:0] store_src = mem.instr.insn[24:20];
    wire [31:0] store_value = live[WB] && store_src == refcpu.wb.rd ?
        refcpu.wb.data : refcpu.regs[32*store_src +: 32];
    assign store = dut.dmem_write == (!reset && mem.instr.valid && mem.store && !fault) &&
                   (!dut.dmem_write || dut.dmem_wdata == store_value);

    // Check every stage boundary on the next edge, with no precondition
    // on the previous contents of these monitor registers.
    wire [WB:0] moved;
    wire [64:0] accepted = {dut.issue, dut.ex.instr.pc, dut.ex.instr.insn};
    wire [(WB+1)*65-1:0] next_instruction = {instruction[WB*65-1:0], accepted};
    for (genvar i = 0; i <= WB; i++) begin : progress
        instruction_t expected, actual;
        assign actual = instruction[i*65 +: 65];
        always_ff @(posedge clk)
            expected <= reset ? '0 : next_instruction[i*65 +: 65];
        assign moved[i] = expected.valid == actual.valid && (!actual.valid || expected == actual);
    end
    instruction_t next_id, next_ex;
    always_ff @(posedge clk) begin
        next_id <= reset || dut.redirect ? '0 : dut.stall ? dut.id :
                   {1'b1, dut.imem_addr, imem_rdata};
        next_ex <= reset || dut.redirect ? '0 : dut.stall ? dut.ex.instr : dut.id;
    end
    assign order = &moved && next_id.valid == dut.id.valid && (!dut.id.valid || next_id == dut.id) &&
                   next_ex.valid == valid && (!valid || next_ex == dut.ex.instr);
    assign quiet = !dut.issue && !dut.redirect && !dut.stall && !dut.tx.launch &&
                   !dut.dmem_read && !dut.dmem_write;
endmodule
