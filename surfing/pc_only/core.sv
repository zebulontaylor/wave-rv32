`timescale 1ps/1fs

// The caller supplies the local fast windows described in CONTRACT.md.
// Only the PC samples clk. Each window is a transparent latch interval
// or a transmitter pulse, never an edge-triggered state update.
module rv32_pc_only_core (
    input wire clk, reset,
    input wire ack, drop, offer, send, receive, decide, return_word, write_window,
    input wire stall, imem_valid, dmem_ready,
    input wire [31:0] imem_rdata, dmem_rdata,
    output wire [31:0] imem_addr, dmem_addr, dmem_wdata,
    output wire dmem_read, dmem_write, mem_valid, mem_store,
    output wire issue,
    output logic done, accepted,
    output wire commit_valid, commit_fault, redirect,
    output wire [31:0] commit_pc, commit_insn,
    output wire [4:0] commit_rd,
    output logic [31:0] commit_data
);
    logic [29:0] pc;
    wire [29:0] next_pc;
    logic [31:0] insn;
    logic armed;
    wire [991:0] regs;
    wire [30:0] enables;
    wire load, store, fault, taken;

    // Freeze the offer before the transmitters open. While done is set
    // no changing instruction input can replace the outstanding request.
    wire take_offer = !done && !stall && imem_valid;
    always_latch begin
        if (reset || drop) armed <= 0;
        else if (offer) armed <= take_offer;
    end
    always_latch if (offer && take_offer && !reset) insn <= imem_rdata;
    assign issue = send && armed && !reset;
    wire [133:0] primary_t, primary_f;
    rv32_pc_primary execute (
        .launch(issue), .pc, .regs, .insn, .one(primary_t), .zero(primary_f)
    );

    // A successful retirement clears completion before the grant drops.
    // A stalled slot leaves the captured effects and done unchanged.
    logic [133:0] effects;
    wire receiving = receive && armed && !reset;
    always_latch if (receiving) effects <= primary_t;
    always_latch begin
        if (reset || (ack && accepted)) done <= 0;
        else if (receiving) done <= 1;
    end
    assign {taken, fault, store, load, commit_rd, dmem_wdata, dmem_addr,
            enables, next_pc} = effects;
    assign mem_valid = !reset && done && (store || load);
    assign mem_store = mem_valid && store;

    // Readiness reserves the port through the PC edge. Late backpressure
    // cannot cancel a write after the selected RF row has opened.
    always_latch begin
        if (reset || drop) accepted <= 0;
        else if (decide) accepted <= done && !stall && (!mem_valid || dmem_ready);
    end
    wire [31:0] data_t, data_f;
    rv32_pc_return writeback (
        .launch(return_word && accepted && !reset), .load, .result(dmem_addr),
        .response(load ? dmem_rdata : 32'b0), .one(data_t), .zero(data_f)
    );
    wire local_write = write_window && accepted;
    always_latch if (local_write && !reset) commit_data <= data_t;
    rv32_pc_rf rf (.reset, .local_write, .enables, .data(commit_data), .regs);

    assign commit_valid = !reset && accepted && done;
    assign commit_pc = imem_addr;
    assign commit_insn = insn;
    assign commit_fault = commit_valid && fault;
    assign redirect = commit_valid && taken;
    assign dmem_read = commit_valid && load;
    assign dmem_write = commit_valid && store;
    assign imem_addr = {pc, 2'b00};
    always_ff @(posedge clk) begin
        if (reset) pc <= 0;
        else if (commit_valid) pc <= next_pc;
    end
endmodule

module rv32_pc_rf (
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
