// A logical FIFO independent of the physical head bit. Start just after drop.
// One pending pulse, if present, belongs to the youngest occupied entry.
module slot (
    input wire service, head, has_old, want_two, in_flight, idle_selection,
    input wire [29:0] arch_pc,
    input wire [991:0] regs,
    input wire [31:0] older, younger, incoming, load_data, stale_data,
    input wire [133:0] older_reply, younger_reply, unused0, unused1,
    input wire [61:0] stale_tag0, stale_tag1,
    input wire fetch_valid, issue_stall, retire_stall, ready,
    input wire [10:0] other_valid, other_ready, other_stall,
    input wire [351:0] other_imem, other_dmem,
    input wire [133:0] stray_primary, stray_primary_zero,
    input wire [31:0] stray_wb, stray_wb_zero,
    output wire launched, captured, granted, returned, retired, advanced, ordered, reserved, intact, ok
);
    wire old_serial, young_serial, incoming_serial;
    wire [4:0] old_rd, young_rd, incoming_rd, young_a, young_b, incoming_a, incoming_b;
    wire [30:0] old_mask, young_mask, incoming_mask;
    tags front (.word(older), .serial(old_serial), .rd(old_rd), .mask(old_mask));
    tags second (.word(younger), .serial(young_serial), .rd(young_rd), .mask(young_mask),
                 .a(young_a), .b(young_b));
    tags candidate (.word(incoming), .serial(incoming_serial), .rd(incoming_rd), .mask(incoming_mask),
                    .a(incoming_a), .b(incoming_b));

    wire pair_conflict = old_rd != 0 &&
        (young_a == old_rd || young_b == old_rd || young_rd == old_rd);
    wire two = has_old && want_two && !old_serial && !pair_conflict;
    wire pending = has_old && in_flight;
    wire selection = pending ? head ^ two : idle_selection;
    wire [30:0] busy = (has_old ? old_mask : 0) | (two ? young_mask : 0);
    wire [1:0] occupied = head ? {has_old, two} : {two, has_old};
    wire [1:0] completed = occupied & ~(pending ? (2'b01 << selection) : 2'b00);
    wire [29:0] pc = arch_pc + (has_old && !old_serial ? 30'd1 : 0) +
                     (two && !young_serial ? 30'd1 : 0);
    wire [61:0] first_tag = {arch_pc, older};
    wire [61:0] second_tag = {arch_pc + 30'd1, younger};
    wire [61:0] tag0 = occupied[0] ? (head ? second_tag : first_tag) : stale_tag0;
    wire [61:0] tag1 = occupied[1] ? (head ? first_tag : second_tag) : stale_tag1;

    // A received packet is arbitrary except for the proven write-enable
    // encoding. An incomplete slot can still contain a previous packet.
    wire [4:0] rd = older_reply[129:125];
    wire [30:0] write_mask;
    for (genvar i = 0; i < 31; i++)
        assign write_mask[i] = rd == i+1;
    wire [133:0] original = {older_reply[133:61], write_mask, older_reply[29:0]};
    wire [133:0] effects0 = completed[0] ? (head ? younger_reply : original) : unused0;
    wire [133:0] effects1 = completed[1] ? (head ? original : younger_reply) : unused1;
    wire [133:0] reply = two ? younger_reply : original;
    wire [1487:0] state [0:11];
    assign state[0] = {1'b0, selection, pending, selection, pending, head, head,
                       stale_data, effects1, effects0, tag1, tag0, completed, occupied,
                       busy, regs, pc};

    // The offer rule uses live instruction identities, never the RTL busy bits.
    wire conflict = has_old && old_rd != 0 &&
        (incoming_a == old_rd || incoming_b == old_rd || incoming_rd == old_rd);
    wire issue = fetch_valid && !issue_stall && !two && !(has_old && old_serial) && !conflict;
    wire target_slot = head ^ has_old;
    wire [31:0] result = original[92:61];
    wire [31:0] store_data = original[124:93];
    wire load = original[130], store = original[131];
    wire fault = original[132], redirect = original[133];
    wire [31:0] data = load ? load_data : result;
    wire memory = load || store;
    wire grant = has_old && !retire_stall && (!memory || ready);
    wire [10:0] issued, sent, done, accepted, mem_valid, mem_store, read, write;
    wire [10:0] commit, bad, taken, wb, wb_load;
    wire [31:0] fetch_pc [0:10], address [0:10], wdata [0:10];
    wire [31:0] commit_pc [0:10], commit_insn [0:10], commit_data [0:10];
    wire [4:0] dest [0:10];
    wire [29:0] tx_pc [0:10];
    wire [991:0] tx_regs [0:10];
    wire [31:0] tx_insn [0:10], wb_result [0:10], wb_response [0:10];

    // Offer, send, receive, decide, return, overlap twice to settle both
    // transparent latches, return tail, PC edge, acknowledge, disarm.
    for (genvar n = 0; n <= 10; n++) begin : windows
        localparam [3:0] BASIC = n < 6 ? n + 3 : n < 9 ? n + 2 : n - 8;
        wire [3:0] window = service && n == 2 ? 4'd11 : service && n == 3 ? 4'd12 : BASIC;
        wire [133:0] primary_one = n == 2 && pending ? reply : stray_primary;
        wire [133:0] primary_zero = n == 2 && pending ? ~reply : stray_primary_zero;
        wire [31:0] wb_one = n >= 5 && n <= 6 && grant ? data : stray_wb;
        wire [31:0] wb_zero = n >= 5 && n <= 6 && grant ? ~data : stray_wb_zero;
        phase event_i (
            .phase_q(state[n]), .following(state[n+1]), .window, .reset(1'b0),
            .stall(n == 0 ? issue_stall : n == 3 ? retire_stall : other_stall[n]),
            .imem_valid(n == 0 ? fetch_valid : other_valid[n]),
            .imem_rdata(n == 0 ? incoming : other_imem[32*n +: 32]),
            .dmem_ready(n == 3 ? ready : other_ready[n]),
            .dmem_rdata(n >= 4 && n <= 7 ? load_data : other_dmem[32*n +: 32]),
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

    wire [1:0] allocation = issue ? (2'b01 << target_slot) : 0;
    wire [1:0] release_mask = grant ? (2'b01 << head) : 0;
    wire [1:0] next_occupied = (occupied | allocation) & ~release_mask;
    wire [1:0] next_completed = occupied & ~release_mask;
    wire [30:0] reserved_on_send = busy | (issue ? incoming_mask : 0);
    wire [30:0] next_busy = (has_old && !grant ? old_mask : 0) |
                             (two ? young_mask : 0) | (issue ? incoming_mask : 0);

    wire [2:0] tx_ok;
    for (genvar j = 1; j <= 3; j++)
        assign tx_ok[j-1] = !sent[j] || {tx_pc[j], tx_regs[j], tx_insn[j]} == {pc, regs, incoming};
    assign launched = issued == {7'b0, {2{service && issue}}, issue, 1'b0} && sent == issued &&
        fetch_pc[0] == {pc, 2'b00} && (&tx_ok) &&
        state[2][1054:1053] == (occupied | allocation) && state[2][1052:1022] == reserved_on_send;
    assign captured = state[3][1056:1055] == occupied && done[8:3] == {6{has_old}} &&
        mem_valid[8:3] == {6{has_old && memory}} && mem_store[8:3] == {6{has_old && store}} &&
        (!has_old || (head ? state[3][1315 +: 134] : state[3][1181 +: 134]) == original) &&
        (!two || (head ? state[3][1181 +: 134] : state[3][1315 +: 134]) == younger_reply) &&
        (!(has_old && memory) || (address[3] == result && (!store || wdata[3] == store_data)));
    assign granted = accepted == {{7{grant}}, 4'd0} && wb == {3'd0, {4{grant}}, 4'd0};
    wire [3:0] args_ok;
    for (genvar k = 4; k <= 7; k++)
        assign args_ok[k-4] = wb_load[k] == load && wb_result[k] == result &&
                              (!load || wb_response[k] == load_data);
    assign returned = !grant || ((&args_ok) && commit_data[7] == data);
    assign retired = commit[8] == grant && read[8] == (grant && load) &&
        write[8] == (grant && store) && taken[8] == (grant && redirect) &&
        bad[8] == (grant && fault) && (!grant ||
        ({commit_pc[8], commit_insn[8], dest[8], commit_data[8]} == {arch_pc, 2'b00, older, rd, data} &&
         (!memory || address[8] == result) && (!store || wdata[8] == store_data)));

    wire [991:0] next_regs;
    for (genvar i = 0; i < 31; i++)
        assign next_regs[32*i +: 32] = grant && rd == i+1 ? data : regs[32*i +: 32];
    // Compute the next fetch PC by counting surviving nonserial entries from
    // the new architectural PC. A serial entry does not advance fetch early.
    wire [29:0] arch_after = !grant ? arch_pc : old_serial ? original[29:0] : arch_pc + 30'd1;
    wire [29:0] target = arch_after + (has_old && !grant && !old_serial ? 30'd1 : 0) +
                         (two && !young_serial ? 30'd1 : 0) +
                         (issue && !incoming_serial ? 30'd1 : 0);
    assign advanced = state[5][1021:0] == {regs, pc} && state[7][1021:0] == {next_regs, pc} &&
        state[8][1021:0] == {next_regs, pc} && state[9][1021:0] == {next_regs, target} &&
        state[11][1021:0] == {next_regs, target};

    wire [1487:0] post = state[11];
    wire after_head = head ^ grant;
    wire [61:0] tag_after0 = post[1057 +: 62];
    wire [61:0] tag_after1 = post[1119 +: 62];
    wire [61:0] retained_first = after_head ? tag_after1 : tag_after0;
    wire [61:0] retained_second = after_head ? tag_after0 : tag_after1;
    assign ordered = post[1482:1481] == {2{after_head}} &&
        (!next_occupied[after_head] || retained_first[61:32] == arch_after) &&
        (!next_occupied[!after_head] || (next_occupied[after_head] &&
            retained_second[61:32] == arch_after + 30'd1));
    assign reserved = post[1487:1483] == {1'b0, target_slot, issue, target_slot, issue} &&
        post[1056:1022] == {next_completed, next_occupied, next_busy};
    assign intact =
        (!issue || (target_slot ? tag_after1 : tag_after0) == {pc, incoming}) &&
        (!(has_old && !grant) || ((head ? tag_after1 : tag_after0) == first_tag &&
            (head ? post[1315 +: 134] : post[1181 +: 134]) == original)) &&
        (!two || ((head ? tag_after0 : tag_after1) == second_tag &&
            (head ? post[1181 +: 134] : post[1315 +: 134]) == younger_reply));
    assign ok = launched && captured && granted && returned && retired && advanced &&
                ordered && reserved && intact;
endmodule
