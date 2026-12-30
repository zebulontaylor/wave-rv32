// One application of each transparent latch's actual enable and data logic.
// The global PC flops sample only when rising is high.
module phase (
    input wire [`STATE_WIDTH-1:0] phase_q,
    input wire reset,
    input wire [3:0] window,
    input wire stall, imem_valid, dmem_ready,
    input wire [31:0] imem_rdata, dmem_rdata,
    input wire [133:0] primary_port_one, primary_port_zero,
    input wire [31:0] wb_port_one, wb_port_zero,
    output wire [`STATE_WIDTH-1:0] following,
    output wire [30:0] rf_open,
    output wire [31:0] imem_addr, dmem_addr, dmem_wdata, commit_pc, commit_insn, commit_data,
    output wire dmem_read, dmem_write, commit_valid, commit_fault, redirect,
    output wire [4:0] commit_rd,
    output wire issue, done, mem_valid, mem_store, accepted,
    output wire [29:0] primary_port_pc,
    output wire [991:0] primary_port_regs,
    output wire [31:0] primary_port_insn,
    output wire primary_port_launch, wb_port_launch, wb_port_load,
    output wire [31:0] wb_port_result, wb_port_response
);
    wire clk = 0;
    wire ack = window == 1;
    wire drop = window == 2;
    wire offer = window == 3;
`ifdef PC_BOARD
    // The longer schedule receives the previous pulse and grants the head
    // while the next transmitter is open.
    wire [30:0] busy;
    wire [1:0] occupied;
    wire send = window == 4 || window == 11 || window == 12;
    wire receive = window == 5 || window == 11;
    wire decide = window == 6 || window == 12;
    wire return_word = window == 7 || window == 8 || window == 9;
    wire write_window = window == 8;
`else
    wire send = window == 4;
    wire receive = window == 5;
    wire decide = window == 6;
    wire return_word = window == 7 || window == 8;
    wire write_window = window == 8 || window == 9;
`endif
    wire rising = window == 10;
    wire [`STATE_WIDTH-1:0] phase_d;
    `include "phase.svh"
`ifdef PC_BOARD
    rv32_pc_board_core dut (.*);
`else
    rv32_pc_only_core dut (.*);
`endif
endmodule
