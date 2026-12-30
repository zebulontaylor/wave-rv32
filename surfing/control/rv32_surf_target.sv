`timescale 1ps/1fs

// The controller selects PC or forwarded rs1 and sign-extends the offset.
// Keep all 32 bits here so JALR can clear bit zero after the addition.
module rv32_surf_target (
    input wire clk, reset, launch,
    input wire [31:0] base, offset,
    output wire valid,
    output wire [31:0] result
);
    rv32_surf_exec #(.LATENCY(1)) adder (
        .clk, .reset, .launch, .sub(1'b0),
        .a(base), .b(offset), .valid, .result
    );

`ifdef RV32_TIMED_CONTROL
    // Probe the actual TX bank and the last full arithmetic level of
    // this instance, even when a scalar operation launches alongside it.
    logic [64:0] requested;
    logic issued;
    integer requests = 0;
    time issue_ps, tx_ps;
    always @(posedge clk) begin
        requested <= {1'b0, offset, base};
        issued <= !reset && launch;
        issue_ps <= $time;
        if (!reset && launch) requests <= requests+1;
    end
    always @(posedge adder.inspect) if (issued) begin
        if (adder.t[64:0] !== requested || adder.f[64:0] !== ~requested)
            $fatal(1, "target launch rails differ from requested operands");
        tx_ps = $time;
    end
    always @(posedge adder.observe[15]) if (issued) begin
        if ((adder.sum_t ^ adder.sum_f) !== '1 || !(issue_ps < tx_ps && tx_ps < $time))
            $fatal(1, "missing target pulse");
        if (requests <= 8 || $test$plusargs("target_trace"))
            $display("SURF_TARGET issue=%0d edge_ps=%0d tx_ps=%0d sample_ps=%0d base=%h offset=%h sum=%h",
                     requests, issue_ps, tx_ps, $time, requested[31:0], requested[63:32], adder.sum_t);
    end
`endif
endmodule
