`timescale 1ps/1fs

module rv32_surf_tb;
    logic clk = 0;
    logic done_ref;
    rv32_surf_run #(.LATENCY(0)) reference (.clk, .done(done_ref));
`ifdef DOT8
    logic done_1;
    rv32_surf_run #(.LATENCY(1)) trial1 (.clk, .done(done_1));
    always begin
        #5820 clk <= 1;
        #380 clk <= 0;
    end
    wire all_done = done_ref && done_1;
`elsif TIMED_SLOW
    logic done_1;
    rv32_surf_run #(.LATENCY(1)) trial1 (.clk, .done(done_1));
    always begin
        #(trial1.surfing.dut.arithmetic.PERIOD_PS - 380) clk <= 1;
        #380 clk <= 0;
    end
    wire all_done = done_ref && done_1;
`else
    logic done_3;
    rv32_surf_run #(.LATENCY(3)) trial3 (.clk, .done(done_3));

`ifdef TIMED_PULSES
    always #(trial3.surfing.dut.arithmetic.PERIOD_PS / 2.0) clk <= !clk;
    wire all_done = done_ref && done_3;
`else
    always #5000 clk <= !clk;
    logic done_1, done_2, done_5;
    rv32_surf_run #(.LATENCY(1)) trial1 (.clk, .done(done_1));
    rv32_surf_run #(.LATENCY(2)) trial2 (.clk, .done(done_2));
    rv32_surf_run #(.LATENCY(5)) trial5 (.clk, .done(done_5));
    wire graph_done = done_ref && done_1 && done_2 && done_3 && done_5;
`ifdef COMPARE_RETIMED
    logic done_r1, done_r3;
    rv32_surf_run #(.LATENCY(1), .RETIMED(1)) r1 (.clk, .done(done_r1));
    rv32_surf_run #(.LATENCY(3), .RETIMED(1)) r3 (.clk, .done(done_r3));
    wire all_done = graph_done && done_r1 && done_r3;
`else
    wire all_done = graph_done;
`endif
`endif
`endif

    initial begin
        wait (all_done);
        $display("PASS rv32_surf_tb traces complete");
        $finish;
    end
endmodule

module rv32_surf_run #(
    parameter integer LATENCY = 3,
    parameter bit RETIMED = 0
) (input logic clk, output bit done);
    logic reset = 1;
    logic [31:0] imem_addr, imem_rdata, dmem_addr, dmem_rdata, dmem_wdata;
    logic dmem_read, dmem_write, commit_valid, commit_fault, stall, redirect;
    logic [31:0] commit_pc, commit_insn, commit_data;
    logic [4:0] commit_rd;
    wire [31:0] mem_pc;
    int fd, trace_fd, words, commits;
    logic [31:0] rom [0:16383], ram [0:255];
    string name;

    wire issue, launch, sub, returning, wait_a, wait_b;
    wire [31:0] ex_pc, a, b, result;
    wire [LATENCY+1:0] sel_a, sel_b;
`ifdef DOT8
    wire dot_launch, dot_valid;
    wire [31:0] dot_a, dot_b;
    wire [9:0] dot_lo, dot_hi;
`endif

    if (LATENCY == 0) begin : baseline
        rv32_core dut (.*);
        assign mem_pc = dut.mem.instr.pc;
        assign {issue, launch, returning} = 0;
`ifdef DOT8
        assign {dot_launch, dot_valid} = 0;
    end else begin : surfing
        rv32_surf_dot8 dut (.*);
        assign {dot_launch, dot_valid} = {dut.dot_launch, dut.dot_valid};
        assign {dot_a, dot_b} = {dut.a, dut.b};
        assign {dot_lo, dot_hi} = {dut.dot_lo, dut.dot_hi};
`else
    end else if (RETIMED) begin : surfing
        rv32_surf_retimed #(.LATENCY(LATENCY)) dut (.*);
    end else begin : surfing
        rv32_surf_core #(.LATENCY(LATENCY)) dut (.*);
`endif
    end

    if (LATENCY > 0) begin : monitor
        assign mem_pc = surfing.dut.mem.instr.pc;
        assign issue = surfing.dut.issue;
        assign ex_pc = surfing.dut.ex.instr.pc;
        assign {sel_a, sel_b} = {surfing.dut.src_a.select_slot, surfing.dut.src_b.select_slot};
        assign {wait_a, wait_b} = {surfing.dut.wait_a, surfing.dut.wait_b};
        assign {launch, sub} = {surfing.dut.surf_launch, surfing.dut.surf_sub};
        assign {a, b} = {surfing.dut.surf_a, surfing.dut.surf_b};
        assign {returning, result} = {surfing.dut.surf_valid, surfing.dut.surf_result};
    end

    // Filler past the image is LUI x0,0. It generates no arithmetic launches.
    assign imem_rdata = imem_addr < 4*words ? rom[imem_addr[15:2]] : 32'h00000037;
    assign dmem_rdata = dmem_addr < 1024 ? ram[dmem_addr[9:2]] : 'x;
    always @(posedge clk) if (dmem_write) ram[dmem_addr[9:2]] <= dmem_wdata;

    task automatic interrupt_stores;
        // Reset on the edge that would accept the first store. Younger
        // stores must disappear too, including any already in transit.
        words = 16;
        for (int i = 0; i < words; i++) rom[i] = 32'h00002023; // sw x0,0(x0)
        reset = 0;
        repeat (3 + LATENCY) begin
            @(posedge clk);
            if ({commit_valid, dmem_read, dmem_write} !== 3'b000)
                $fatal(1, "%m early side effect");
            @(negedge clk);
        end
`ifdef TIMED_SLOW
        // The slow receiver's local clock and clock-to-Q outlast the high phase.
        #500;
`endif
        if (dmem_write !== 1 || (LATENCY && launch !== 1))
            $fatal(1, "%m no pending stores to cancel");
        reset = 1;
        @(posedge clk);
        if ({dmem_read, dmem_write, launch} !== 3'b000)
            $fatal(1, "%m side effect during reset");
        @(negedge clk);
    endtask

`ifdef DOT8
    task automatic interrupt_dots;
        // Cancel a full burst with a pending WB, a return and a new launch.
        words = 16;
        for (int i = 0; i < words; i++) rom[i] = 32'h0000008b; // dot8 x1,x0,x0
        reset = 0;
        repeat (5) @(negedge clk);
        #500;
        if ({dot_launch, dot_valid, commit_valid} !== 3'b111)
            $fatal(1, "%m expected a full DOT8 pipe before reset");
        reset = 1;
        @(posedge clk);
        if ({dmem_read, dmem_write, launch, dot_launch} !== 4'b000)
            $fatal(1, "%m side effect during DOT8 reset");
        @(negedge clk);
    endtask
`endif

    task automatic run_program;
        int retired;
        bit redirected;
        reset = 0;
        retired = 0;
        redirected = 0;
        $fdisplay(trace_fd, "program %s", name);
        for (int cycle = 1; cycle <= commits*(LATENCY+5)+16; cycle++) begin
            // Sample before NBA updates. Each row is one independently checked event.
            @(posedge clk);
            if ($isunknown({imem_addr, dmem_read, dmem_write, commit_valid, stall, redirect,
                            issue, launch, returning}) || (dmem_read && dmem_write))
                $fatal(1, "%m bad control in %s at cycle %0d", name, cycle);
            if (redirected) $fdisplay(trace_fd, "%0d T %h", cycle, imem_addr);
            redirected = redirect;
            if (redirect) $fdisplay(trace_fd, "%0d R", cycle);
            if (stall) begin
                if (LATENCY == 0) $fdisplay(trace_fd, "%0d S", cycle);
                else $fdisplay(trace_fd, "%0d S %h %b %b", cycle, ex_pc, wait_a, wait_b);
            end
            if (issue && ex_pc < 4*words)
                $fdisplay(trace_fd, "%0d E %h %0h %0h", cycle, ex_pc, sel_a, sel_b);
            if (launch) $fdisplay(trace_fd, "%0d L %h %b %h %h", cycle, ex_pc, sub, a, b);
            if (returning) $fdisplay(trace_fd, "%0d V %h", cycle, result);
`ifdef DOT8
            if ($isunknown({dot_launch, dot_valid}) || (dot_launch && launch) || (dot_valid && returning))
                $fatal(1, "%m invalid DOT8 control at cycle %0d", cycle);
            if (dot_launch) $fdisplay(trace_fd, "%0d D %h %h %h", cycle, ex_pc, dot_a, dot_b);
            if (dot_valid) $fdisplay(trace_fd, "%0d P %h %h", cycle, dot_lo, dot_hi);
`endif
            if (dmem_read || dmem_write)
                $fdisplay(trace_fd, "%0d M %h %b %h %h", cycle, mem_pc, dmem_write,
                          dmem_addr, dmem_write ? dmem_wdata : dmem_rdata);
            if (commit_valid) begin
                $fdisplay(trace_fd, "%0d W %h %h %b %h %h", cycle, commit_pc, commit_insn,
                          commit_fault, commit_rd, commit_rd == 0 ? 32'b0 : commit_data);
                retired++;
                if (retired == commits) begin
                    @(negedge clk);
                    reset = 1;
                    return;
                end
            end
        end
        $fatal(1, "%m timeout in %s after %0d commits", name, retired);
    endtask

    initial begin
        int count;
`ifdef DOT8
        fd = $fopen("../rv32_surf/dot.hex", "r");
`elsif COMPARE_RETIMED
        fd = $fopen("../rv32_surf/extended.hex", "r");
`else
        fd = $fopen("../rv32_surf/programs.hex", "r");
`endif
        if (RETIMED) trace_fd = $fopen($sformatf("rv32_retimed_%0d.log", LATENCY), "w");
        else trace_fd = $fopen($sformatf("rv32_surf_%0d.log", LATENCY), "w");
        if (!fd || !trace_fd || $fscanf(fd, "%d", count) != 1 || count < 1)
            $fatal(1, "%m cannot open programs or trace");
        repeat (2) @(negedge clk);
        interrupt_stores();
`ifdef DOT8
        if (LATENCY) interrupt_dots();
`endif
        repeat (count) begin
            if ($fscanf(fd, "%s %d %d", name, words, commits) != 3 ||
                words <= 0 || words > 16384 || commits <= 0)
                $fatal(1, "%m invalid image header");
            for (int i = 0; i < words; i++)
                if ($fscanf(fd, "%h", rom[i]) != 1) $fatal(1, "%m truncated image");
            for (int i = 0; i < 256; i++) ram[i] = (32'h9e3779b9 * (i+1)) ^ 32'h55aaff00;
            run_program();
            @(negedge clk);
        end
        $fclose(fd);
        $fclose(trace_fd);
        done = 1;
    end
endmodule
