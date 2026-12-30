`timescale 1ps/1fs

// Nominal phase source for simulation. Hardware must supply nonoverlapping
// control windows and a matched return pulse at the local receive latches.
module rv32_pc_only (
    input wire clk, reset, stall, imem_valid, dmem_ready,
    input wire [31:0] imem_rdata, dmem_rdata,
    output wire [31:0] imem_addr, dmem_addr, dmem_wdata,
    output wire dmem_read, dmem_write, mem_valid, mem_store,
    output wire issue, done, accepted,
    output wire commit_valid, commit_fault, redirect,
    output wire [31:0] commit_pc, commit_insn,
    output wire [4:0] commit_rd,
    output wire [31:0] commit_data
);
    logic ack = 0, drop = 0, offer = 0, send = 0;
    logic receive = 0, decide = 0, return_word = 0, write_window = 0;
    time previous = 0;
    always @(posedge clk) begin
        if (previous != 0 && $time - previous != 40000)
            $fatal(1, "expected 40 ns slot");
        previous = $time;
        ack <= #1000 1;
        ack <= #1700 0;
        drop <= #2000 1;
        drop <= #2700 0;
        offer <= #3500 1;
        offer <= #4200 0;
        send <= #5000 1;
        send <= #6400 0;
        receive <= #11700 1;
        receive <= #12400 0;
        decide <= #30000 1;
        decide <= #30700 0;
        return_word <= #31000 1;
        return_word <= #32400 0;
        write_window <= #32100 1;
        write_window <= #32800 0;
    end

    rv32_pc_only_core core (.*);
endmodule
