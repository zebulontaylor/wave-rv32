// Expose the estimated TT macro pins to OpenSTA. The timing screen
// measures the fanout, launch logic and both return paths separately.
(* blackbox *)
module rv32_pair_pins (
    input wire [64:0] tx,
    output wire [31:0] q,
    output wire select_second,
    output wire fast
);
endmodule

module rv32_surf_pair (
    input wire clk,
    input wire [31:0] first_a, first_b, second_a, second_b,
    input wire first_sub, second_sub,
    output wire [31:0] first_q, second_q
);
    wire [64:0] first = {first_sub, first_b, first_a};
    wire [64:0] second = {second_sub, second_b, second_a};
    wire [64:0] tx;
    wire [31:0] q;
    wire fast, select_second;
    rv32_pair_pins region (.tx, .q, .select_second, .fast);

    // Enable the new word before dropping the old one. Keep both
    // select trees driven by the same rising transition.
    wire old_root, new_root;
    wire [7:0] old_enable, new_enable;
    sky130_fd_sc_hd__buf_4 old_driver (.A(select_second), .X(old_root));
    sky130_fd_sc_hd__inv_2 new_driver (.A(select_second), .Y(new_root));
    for (genvar j = 0; j < 8; j++) begin : control
        sky130_fd_sc_hd__inv_2 old_leaf (.A(old_root), .Y(old_enable[j]));
        sky130_fd_sc_hd__inv_2 new_leaf (.A(new_root), .Y(new_enable[j]));
    end
    for (genvar i = 0; i < 65; i++) begin : drive
        wire a_n, b_n, mux;
        sky130_fd_sc_hd__nand2_1 a (.A(first[i]), .B(old_enable[i%8]), .Y(a_n));
        sky130_fd_sc_hd__nand2_1 b (.A(second[i]), .B(new_enable[i%8]), .Y(b_n));
        sky130_fd_sc_hd__nand2_2 combine (.A(a_n), .B(b_n), .Y(mux));
        sky130_fd_sc_hd__buf_12 driver (.A(mux), .X(tx[i]));
    end
    for (genvar i = 0; i < 32; i++) begin : receive
        sky130_fd_sc_hd__dfxtp_1 save (.CLK(fast), .D(q[i]), .Q(first_q[i]));
        sky130_fd_sc_hd__buf_2 isolate (.A(q[i]), .X(second_q[i]));
    end
endmodule
