    // Each register holds one reservation bit per in-flight writer.
    // Decode allocates bits 0 and 1 for the next EX. The older pairs
    // advance to burst and MEM even during stalls and redirects.
    logic [5:0] scoreboard [0:31];
    wire link_fault = (ex.op == JAL || ex.op == JALR) && target[1];
    wire [5:0] live_slots = {!fault, !fault2, 2'b11, !link_fault, 1'b1};
    assign scoreboard[0] = 0;
    for (genvar r = 1; r < 32; r++) begin : owners
        wire [5:0] active = scoreboard[r] & live_slots;
        always_ff @(posedge clk) begin
            if (reset) scoreboard[r] <= 0;
            else scoreboard[r] <= {active[3:0],
                                    take && !redirect && decoded.rd == r,
                                    take2 && !redirect && decoded2.rd == r};
        end
    end

    // A retiring writer releases its name on the same edge that a
    // replacement can issue. The optional interlock checks EX and burst.
    wire [5:0] reserved = live_slots & 6'b001111;
    wire waw = SERIAL_WAW != 0 && decoded.rd != 0 && |(scoreboard[id.insn[11:7]] & reserved);
    wire waw2 = SERIAL_WAW != 0 && decoded2.rd != 0 && (|(scoreboard[id2.insn[11:7]] & reserved) ||
                                     (decoded.rd != 0 && decoded.rd == decoded2.rd));
