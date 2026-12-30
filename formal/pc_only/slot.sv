// One induction step from the end of drop through the next drop. A blocked
// completion contains the effects of its original PC, RF and held instruction.
module slot (
    input wire [29:0] pc,
    input wire [991:0] regs,
    input wire pending, fetch_valid, issue_stall, retire_stall, ready,
    input wire [31:0] held_insn, next_insn, load_data, old_data,
    input wire [133:0] old_effects,
    input wire [10:0] other_valid, other_ready, other_stall,
    input wire [351:0] other_imem, other_dmem,
    input wire [133:0] stray_primary, stray_primary_zero,
    input wire [31:0] stray_wb, stray_wb_zero,
    output wire launched, captured, granted, returned, retired, advanced, held, ok
);
    wire issue = !pending && fetch_valid && !issue_stall;
    wire busy = pending || issue;
    wire [31:0] insn = pending ? held_insn : next_insn;
    wire [31:0] left, right, result, store_data;
    wire [29:0] next_pc;
    wire [30:0] enables;
    wire [4:0] rd;
    wire load, store, fault, redirect;
    rv32_cut_read ports (.regs, .rs1(insn[19:15]), .rs2(insn[24:20]), .left, .right);
    rv32_cut_step step (.pc, .insn, .left, .right, .next_pc, .enables,
                        .result, .store_data, .rd, .load, .store, .fault, .redirect);
    wire [133:0] effects = {redirect, fault, store, load, rd, store_data, result, enables, next_pc};
    wire [31:0] data = load ? load_data : result;
    wire memory = load || store;
    wire grant = busy && !retire_stall && (!memory || ready);
    wire blocked = busy && !grant;

    wire [1222:0] state [0:11];
    assign state[0] = {2'b00, pending, old_data, pending ? effects : old_effects,
                       held_insn, regs, pc};
    wire [10:0] issued, sent, done, accepted, mem_valid, mem_store, read, write;
    wire [10:0] commit, bad, taken, wb, wb_load;
    wire [31:0] fetch_pc [0:10], address [0:10], wdata [0:10];
    wire [31:0] commit_pc [0:10], commit_insn [0:10], commit_data [0:10];
    wire [4:0] dest [0:10];
    wire [29:0] tx_pc [0:10];
    wire [991:0] tx_regs [0:10];
    wire [31:0] tx_insn [0:10], wb_result [0:10], wb_response [0:10];

    // Offer, send, receive, decide, return, overlap twice to settle both
    // transparent latches, write tail, PC edge, acknowledge, disarm.
    for (genvar n = 0; n <= 10; n++) begin : windows
        localparam [3:0] WINDOW = n < 6 ? n + 3 : n < 9 ? n + 2 : n - 8;
        wire [133:0] primary_one = n == 2 && issue ? effects : stray_primary;
        wire [133:0] primary_zero = n == 2 && issue ? ~effects : stray_primary_zero;
        wire [31:0] wb_one = n >= 5 && n <= 7 && grant ? data : stray_wb;
        wire [31:0] wb_zero = n >= 5 && n <= 7 && grant ? ~data : stray_wb_zero;
        phase event_i (
            .phase_q(state[n]), .following(state[n+1]), .window(WINDOW), .reset(1'b0),
            .stall(n == 0 ? issue_stall : n == 3 ? retire_stall : other_stall[n]),
            .imem_valid(n == 0 ? fetch_valid : other_valid[n]),
            .imem_rdata(n == 0 ? next_insn : other_imem[32*n +: 32]),
            .dmem_ready(n == 3 ? ready : other_ready[n]),
            .dmem_rdata(n >= 4 && n <= 6 ? load_data : other_dmem[32*n +: 32]),
            .primary_port_one(primary_one), .primary_port_zero(primary_zero),
            .wb_port_one(wb_one), .wb_port_zero(wb_zero),
            .imem_addr(fetch_pc[n]), .issue(issued[n]), .done(done[n]), .accepted(accepted[n]),
            .mem_valid(mem_valid[n]), .mem_store(mem_store[n]),
            .dmem_read(read[n]), .dmem_write(write[n]), .dmem_addr(address[n]), .dmem_wdata(wdata[n]),
            .commit_valid(commit[n]), .commit_fault(bad[n]), .commit_rd(dest[n]),
            .commit_pc(commit_pc[n]), .commit_insn(commit_insn[n]), .commit_data(commit_data[n]),
            .redirect(taken[n]), .primary_port_launch(sent[n]), .primary_port_pc(tx_pc[n]),
            .primary_port_regs(tx_regs[n]), .primary_port_insn(tx_insn[n]),
            .wb_port_launch(wb[n]), .wb_port_load(wb_load[n]), .wb_port_result(wb_result[n]),
            .wb_port_response(wb_response[n])
        );
    end

    // Supplying the ideal rail answers above is justified only if the
    // corresponding pulse and all its sampled operands match this transaction.
    assign launched = issued == {9'b0, issue, 1'b0} && sent == issued &&
        fetch_pc[0] == {pc, 2'b00} &&
        (!issue || {tx_pc[1], tx_regs[1], tx_insn[1]} == {pc, regs, next_insn});
    assign captured = done == {blocked, {7{busy}}, {3{pending}}} &&
        mem_valid[8:3] == {6{busy && memory}} && mem_store[8:3] == {6{busy && store}} &&
        (!busy || (state[3][1054 +: 134] == effects && state[3][1022 +: 32] == insn)) &&
        (!(busy && memory) || (address[3] == result && (!store || wdata[3] == store_data)));
    assign granted = accepted == {{7{grant}}, 4'd0} && wb == {4'd0, {3{grant}}, 4'd0};
    wire [2:0] args_ok;
    for (genvar k = 4; k <= 6; k++)
        assign args_ok[k-4] = wb_load[k] == load && wb_result[k] == result &&
                              (!load || wb_response[k] == load_data);
    assign returned = !grant || ((&args_ok) && commit_data[7] == data);
    assign retired = commit[8] == grant && read[8] == (grant && load) &&
        write[8] == (grant && store) && taken[8] == (grant && redirect) &&
        bad[8] == (grant && fault) && (!grant ||
        ({commit_pc[8], commit_insn[8], dest[8], commit_data[8]} == {pc, 2'b00, insn, rd, data} &&
         (!memory || address[8] == result) && (!store || wdata[8] == store_data)));

    wire [991:0] next_regs;
    for (genvar i = 0; i < 31; i++)
        assign next_regs[32*i +: 32] = grant && rd == i+1 ? data : regs[32*i +: 32];
    wire [29:0] target = grant ? next_pc : pc;
    assign advanced = state[5][1021:0] == {regs, pc} && state[7][1021:0] == {next_regs, pc} &&
        state[8][1021:0] == {next_regs, pc} && state[9][1021:0] == {next_regs, target} &&
        state[11][1021:0] == {next_regs, target};
    assign held = state[11][1222:1220] == {2'b00, blocked} &&
        (!blocked || state[11][1022 +: 166] == {effects, insn});
    assign ok = launched && captured && granted && returned && retired && advanced && held;
endmodule
