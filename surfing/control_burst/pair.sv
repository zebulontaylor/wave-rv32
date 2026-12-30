`timescale 1ps/1fs

module rv32_surf_pair (
    input wire clk,
    input wire [31:0] first_a, first_b, second_a, second_b,
    input wire first_sub, second_sub,
    output wire [31:0] first_q, second_q
);
    localparam integer PERIOD_PS = 6200;
`ifdef RV32_TIMED_BURST
    // A single rising CPU edge starts two operational launches and three
    // drain clocks. Keeping the second operand on the bus avoids another
    // select transition while either receiver is being sampled.
    bit pulse, select_second;
    time previous = 0;
    always @(posedge clk) begin
        if (previous != 0 && $time - previous != PERIOD_PS)
            $fatal(1, "wrong CPU period");
        previous = $time;
        for (integer i = 0; i < 5; i++) begin
            pulse <= #(1550 + i * 760) 1'b1;
            pulse <= #(1930 + i * 760) 1'b0;
        end
        select_second <= #1570 1'b1;
        select_second <= #5729 1'b0;
    end
    always @(negedge clk) if (previous != 0 && $time - previous != 380)
        $fatal(1, "wrong CPU high time");

    wire [64:0] first = {first_sub, first_b, first_a};
    wire [64:0] second = {second_sub, second_b, second_a};
    wire [64:0] tx;
    assign #480 tx = select_second ? second : first;
    rv32_burst_graph graph (
        .clk(pulse), .reset(1'b0), .launch(1'b1), .sub(tx[64]),
        .a(tx[31:0]), .b(tx[63:32]), .valid(), .result(second_q)
    );

    // The fifth fast edge saves the first result just before the
    // macro's registered output changes to the second result.
    logic [31:0] saved;
    always @(posedge pulse) saved <= #360 second_q;
    assign first_q = saved;

    integer bursts = 0, paired = 0;
    logic [64:0] probe;
    bit sample;
    always @(posedge clk) begin
        for (integer i = 0; i < 5; i++) begin
            sample <= #(1295 + i * 760) 1'b1;
            sample <= #(1296 + i * 760) 1'b0;
        end
    end
    always @(posedge sample) probe <= tx;
    always @(posedge pulse) begin
        if (tx !== probe || $isunknown(tx))
            $fatal(1, "unstable or unknown control operands");
    end

    // The fitted model observes the entire TX and level 8 buses
    // 596 ps after launch. On launch 1, level 8 carries launch 0.
    always @(posedge graph.inspect) begin
        if (graph.phase == 1) begin
            bursts++;
            if (graph.t[64:0] !== first || graph.f[64:0] !== ~first)
                $fatal(1, "incorrect first launch operands");
        end else if (graph.phase == 2) begin
            if (graph.t[64:0] !== second || graph.f[64:0] !== ~second ||
                (graph.t[678:590] ^ graph.f[678:590]) !== '1)
                $fatal(1, "second launch lacks overlap with the first");
            paired++;
            if (paired <= 8 || $test$plusargs("burst_trace"))
                $display("SURF_PAIR edge_ps=%0d sample_ps=%0d first=%h second=%h",
                         previous, $time, first, second);
        end
    end
    always @(posedge clk) if (bursts > 0) begin
        if (paired != bursts || first_q !== (first_sub ? first_a - first_b : first_a + first_b) ||
            second_q !== (second_sub ? second_a - second_b : second_a + second_b))
            $fatal(1, "burst results differ from requested pair");
    end
    final $display("SURF_PAIRS bursts=%0d overlap=%0d", bursts, paired);
`else
    // Cycle contract for controller proofs and the untimed regression.
    assign first_q = first_sub ? first_a - first_b : first_a + first_b;
    assign second_q = second_sub ? second_a - second_b : second_a + second_b;
`endif
endmodule
