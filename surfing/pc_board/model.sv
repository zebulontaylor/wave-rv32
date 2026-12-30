`timescale 1ps/1fs

// Nominal timing source for simulation. No windows are derived inside the core.
module rv32_pc_board #(parameter bit SERVICE = 0) (
    input wire clk, reset, stall, imem_valid, dmem_ready,
    input wire [31:0] imem_rdata, dmem_rdata,
    output wire [31:0] imem_addr, dmem_addr, dmem_wdata,
    output wire dmem_read, dmem_write, mem_valid, mem_store,
    output wire issue, done, accepted,
    output wire [30:0] busy,
    output wire [1:0] occupied,
    output wire commit_valid, commit_fault, redirect,
    output wire [31:0] commit_pc, commit_insn,
    output wire [4:0] commit_rd,
    output wire [31:0] commit_data
);
    logic ack = 0, drop = 0, offer = 0, send = 0;
    logic receive = 0, decide = 0, return_word = 0, write_window = 0;
    localparam integer PERIOD = SERVICE ? 6350 : 5000;
    time previous = 0;
    always @(posedge clk) begin
        if (previous != 0 && $time - previous != PERIOD)
            $fatal(1, "expected %0d ps slot", PERIOD);
        previous = $time;
        ack <= #(SERVICE ? 100 : 80) 1;
        ack <= #(SERVICE ? 550 : 240) 0;
        drop <= #(SERVICE ? 700 : 300) 1;
        drop <= #(SERVICE ? 1150 : 420) 0;
        offer <= #(SERVICE ? 2850 : 500) 1;
        offer <= #(SERVICE ? 3300 : 700) 0;
        send <= #(SERVICE ? 3500 : 850) 1;
        send <= #(SERVICE ? 4900 : 2250) 0;
        receive <= #(SERVICE ? 3700 : 2400) 1;
        receive <= #(SERVICE ? 4150 : 2750) 0;
        decide <= #(SERVICE ? 4300 : 2940) 1;
        decide <= #(SERVICE ? 4750 : 3150) 0;
        return_word <= #(SERVICE ? 4900 : 3300) 1;
        return_word <= #(SERVICE ? 6300 : 4700) 0;
        write_window <= #(SERVICE ? 5800 : 4250) 1;
        write_window <= #(SERVICE ? 6250 : 4670) 0;
    end

    rv32_pc_board_core core (.*);
endmodule
