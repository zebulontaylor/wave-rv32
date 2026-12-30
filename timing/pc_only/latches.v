// Preserve level-sensitive semantics during cell mapping.
module \$_DLATCH_P_ (input D, E, output Q);
    sky130_fd_sc_hd__dlxtp_1 _TECHMAP_REPLACE_ (.GATE(E), .D(D), .Q(Q));
endmodule
module \$_DLATCH_N_ (input D, E, output Q);
    sky130_fd_sc_hd__dlxtn_1 _TECHMAP_REPLACE_ (.GATE_N(E), .D(D), .Q(Q));
endmodule
module \$_DLATCH_PP0_ (input D, E, R, output Q);
    sky130_fd_sc_hd__dlrtp_1 _TECHMAP_REPLACE_ (.GATE(E), .RESET_B(~R), .D(D), .Q(Q));
endmodule
module \$_DLATCH_PN0_ (input D, E, R, output Q);
    sky130_fd_sc_hd__dlrtp_1 _TECHMAP_REPLACE_ (.GATE(E), .RESET_B(R), .D(D), .Q(Q));
endmodule
