`timescale 1ps/1fs

// The local windows in CONTRACT.md reserve a receiver before every launch.
// Only the fetch PC observes clk. The primary graph spans two issue slots.
module rv32_pc_board_core (
    input wire clk, reset,
    input wire ack, drop, offer, send, receive, decide, return_word, write_window,
    input wire stall, imem_valid, dmem_ready,
    input wire [31:0] imem_rdata, dmem_rdata,
    output wire [31:0] imem_addr, dmem_addr, dmem_wdata,
    output wire dmem_read, dmem_write, mem_valid, mem_store,
    output wire issue, done,
    output logic accepted,
    output logic [30:0] busy,
    output logic [1:0] occupied,
    output wire commit_valid, commit_fault, redirect,
    output wire [31:0] commit_pc, commit_insn,
    output wire [4:0] commit_rd,
    output logic [31:0] commit_data
);
    logic [29:0] pc;
    wire [991:0] regs;
    logic [61:0] tag0, tag1;
    logic [133:0] effects0, effects1;
    logic [1:0] completed;
    logic head, next_head, armed, launch_slot, pending, pending_slot;

    // Reserve a possible write even for illegal function fields. Faults
    // release the original reservation although their architectural rd is 0.
    function automatic [4:0] dest(input [31:0] word);
        case (word[6:0])
            7'h33, 7'h13, 7'h03, 7'h67, 7'h6f, 7'h37, 7'h17: dest = word[11:7];
            default: dest = 0;
        endcase
    endfunction
    function automatic serial(input [6:0] op);
        case (op)
            7'h03, 7'h23, 7'h63, 7'h67, 7'h6f: serial = 1;
            default: serial = 0;
        endcase
    endfunction

    wire [6:0] opcode = imem_rdata[6:0];
    wire reads_two = opcode == 7'h33 || opcode == 7'h23 || opcode == 7'h63;
    wire reads_one = reads_two || opcode == 7'h13 || opcode == 7'h03 || opcode == 7'h67;
    wire [31:0] hazards = {busy, 1'b0};
    wire raw = (reads_one && hazards[imem_rdata[19:15]]) ||
               (reads_two && hazards[imem_rdata[24:20]]);
    wire waw = hazards[dest(imem_rdata)];
    wire blocked = (occupied[0] && serial(tag0[6:0])) ||
                   (occupied[1] && serial(tag1[6:0]));
    wire take_offer = imem_valid && !stall && !(&occupied) && !blocked && !raw && !waw;
    wire target = occupied[head] ? !head : head;
    always_latch begin
        if (reset) begin
            armed <= 0;
            launch_slot <= 0;
        end else if (offer) begin
            armed <= take_offer;
            launch_slot <= target;
        end
    end
    always_latch if (offer && !reset && take_offer && !target) tag0 <= {pc, imem_rdata};
    always_latch if (offer && !reset && take_offer &&  target) tag1 <= {pc, imem_rdata};

    // Snapshot the last transmitter's slot before accepting another offer.
    // A bubble has no receiver, including the first return after reset.
    always_latch begin
        if (reset) begin
            pending <= 0;
            pending_slot <= 0;
        end else if (ack) begin
            pending <= armed;
            pending_slot <= launch_slot;
        end
    end
    wire [31:0] insn = launch_slot ? tag1[31:0] : tag0[31:0];
    assign issue = send && armed && !reset;
    wire [133:0] primary_t, primary_f;
    rv32_pc_primary execute (
        .launch(issue), .pc, .regs, .insn, .one(primary_t), .zero(primary_f)
    );

    wire release_head = ack && accepted;
    wire receiving = receive && pending && !reset;
    for (genvar slot = 0; slot < 2; slot++) begin : reservation
        wire release_slot = release_head && head == slot;
        always_latch begin
            if (reset || release_slot) occupied[slot] <= 0;
            else if (issue && launch_slot == slot) occupied[slot] <= 1;
        end
        always_latch begin
            if (reset || release_slot) completed[slot] <= 0;
            else if (receiving && pending_slot == slot) completed[slot] <= 1;
        end
    end
    always_latch if (receiving && !pending_slot) effects0 <= primary_t;
    always_latch if (receiving &&  pending_slot) effects1 <= primary_t;
    wire [4:0] allocate_rd = dest(insn);
    wire [4:0] release_rd = dest(commit_insn);
    for (genvar r = 1; r <= 31; r++) begin : scoreboard
        always_latch begin
            if (reset || (release_head && release_rd == r)) busy[r-1] <= 0;
            else if (issue && allocate_rd == r) busy[r-1] <= 1;
        end
    end

    wire [29:0] next_pc, retired_pc;
    wire [30:0] enables;
    wire load, store, fault, taken;
    assign {retired_pc, commit_insn} = head ? tag1 : tag0;
    assign commit_pc = {retired_pc, 2'b00};
    assign {taken, fault, store, load, commit_rd, dmem_wdata, dmem_addr,
            enables, next_pc} = head ? effects1 : effects0;
    assign done = !reset && completed[head];
    assign mem_valid = done && (store || load);
    assign mem_store = mem_valid && store;

    // The old head must remain selected through its release window. The
    // decision reserves the memory port even if readiness later changes.
    wire grant = done && !stall && (!mem_valid || dmem_ready);
    always_latch begin
        if (reset || drop) accepted <= 0;
        else if (decide) accepted <= grant;
    end
    always_latch begin
        if (reset) next_head <= 0;
        else if (decide) next_head <= head ^ grant;
    end
    always_latch begin
        if (reset) head <= 0;
        else if (drop) head <= next_head;
    end

    wire [31:0] data_t, data_f;
    rv32_pc_return writeback (
        .launch(return_word && accepted && !reset), .load, .result(dmem_addr),
        .response(load ? dmem_rdata : 32'b0), .one(data_t), .zero(data_f)
    );
    wire local_write = write_window && accepted && !reset;
    always_latch if (local_write) commit_data <= data_t;
    rv32_pc_board_rf rf (.reset, .local_write, .enables, .data(data_t), .regs);

    assign commit_valid = accepted && done && !drop;
    assign commit_fault = commit_valid && fault;
    assign redirect = commit_valid && taken;
    assign dmem_read = commit_valid && load;
    assign dmem_write = commit_valid && store;
    assign imem_addr = {pc, 2'b00};
    always_ff @(posedge clk) begin
        if (reset) pc <= 0;
        else if (commit_valid && serial(commit_insn[6:0])) pc <= next_pc;
        else if (armed && !serial(insn[6:0])) pc <= pc + 30'd1;
    end
endmodule

module rv32_pc_board_rf (
    input wire reset, local_write,
    input wire [30:0] enables,
    input wire [31:0] data,
    output logic [991:0] regs
);
    for (genvar i = 0; i < 31; i++) begin : row
        wire open_row = local_write && enables[i];
        always_latch begin
            if (reset) regs[32*i +: 32] <= 0;
            else if (open_row) regs[32*i +: 32] <= data;
        end
    end
endmodule
