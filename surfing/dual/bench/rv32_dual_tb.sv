`timescale 1ps/1fs

module rv32_dual_tb;
    logic clk = 0;
    wire [3:0] done;
`ifdef RV32_BUSY
    rv32_dual_trial #(.MODE(5)) busy (.clk, .done(done[1]));
    rv32_dual_trial #(.MODE(6)) raw  (.clk, .done(done[3]));
`elsif RV32_SCOREBOARD
    rv32_dual_trial #(.MODE(3)) scoreboard (.clk, .done(done[1]));
    rv32_dual_trial #(.MODE(4)) serial_waw (.clk, .done(done[3]));
`else
    rv32_dual_trial #(.MODE(1)) single (.clk, .done(done[1]));
    assign done[3] = 1'b1;
`endif
    rv32_dual_trial #(.MODE(0)) reference (.clk, .done(done[0]));
    rv32_dual_trial #(.MODE(2)) dual      (.clk, .done(done[2]));
`ifdef RV32_SHORT_BURST
    localparam integer PERIOD_PS = 5200;
`elsif RV32_EARLY_BURST
    localparam integer PERIOD_PS = 5500;
`else
    localparam integer PERIOD_PS = 6200;
`endif
    always begin
        #(PERIOD_PS-380) clk <= 1;
        #380  clk <= 0;
    end
    initial begin
        wait (&done);
        $display("PASS rv32_dual_tb traces complete");
        $finish;
    end
endmodule

module rv32_dual_trial #(parameter integer MODE = 2) (input logic clk, output bit done);
    logic reset = 1;
    wire [31:0] imem_addr, imem_rdata, imem_rdata2, dmem_addr, dmem_rdata, dmem_wdata;
    wire dmem_read, dmem_write, stall, redirect, issue, issue2, surf_launch, surf_launch2;
    wire [2:0] pair_reason;
    wire commit_valid, commit_valid2, commit_fault, commit_fault2;
    wire [31:0] commit_pc, commit_pc2, commit_insn, commit_insn2, commit_data, commit_data2;
    wire [4:0] commit_rd, commit_rd2;
    wire [31:0] pc, pc2, insn, insn2;
    wire [5:0] forward_a, forward_b, forward_a2, forward_b2;
    logic [31:0] rom [0:16383], ram [0:255];
    int fd, trace, words, commits, n;
    string name;

    if (MODE == 0) begin : core
        rv32_core dut (.*);
        assign issue = !reset && dut.ex.instr.valid;
        assign {pc, insn} = {dut.ex.instr.pc, dut.ex.instr.insn};
        assign {issue2, commit_valid2, surf_launch, surf_launch2, pair_reason} = '0;
        assign {forward_a, forward_b} = '0;
    end else begin : core
`ifdef RV32_BUSY
        if (MODE == 5) begin : cpu
            rv32_surf_busy dut (.*);
            always @(posedge clk) if (n > 0 && !reset)
                $fdisplay(trace, "%0d B %h", n, dut.waiting);
        end else if (MODE == 6) begin : cpu
            rv32_surf_raw dut (.*);
        end else
`elsif RV32_SCOREBOARD
        if (MODE >= 3) begin : cpu
            rv32_surf_scoreboard #(.SERIAL_WAW(MODE == 4 ? 1 : 0)) dut (.*);
            wire [191:0] writers;
            for (genvar r = 0; r < 32; r++) begin : watch
                assign writers[6*r +: 6] = dut.scoreboard[r] & dut.live_slots;
            end
            always @(posedge clk) if (n > 0 && !reset)
                $fdisplay(trace, "%0d B %h", n, writers);
        end else
`endif
        if (MODE < 3) begin : cpu
            rv32_surf_dual #(.DUAL(MODE == 2 ? 1 : 0)) dut (.*);
        end
        assign {pc, insn} = {cpu.dut.ex.instr.pc, cpu.dut.ex.instr.insn};
        assign {pc2, insn2} = {cpu.dut.ex2.instr.pc, cpu.dut.ex2.instr.insn};
        assign {forward_a, forward_b} = {cpu.dut.lane[0].src_a.select_q, cpu.dut.lane[0].src_b.select_q};
        assign {forward_a2, forward_b2} = {cpu.dut.lane[1].src_a.select_q, cpu.dut.lane[1].src_b.select_q};

        // Sample both banks just before the processor captures their results.
        logic active, active2;
        always @(posedge clk) begin
            active <= surf_launch;
            active2 <= surf_launch2;
            if (n > 0 && !reset && active)
                $fdisplay(trace, "%0d A0 %b %h %h %h", n, cpu.dut.first_sub, cpu.dut.first_a,
                          cpu.dut.first_b, cpu.dut.first_q);
            if (n > 0 && !reset && active2)
                $fdisplay(trace, "%0d A1 %b %h %h %h", n, cpu.dut.second_sub, cpu.dut.second_a,
                          cpu.dut.second_b, cpu.dut.second_q);
        end
`ifdef RV32_TIMED_BURST
        // Only pairs of real arithmetic instructions count. The macro also
        // clocks idle slots and repeats the last payload on three drain pulses.
        wire [64:0] tx = cpu.dut.arithmetic.graph.t[64:0];
        wire tx_complete = &(tx ^ cpu.dut.arithmetic.graph.f[64:0]);
        wire rx_active = |(cpu.dut.arithmetic.graph.sum_t | cpu.dut.arithmetic.graph.sum_f);
        time edge_ps, tx1_ps, tx2_ps, rx1_ps, tail_ps, sample_ps;
        logic [64:0] tx2, old_bus, new_bus;
        // Sample the complete selector bus 1 ps before and after its
        // modeled 480 ps delay, including equal bits and drain slots.
        always @(posedge cpu.dut.arithmetic.select_second) begin
            #479 old_bus = cpu.dut.arithmetic.tx;
            #2 new_bus = cpu.dut.arithmetic.tx;
            if (old_bus !== cpu.dut.arithmetic.first || new_bus !== cpu.dut.arithmetic.second)
                $fatal(1, "%m wrong operands at selector handoff");
        end
        logic [88:0] older;
        always @(posedge tx_complete) begin
            if (cpu.dut.arithmetic.graph.phase == 1) tx1_ps = $time;
            if (cpu.dut.arithmetic.graph.phase == 2) tx2_ps = $time;
        end
        always @(posedge rx_active) if (cpu.dut.arithmetic.graph.phase == 3) rx1_ps = $time;
        always @(negedge rx_active) if (cpu.dut.arithmetic.graph.phase == 3) tail_ps = $time;
        always @(posedge cpu.dut.arithmetic.graph.inspect) if (cpu.dut.arithmetic.graph.phase == 2) begin
            sample_ps = $time;
            tx2 = tx;
            older = cpu.dut.arithmetic.graph.t[678:590];
        end
        always @(posedge clk) begin
            if (n > 0 && !reset && active && active2)
                $fdisplay(trace, "%0d P %h %h %h %h %h %h %h %h %h %h", n, edge_ps, tx1_ps, tx2_ps,
                          sample_ps, rx1_ps, tail_ps, older, tx2, old_bus, new_bus);
            edge_ps = $time;
        end
`endif
    end

    // A faulting sentinel cannot pair with the last instruction.
    assign imem_rdata = imem_addr < 4*words ? rom[imem_addr[15:2]] : '1;
    assign imem_rdata2 = imem_addr+4 < 4*words ? rom[imem_addr[15:2]+1] : '1;
    assign dmem_rdata = dmem_addr < 1024 ? ram[dmem_addr[9:2]] : 'x;
    always @(posedge clk) if (dmem_write) ram[dmem_addr[9:2]] <= dmem_wdata;

    // Interrupt a producer and its dependent store before the first WB.
    // The following test must restart at PC 0 without either old tag.
    task automatic interrupt_store;
        words = 2;
        rom[0] = 32'h00100093; // addi x1,x0,1
        rom[1] = 32'h00102023; // sw x1,0(x0)
        reset = 0;
        repeat (2) @(negedge clk);
        @(posedge clk);
        if ({issue, issue2, surf_launch, surf_launch2} !== (MODE >= 2 ? 4'b1111 : 4'b1010))
            $fatal(1, "%m missing launches before reset");
        @(negedge clk);
        if (MODE == 1) begin
            @(posedge clk);
            if (!surf_launch || pc != 4) $fatal(1, "%m store did not issue");
            @(negedge clk);
        end
        // Reset while the store occupies MEM.
        @(negedge clk);
        reset = 1;
        @(posedge clk);
        if ({issue, issue2, surf_launch, surf_launch2, dmem_read, dmem_write, redirect} !== '0)
            $fatal(1, "%m side effect during reset");
        @(negedge clk);
    endtask

    task automatic run_program;
        int retired;
        bit redirected;
        retired = 0;
        redirected = 0;
        reset = 0;
        $fdisplay(trace, "program %s", name);
        for (n = 1; n <= commits*8+16; n++) begin
            @(posedge clk);
            if ($isunknown({stall, redirect, imem_addr, issue, issue2, pair_reason, surf_launch,
                            surf_launch2, commit_valid, commit_valid2, dmem_read, dmem_write}) ||
                (dmem_read && dmem_write) || (commit_valid2 && !commit_valid) ||
                (issue2 && !issue) || (surf_launch && !issue) || (surf_launch2 && !issue2))
                $fatal(1, "%m bad control at %s %0d", name, n);
            if (redirected) $fdisplay(trace, "%0d T %h", n, imem_addr);
            redirected = redirect;
            if (redirect) $fdisplay(trace, "%0d R", n);
            if (stall) $fdisplay(trace, "%0d S", n);
            if (issue && pc < 4*words)
                $fdisplay(trace, "%0d I0 %h %h %b %h %h %h", n, pc, insn, surf_launch,
                          forward_a, forward_b, pair_reason);
            if (issue2)
                $fdisplay(trace, "%0d I1 %h %h %b %h %h", n, pc2, insn2, surf_launch2,
                          forward_a2, forward_b2);
            if (dmem_read || dmem_write)
                $fdisplay(trace, "%0d M %b %h %h", n, dmem_write, dmem_addr,
                          dmem_write ? dmem_wdata : dmem_rdata);
            if (commit_valid) begin
                $fdisplay(trace, "%0d W0 %h %h %b %h %h", n, commit_pc, commit_insn,
                          commit_fault, commit_rd, commit_rd == 0 ? 32'b0 : commit_data);
                retired++;
            end
            if (commit_valid2) begin
                $fdisplay(trace, "%0d W1 %h %h %b %h %h", n, commit_pc2, commit_insn2,
                          commit_fault2, commit_rd2, commit_rd2 == 0 ? 32'b0 : commit_data2);
                retired++;
            end
            if (retired == commits) begin
                @(negedge clk);
                reset = 1;
                @(negedge clk);
                return;
            end
            // Concurrent bank and scoreboard probes still need this
            // cycle number until every rising-edge process has run.
            @(negedge clk);
        end
        $fatal(1, "%m timeout at %s after %0d instructions", name, retired);
    endtask

    initial begin
        int count;
`ifdef RV32_BUSY
        fd = $fopen("../rv32_surf/scoreboard.hex", "r");
`elsif RV32_SCOREBOARD
        fd = $fopen("../rv32_surf/scoreboard.hex", "r");
`else
        fd = $fopen("../rv32_surf/dual.hex", "r");
`endif
        case (MODE)
            0: trace = $fopen("reference.log", "w");
            1: trace = $fopen("single.log", "w");
            2: trace = $fopen("dual.log", "w");
            3: trace = $fopen("scoreboard.log", "w");
            4: trace = $fopen("serial.log", "w");
            5: trace = $fopen("busy.log", "w");
            6: trace = $fopen("raw.log", "w");
        endcase
        if (fd == 0 || trace == 0 || $fscanf(fd, "%d", count) != 1 || count < 1)
            $fatal(1, "%m missing program or trace");
        // The X-to-zero initialization can itself trigger negedge.
        // Count one complete rising-edge reset in every process.
        @(posedge clk);
        @(negedge clk);
        if (MODE != 0) interrupt_store();
        repeat (count) begin
            if ($fscanf(fd, "%s %d %d", name, words, commits) != 3 ||
                words <= 0 || words > 16384 || commits <= 0)
                $fatal(1, "%m invalid header");
            for (int i = 0; i < words; i++)
                if ($fscanf(fd, "%h", rom[i]) != 1) $fatal(1, "%m truncated image");
            for (int i = 0; i < 256; i++) ram[i] = (32'h9e3779b9 * (i+1)) ^ 32'h55aaff00;
            run_program();
        end
        $fclose(fd);
        $fclose(trace);
        done = 1;
    end
endmodule
