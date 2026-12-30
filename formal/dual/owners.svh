    // Compare every reservation bit against a direct destination lookup.
    // A jump still has a raw EX reservation before alignment cancels its
    // link. Similarly, a load owns a MEM bit until its address is checked.
    wire bad0 = fault(mem), bad1 = fault(mem2);
    function automatic [5:0] writers(input logic [4:0] src);
        writers = src == 0 ? 0 : {
            mem.instr.valid && !bad0 && mem.rd == src,
            mem2.instr.valid && !bad1 && mem2.rd == src,
            burst.instr.valid && burst.rd == src, burst2.instr.valid && burst2.rd == src,
            issued.instr.valid && issued.rd == src, issued2.instr.valid && issued2.rd == src
        };
    endfunction
    wire [31:0] allocated, active, exclusive;
    for (genvar r = 0; r < 32; r++) begin : owner
        wire [5:0] row = scoreboard[6*r +: 6];
        wire [5:0] expected = r == 0 ? 0 : {
            mem.instr.valid && mem.rd == r, mem2.instr.valid && mem2.rd == r,
            burst.instr.valid && burst.rd == r, burst2.instr.valid && burst2.rd == r,
            ex.instr.valid && ex.rd == r, ex2.instr.valid && ex2.rd == r
        };
        assign allocated[r] = row == expected;
        assign active[r] = (row & live_slots) == writers(r);
        assign exclusive[r] = (row & (row - 6'd1)) == 0;
    end
    assign owners = &allocated;
    assign effective = &active;
    assign unique_writer = !SERIAL_WAW || &exclusive;

    // At the next issue edge the MEM pair will be retiring. Only
    // surviving EX and burst writers can still compete with the new pair.
    function automatic logic reserved(input logic [4:0] dest);
        reserved = dest != 0 && ((issued.instr.valid && issued.rd == dest) ||
            (issued2.instr.valid && issued2.rd == dest) ||
            (burst.instr.valid && burst.rd == dest) || (burst2.instr.valid && burst2.rd == dest));
    endfunction
    wire collision = SERIAL_WAW && reserved(decoded.rd);
    wire collision2 = SERIAL_WAW && (reserved(decoded2.rd) ||
        (decoded.rd != 0 && decoded.rd == decoded2.rd));

    // Extract the least significant set bit. This independently selects
    // the youngest writer even when several in-flight tags match.
    function automatic logic chosen(input logic [5:0] hit, winner);
        chosen = winner == (hit & (6'd0 - hit));
    endfunction
    assign lookup = hit_a == writers(decoded.rs1) && hit_b == writers(decoded.rs2) &&
        hit_c == writers(decoded2.rs1) && hit_d == writers(decoded2.rs2) &&
        waw == collision && waw2 == collision2;
    assign select_ok = chosen(hit_a, winner_a) && chosen(hit_b, winner_b) &&
                       chosen(hit_c, winner_c) && chosen(hit_d, winner_d);
