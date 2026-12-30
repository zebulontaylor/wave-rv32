// The two combinational pulse networks use separate timing checks. Only
// these pins cross the boundary. Neither macro receives the global clock.
(* blackbox *) module rv32_pc_primary(
    input wire launch, input wire [29:0] pc,
    input wire [991:0] regs, input wire [31:0] insn,
    output wire [133:0] one, zero
);
endmodule
(* blackbox *) module rv32_pc_return(
    input wire launch, load, input wire [31:0] result, response,
    output wire [31:0] one, zero
);
endmodule

// Replace the inferred RF latch bank with explicit reset pins. Reset has
// priority over the row strobe. No data multiplexer closes a feedback loop.
module rv32_pc_rf(
    input wire reset, local_write,
    input wire [30:0] enables,
    input wire [31:0] data,
    output wire [991:0] regs
);
    wire write_root;
    wire [31:0] column;
    wire [3:0] resets;
    sky130_fd_sc_hd__buf_8 write_driver (.A(local_write), .X(write_root));
    for (genvar i = 0; i < 4; i++) begin : reset_group
        (* keep *) sky130_fd_sc_hd__buf_16 driver (.A(reset), .X(resets[i]));
    end
    for (genvar b = 0; b < 32; b++) begin : data_column
        sky130_fd_sc_hd__buf_8 driver (.A(data[b]), .X(column[b]));
    end
    for (genvar r = 0; r < 31; r++) begin : row
        wire select, gate, clear_n;
        (* keep *) sky130_fd_sc_hd__inv_8 clear (.A(resets[r/8]), .Y(clear_n));
        sky130_fd_sc_hd__and2_1 decode (.A(write_root), .B(enables[r]), .X(select));
        sky130_fd_sc_hd__buf_8 drive (.A(select), .X(gate));
        for (genvar b = 0; b < 32; b++) begin : word
            sky130_fd_sc_hd__dlrtp_1 latch_cell (
                .GATE(gate), .RESET_B(clear_n), .D(column[b]), .Q(regs[32*r+b])
            );
        end
    end
endmodule
