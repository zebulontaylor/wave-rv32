`timescale 1ps/1fs

module rv32_pc_only_tb;
    logic clk = 0, reset = 1, stall = 1, imem_valid = 0, dmem_ready = 0;
    logic [31:0] imem_rdata, dmem_rdata;
    wire [31:0] imem_addr, dmem_addr, dmem_wdata, commit_pc, commit_insn, commit_data;
    wire dmem_read, dmem_write, commit_valid, commit_fault, redirect;
    wire issue, done, accepted, mem_valid, mem_store;
    wire [4:0] commit_rd;
    logic [31:0] rom [0:16383], ram [0:255];
    logic [991:0] shadow;
    int fd, trace, words, slots, reset_ps, n;
    bit active;
    logic [4:0] pulses;
    string name;

`ifdef RV32_PC_TT
    localparam int RECEIVE = 11500, WRITE_AT = 31800;
    localparam int INPUT_AT = 2900, POISON_AT = 4801, LATE_CHANGE = 31201;
    localparam int RESPONSE_AT = 30500, RESPONSE_END = 32800;
    localparam string IMAGE = "../rv32_surf/pc_tt.hex";
`else
    localparam int RECEIVE = 11700, WRITE_AT = 32100;
    localparam int INPUT_AT = 3000, POISON_AT = 4201, LATE_CHANGE = 30701;
    localparam int RESPONSE_AT = 30900, RESPONSE_END = 32400;
    localparam string IMAGE = "../rv32_surf/pc.hex";
`endif

    rv32_pc_only dut (.*);
    always #20000 clk <= !clk;

    // Count transitions, including those before a reset cancels a reservation.
    task automatic pulse(input int i, input int phase);
        if (!active || reset || $time % 40000 != (phase + 20000) % 40000 || pulses[i])
            $fatal(1, "%s slot %0d duplicate or mistimed pulse %0d at %0t", name, n, i, $time);
        pulses[i] = 1;
    endtask
    always @(posedge issue) pulse(4, 5000);
    always @(posedge done) pulse(3, RECEIVE);
    always @(posedge accepted) pulse(2, 30000);
    always @(posedge dut.core.writeback.launch) pulse(1, 31000);
    always @(posedge dut.core.local_write) pulse(0, WRITE_AT);
    always @(imem_addr)
        if (active && $time % 40000 != 20000)
            $fatal(1, "%s PC changed between rising edges", name);
    always @(dut.core.regs)
        if (active && !reset && !dut.core.local_write)
            $fatal(1, "%s RF changed outside local pulse", name);

    task automatic reset_state;
        if ({issue, done, accepted, mem_valid, mem_store, dmem_read, dmem_write, redirect,
             commit_valid, dut.core.regs} !== '0)
            $fatal(1, "%s reset did not clear completion, RF and strobes", name);
    endtask

    // Start 1 ps after a rising edge and finish 1 ps after the next.
    task automatic step;
        int valid, blocked, hold, ready, stall_at, ready_at;
        bit interrupt;
        logic [31:0] pc, a, data, response, wb_pc, wb_op, value;
        logic [4:0] rd;
        logic pending, memory, wr, fault, taken, retire, transfer;
        if ($fscanf(fd, "%d%d%d%d%d%d", valid, blocked, hold, ready, stall_at, ready_at) != 6)
            $fatal(1, "truncated stimulus");
        interrupt = n == slots && reset_ps != 0;
        pc = imem_addr;
        if ($isunknown(pc) || pc >= 4*words || pc[1:0] != 0)
            $fatal(1, "%s slot %0d invalid fetch %h", name, n, pc);
        pulses = 0;
        active = 1;
        if (n == 1) reset <= #2799 0;
        if (interrupt) reset <= #(reset_ps-1) 1;
        imem_rdata <= #2999 (valid ? rom[pc[15:2]] : 'x);
        imem_valid <= #(INPUT_AT-1) valid[0];
        stall <= #(INPUT_AT-1) blocked[0];
        dmem_ready <= #(INPUT_AT-1) !ready;
        imem_rdata <= #(POISON_AT-1) 'x;
        imem_valid <= #(POISON_AT-1) !valid;
        stall <= #(stall_at-1) hold[0];
        dmem_ready <= #(ready_at-1) ready[0];
        // Reverse both controls 1 ps after the required hold interval.
        stall <= #(LATE_CHANGE-1) !hold;
        dmem_ready <= #(LATE_CHANGE-1) !ready;
        #2999;
        if (accepted !== 0 || issue !== 0 || (n == 1 && {done, dut.core.regs} !== '0))
            $fatal(1, "%s stale state at first offer or grant did not drop", name);
        #10000;
        if ($isunknown({done, issue, mem_valid, mem_store, accepted, commit_valid, redirect,
                        dmem_read, dmem_write}) ||
            {issue, accepted, commit_valid, redirect, dmem_read, dmem_write} !== '0 ||
            (!done && mem_valid) || (!mem_valid && mem_store))
            $fatal(1, "%s slot %0d unexpected strobes before grant", name, n);
        pending = done;
        memory = mem_valid;
        wr = mem_store;
        a = dmem_addr;
        data = dmem_wdata;
        if (memory && ($isunknown(a) || a >= 1024 || a[1:0] != 0 || (wr && $isunknown(data))))
            $fatal(1, "invalid pending request");
        // The RAM is allowed to respond before the reservation is final.
        response = memory && !wr ? ram[a[9:2]] : 'x;
        dmem_rdata <= #(RESPONSE_AT-13000) response;
        dmem_rdata <= #(RESPONSE_END+1-13000) 'x;
        #17750;
        if (!reset && (done !== pending || mem_valid !== memory ||
                (memory && (dmem_addr !== a || mem_store !== wr || (wr && dmem_wdata !== data)))))
            $fatal(1, "%s completion changed before return", name);
        #(WRITE_AT-1-30750);
        if (!reset && dut.core.regs !== shadow) $fatal(1, "early RF change");
        #(33001-WRITE_AT);
        if (!reset && accepted) begin
            if ($isunknown(commit_rd) || (commit_rd != 0 && $isunknown(commit_data)))
                $fatal(1, "%s unknown return", name);
            if (commit_rd != 0) shadow[(commit_rd-1)*32 +: 32] = commit_data;
        end
        if (!reset && dut.core.regs !== shadow) $fatal(1, "%s local RF capture", name);
        @(posedge clk);
        if (interrupt) reset_state();
        if ($isunknown({issue, done, accepted, commit_valid, dmem_read, dmem_write, redirect}) ||
            issue || commit_valid !== accepted || (accepted && !done) ||
            dmem_write !== (accepted && memory && wr) || dmem_read !== (accepted && memory && !wr) ||
            (redirect && !accepted) || (!reset && (done !== pending || dut.core.regs !== shadow)) ||
            imem_addr !== pc)
            $fatal(1, "%s slot %0d unstable completion or unreserved side effect", name, n);
        transfer = dmem_write || dmem_read;
        if (transfer && (dmem_addr !== a || (dmem_write && dmem_wdata !== data)))
            $fatal(1, "memory changed before transfer");
        if (dmem_write) ram[a[9:2]] = dmem_wdata;
        retire = commit_valid;
        wb_pc = commit_pc;
        wb_op = commit_insn;
        rd = commit_rd;
        value = rd == 0 ? 32'b0 : commit_data;
        fault = commit_fault;
        taken = redirect;
        #1;
        $fdisplay(trace, "%0d S %h %b %b %h", n, pc, pulses, pending, imem_addr);
        if (memory) $fdisplay(trace, "%0d H %b %h %h", n, wr, a, wr ? data : 32'b0);
        if (transfer) $fdisplay(trace, "%0d M %b %h %h", n, wr, a, wr ? data : response);
        if (retire) $fdisplay(trace, "%0d W %h %h %b %h %h %b", n, wb_pc, wb_op, fault, rd, value, taken);
        if (interrupt) $fdisplay(trace, "%0d X %0d", n, reset_ps);
    endtask

    initial begin
        int count;
        fd = $fopen(IMAGE, "r");
        trace = $fopen("pc.log", "w");
        if (!fd || !trace || $fscanf(fd, "%d", count) != 1 || count < 1)
            $fatal(1, "missing stimulus or trace");
        repeat (2) @(posedge clk);
        #1;
        repeat (count) begin
            if ($fscanf(fd, "%s%d%d%d", name, words, slots, reset_ps) != 4 ||
                words <= 0 || words > 16384 || slots <= 0) $fatal(1, "invalid header");
            for (int i = 0; i < words; i++)
                if ($fscanf(fd, "%h", rom[i]) != 1) $fatal(1, "truncated ROM");
            for (int i = 0; i < 256; i++) ram[i] = (32'h9e3779b9 * (i+1)) ^ 32'h55aaff00;
            reset_state();
            shadow = 0;
            if (imem_addr !== 0) $fatal(1, "reset missed PC");
            $fdisplay(trace, "program %s", name);
            for (n = 1; n <= slots; n++) step();
            active = 0;
            reset = 1;
            @(posedge clk);
            #1;
        end
        reset_state();
        $fclose(fd);
        $fclose(trace);
        $display("PASS rv32_pc_only_tb traces complete");
        $finish;
    end
endmodule
