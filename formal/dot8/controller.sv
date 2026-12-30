module controller(
    input wire clk, reset, rx_valid,
`ifndef WORD
    input wire dot_valid,
    input wire [9:0] dot_lo, dot_hi,
`endif
    input wire [31:0] imem_rdata, dmem_rdata, rx_result,
`ifdef SCALAR
    output wire ordinary, same, ports
`elsif WORD
    output wire exact
`else
    output wire quiet, invariant, encoding, tags_ok, matches, snapshots,
    output wire forwarding, memory_ok, launches, order, wb_ok, rf_ok
`endif
);
    typedef struct packed {
        logic valid;
        logic [31:0] pc, insn;
    } instr_t;
    typedef struct packed {
        instr_t instr;
        logic [4:0] op, rs1, rs2, rd;
        logic [31:0] imm, target, link;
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
    typedef struct packed {
        logic [31:0] imem_addr;
        instr_t id;
        execute_t ex;
        tag_t young, mem;
        wb_t wb;
        logic [1023:0] regs;
        logic [2:0] src_a_match_q, src_b_match_q;
        logic [31:0] src_a_snapshot, src_b_snapshot;
    } state_t;
    typedef struct packed {
        logic clk, reset, launch, sub;
        logic [31:0] a, b;
    } tx_t;
    typedef struct packed {
        logic dmem_read, dmem_write, issue, stall, redirect, wait_a, wait_b;
        logic [31:0] dmem_addr, dmem_wdata, a, rs2_data;
        tx_t tx;
    } io_t;
    typedef struct packed {
        state_t state;
        io_t io;
    } cpu_t;
    cpu_t dut, base;
    wire [1:0] dot_tag;
    wire dot_clk, dot_reset, dot_launch;
    wire [31:0] dot_a, dot_b;
`ifdef WORD
    logic dot_valid;
    logic [9:0] dot_lo, dot_hi;
`endif
    `include "bindings.svh"

    localparam logic [4:0] DOT8 = 23;
    function automatic logic is_dot(input logic [31:0] insn);
        is_dot = (insn & 32'hfe00_707f) == 32'h0000_000b;
    endfunction

    state_t s;
    io_t io;
    assign s = dut.state;
    assign io = dut.io;
`ifdef SCALAR
    // Only legal DOT8 is excluded here. This includes reserved CUSTOM_0
    // variants and every encoding the scalar core treats as a fault.
    assign ordinary = !is_dot(imem_rdata);
    assign same = s == base.state && dot_tag == 0 && !is_dot(s.id.insn) && s.ex.op != DOT8;
    assign ports = io == base.io && !dot_launch;
`elsif WORD
    `include "word.svh"
`else
    execute_t ex;
    tag_t young, mem;
    wb_t wb;
    assign ex = s.ex;
    assign young = s.young;
    assign mem = s.mem;
    assign wb = s.wb;
    wire valid = ex.instr.valid;
    wire dot_ex = is_dot(ex.instr.insn);
    wire dot_young = is_dot(young.instr.insn);
    wire dot_mem = is_dot(mem.instr.insn);
    wire wb_write = wb.valid && wb.rd != 0;
    wire fault = mem.fault || (dot_mem && !dot_valid) ||
                 (mem.surf && !rx_valid) || ((mem.load || mem.store) && |rx_result[1:0]);

    function automatic logic reserved(input logic [31:0] insn);
        reserved = insn[6:0] == 7'h0b && !is_dot(insn);
    endfunction
    function automatic logic tag_ok(input tag_t t, input logic marked);
        tag_ok = (marked == (t.instr.valid && is_dot(t.instr.insn))) &&
            (!marked || ({t.surf, t.load, t.store, t.fault} == 0 && t.rd == t.instr.insn[11:7])) &&
            (!t.instr.valid || !(t.load || t.store) || t.surf) &&
            (!t.instr.valid || !reserved(t.instr.insn) ||
                (t.fault && !t.surf && !t.load && !t.store && t.rd == 0));
    endfunction
    assign encoding = !valid || (dot_ex == (ex.op == DOT8) &&
        (!dot_ex || (ex.rs1 == ex.instr.insn[19:15] && ex.rs2 == ex.instr.insn[24:20] &&
                     ex.rd == ex.instr.insn[11:7])) &&
        (!reserved(ex.instr.insn) || (ex.op == 0 && ex.rs1 == 0 && ex.rs2 == 0)));
    assign tags_ok = tag_ok(young, dot_tag[0]) && tag_ok(mem, dot_tag[1]);

    function automatic logic match_ok(input logic [4:0] src, input logic [2:0] held);
        match_ok = (!young.instr.valid || young.rd == 0 || held[0] == (src == young.rd)) &&
                   (!mem.instr.valid || mem.rd == 0 || held[1] == (src == mem.rd)) &&
                   (!wb_write || held[2] == (src == wb.rd));
    endfunction
    assign matches = !valid || (match_ok(ex.rs1, s.src_a_match_q) && match_ok(ex.rs2, s.src_b_match_q));
    assign snapshots = s.regs[31:0] == 0 && (!valid ||
        (s.src_a_snapshot == s.regs[32*ex.rs1 +: 32] && s.src_b_snapshot == s.regs[32*ex.rs2 +: 32]));
    assign invariant = matches && snapshots && encoding && tags_ok;

    // Scan from the file to the newest writer. A faulty return cannot
    // hide an older value. DOT8 and loads wait for WB.
    function automatic [32:0] newest(input logic [4:0] src);
        newest = {1'b0, s.regs[32*src +: 32]};
        if (wb_write && wb.rd == src)
            newest = {1'b0, wb.data};
        if (mem.instr.valid && mem.rd == src && !fault)
            newest = {dot_mem || mem.load, mem.surf ? rx_result : mem.result};
        if (young.instr.valid && young.rd == src)
            newest = {dot_young || young.surf, young.result};
        if (src == 0)
            newest = '0;
    endfunction
    wire [32:0] a = newest(ex.rs1);
    wire [32:0] b = newest(ex.rs2);
    wire ready = !a[32] && !b[32];
    assign forwarding = (!valid || (io.wait_a == a[32] && io.wait_b == b[32] &&
        (a[32] || io.a == a[31:0]) && (b[32] || io.rs2_data == b[31:0]))) &&
        io.issue == (!reset && valid && ready) && io.stall == (!reset && valid && !ready);
    assign launches = dot_clk == clk && dot_reset == reset && dot_launch == (io.issue && dot_ex) &&
        (!dot_launch || (!io.tx.launch && !io.redirect && dot_a == io.a && dot_b == io.rs2_data));
    wire [4:0] rs2 = mem.instr.insn[24:20];
    wire [31:0] store_value = wb_write && wb.rd == rs2 ? wb.data : s.regs[32*rs2 +: 32];
    assign memory_ok = io.dmem_read == (!reset && mem.instr.valid && mem.load && !fault) &&
        io.dmem_write == (!reset && mem.instr.valid && mem.store && !fault) &&
        (!(io.dmem_write || io.dmem_read) || io.dmem_addr == rx_result) &&
        (!io.dmem_write || io.dmem_wdata == store_value);
    assign quiet = !(io.issue || io.stall || io.redirect || io.tx.launch || dot_launch ||
                     io.dmem_read || io.dmem_write);

    // Check all register writes, including reset, x0 and fault suppression.
    wire [31:0] rf_word_ok;
    for (genvar i = 0; i < 32; i++) begin : regfile
        logic [31:0] expected;
        always_ff @(posedge clk)
            expected <= reset ? 0 : wb_write && wb.rd == i ? wb.data : s.regs[32*i +: 32];
        assign rf_word_ok[i] = s.regs[32*i +: 32] == expected;
    end
    assign rf_ok = &rf_word_ok;

    instr_t next_id, next_ex, next_young;
    tag_t next_mem;
    wb_t next_wb;
    always_ff @(posedge clk) begin
        next_id <= reset || io.redirect ? '0 : io.stall ? s.id : {1'b1, s.imem_addr, imem_rdata};
        next_ex <= reset || io.redirect ? '0 : io.stall ? ex.instr : s.id;
        next_young <= reset ? '0 : {io.issue, ex.instr.pc, ex.instr.insn};
        next_mem <= reset ? '0 : young;
        next_wb.valid <= !reset && mem.instr.valid;
        next_wb.pc <= mem.instr.pc;
        next_wb.insn <= mem.instr.insn;
        next_wb.fault <= !reset && mem.instr.valid && fault;
        next_wb.rd <= !reset && mem.instr.valid && !fault ? mem.rd : 0;
        next_wb.data <= dot_mem ? (32'd0 + dot_lo + dot_hi) :
                        mem.load ? dmem_rdata : mem.surf ? rx_result : mem.result;
    end
    function automatic logic same_instr(input instr_t a, input instr_t b);
        same_instr = a.valid == b.valid && (!a.valid || a == b);
    endfunction
    assign order = same_instr(next_id, s.id) && same_instr(next_ex, ex.instr) &&
                   same_instr(next_young, young.instr) && next_mem == mem;
    assign wb_ok = wb.valid == next_wb.valid && wb.fault == next_wb.fault &&
                   wb.rd == next_wb.rd && (!wb.valid || next_wb == wb);
`endif
endmodule
