`timescale 1ps/1fs

module rv32_pc_board_tb;
    bit nominal_done, service_done;
    board_trial #(.SERVICE(0)) nominal(.finished(nominal_done));
    board_trial #(.SERVICE(1)) service(.finished(service_done));
    initial begin
        wait (nominal_done && service_done);
        $display("PASS rv32_pc_board_tb traces complete");
        $finish;
    end
endmodule

module board_trial #(parameter bit SERVICE = 0) (output bit finished);
    localparam int PERIOD = SERVICE ? 6350 : 5000;
    localparam int RELEASE_PS = SERVICE ? 1200 : 430;
    localparam int FETCH = SERVICE ? 2500 : 450;
    localparam int POISON = SERVICE ? 3301 : 701;
    localparam int SEND = SERVICE ? 3500 : 850;
    localparam int SAMPLE = SERVICE ? 3520 : 2000;
    localparam int RX = SERVICE ? 3700 : 2400;
    localparam int CAPTURE = SERVICE ? 4200 : 2800;
    localparam int DECIDE = SERVICE ? 4300 : 2940;
    localparam int BOUND = SERVICE ? 4751 : 3151;
    localparam int WB = SERVICE ? 4900 : 3300;
    localparam int WRITE = SERVICE ? 5800 : 4250;

    logic clk = 0, reset = 1, stall = 1, imem_valid = 0, dmem_ready = 0;
    logic [31:0] imem_rdata, dmem_rdata;
    wire [31:0] imem_addr, dmem_addr, dmem_wdata, commit_pc, commit_insn, commit_data;
    wire dmem_read, dmem_write, commit_valid, commit_fault, redirect;
    wire issue, done, accepted, mem_valid, mem_store;
    wire [30:0] busy;
    wire [1:0] occupied;
    wire [4:0] commit_rd;
    logic [31:0] rom [0:16383], ram [0:255];
    logic [991:0] shadow;
    int fd, trace, words, slots, reset_ps, n;
    bit active, previous;
    logic [4:0] pulses;
    string name;

    rv32_pc_board #(.SERVICE(SERVICE)) dut (.*);
    always #(PERIOD/2) clk <= !clk;

    logic ref_reset = 1;
    wire [31:0] fetch, addr, wdata, pc, insn, value;
    wire [4:0] rd;
    wire read_mem, write_mem, retire, fault, blocked, taken;
    wire [31:0] instruction = fetch < 4*words ? rom[fetch[15:2]] : 32'h00000037;
    wire [31:0] response = addr < 1024 ? ram[addr[9:2]] : 'x;
    rv32_core baseline (
        .clk, .reset(ref_reset), .imem_addr(fetch), .imem_rdata(instruction),
        .dmem_addr(addr), .dmem_rdata(response), .dmem_wdata(wdata),
        .dmem_read(read_mem), .dmem_write(write_mem), .commit_valid(retire),
        .commit_pc(pc), .commit_insn(insn), .commit_rd(rd), .commit_data(value),
        .commit_fault(fault), .stall(blocked), .redirect(taken)
    );

    task automatic reference;
        bit redirected;
        redirected = 0;
        ref_reset = 0;
        for (int i = 1; i <= slots; i++) begin
            @(posedge clk);
            if ($isunknown({fetch, read_mem, write_mem, retire, blocked, taken}) ||
                (read_mem && write_mem)) $fatal(1, "invalid reference control");
            if (redirected) $fdisplay(trace, "%0d T %h", i, fetch);
            redirected = taken;
            if (taken) $fdisplay(trace, "%0d R", i);
            if (blocked) $fdisplay(trace, "%0d S", i);
            if (read_mem || write_mem)
                $fdisplay(trace, "%0d M %h %b %h %h", i, baseline.mem.instr.pc,
                          write_mem, addr, write_mem ? wdata : response);
            if (write_mem) ram[addr[9:2]] <= wdata;
            if (retire) $fdisplay(trace, "%0d W %h %h %b %h %h", i, pc, insn,
                                 fault, rd, rd == 0 ? 32'b0 : value);
        end
        #1 ref_reset = 1;
    endtask

    task automatic pulse(input int index, input int phase);
        if (!active || reset || $time % PERIOD != (phase + PERIOD/2) % PERIOD || pulses[index])
            $fatal(1, "%s slot %0d unexpected pulse %0d at %0t", name, n, index, $time);
        pulses[index] = 1;
    endtask
    always @(posedge issue) pulse(4, SEND);
    always @(posedge dut.core.receiving) pulse(3, RX);
    always @(posedge accepted) pulse(2, DECIDE);
    always @(posedge dut.core.writeback.launch) pulse(1, WB);
    always @(posedge dut.core.local_write) pulse(0, WRITE);
    always @(imem_addr)
        if (active && $time % PERIOD != PERIOD/2) $fatal(1, "%s PC changed between edges", name);
    always @(dut.core.regs)
        if (active && !reset && !dut.core.local_write) $fatal(1, "%s RF outside write pulse", name);

    task automatic reset_state;
        if ({issue, done, accepted, mem_valid, mem_store, dmem_read, dmem_write, redirect,
             commit_valid, occupied, busy, dut.core.completed, dut.core.pending, dut.core.regs} !== '0)
            $fatal(1, "%s reset left a reservation or side effect", name);
    endtask

    // Require all bits on both observed levels, plus an idle output receiver.
    // The service case has only reached the new transmitter at this sample.
    task automatic overlap;
        if ((dut.core.primary_t | dut.core.primary_f) !== '0)
            $fatal(1, "%s slot %0d execution already reached RX", name, n);
        if (SERVICE) begin
            if ((dut.core.execute.t56 ^ dut.core.execute.f56) !== '1 ||
                (dut.core.execute.t0 ^ dut.core.execute.f0) !== '1)
                $fatal(1, "%s slot %0d missing TX/level 56 overlap", name, n);
            $fdisplay(trace, "%0d P %h %h", n, dut.core.execute.t56, dut.core.execute.t0);
        end else begin
            if ((dut.core.execute.t50 ^ dut.core.execute.f50) !== '1 ||
                (dut.core.execute.t5 ^ dut.core.execute.f5) !== '1)
                $fatal(1, "%s slot %0d missing levels 5/50 overlap", name, n);
            $fdisplay(trace, "%0d P %h %h", n, dut.core.execute.t50, dut.core.execute.t5);
        end
    endtask

    // Each step spans +1 ps through +1 ps on the next rising edge.
    task automatic step(input int valid, blocked_in, hold, ready);
        bit interrupt;
        logic [31:0] start_pc, a, data, load_data;
        logic pending, memory, wr;
        interrupt = n == slots && reset_ps != 0;
        start_pc = imem_addr;
        if ($isunknown(start_pc) || start_pc > 4*words || start_pc[1:0] != 0 ||
            (valid && start_pc >= 4*words)) $fatal(1, "%s invalid PC %h", name, start_pc);
        pulses = 0;
        active = 1;
        if (n == 1) reset <= #(RELEASE_PS-1) 0;
        if (interrupt) reset <= #(reset_ps-1) 1;
        imem_rdata <= #(FETCH-1) (valid ? rom[start_pc[15:2]] : 'x);
        imem_valid <= #(FETCH-1) valid[0];
        stall <= #(FETCH-1) blocked_in[0];
        dmem_ready <= #(FETCH-1) (SERVICE ? 1'b0 : !ready);
        imem_rdata <= #(POISON-1) 'x;
        imem_valid <= #(POISON-1) !valid;
        stall <= #(DECIDE-51) hold[0];
        dmem_ready <= #(DECIDE-51) ready[0];
        // Changing an input after its latch closes cannot cancel the transfer.
        stall <= #(BOUND-1) !hold;
        dmem_ready <= #(BOUND-1) !ready;
        #(FETCH+9);
        if ({issue, accepted, commit_valid, redirect, dmem_read, dmem_write} !== '0 ||
            dut.core.regs !== shadow || dut.core.pending !== previous)
            $fatal(1, "%s slot %0d stale effect or wrong receiver valid", name, n);
        $fdisplay(trace, "%0d S %h %b %h %h %h %b %b %b", n, start_pc, dut.core.head, occupied,
                  dut.core.completed, busy, dut.core.blocked, valid && dut.core.raw, valid && dut.core.waw);
        #(SEND-FETCH);
        if (issue !== pulses[4]) $fatal(1, "%s slot %0d missing launch", name, n);
        if (issue) $fdisplay(trace, "%0d I %b %h %h", n, dut.core.launch_slot, imem_addr, dut.core.insn);
        #(SAMPLE-SEND-10);
        $fdisplay(trace, "%0d A %h %h", n, occupied, busy);
        if (previous && issue) overlap();
        previous = issue;
        #(CAPTURE-SAMPLE);
        if ($isunknown({done, mem_valid, mem_store}) || (!done && mem_valid) ||
            (!mem_valid && mem_store) ||
            {accepted, commit_valid, redirect, dmem_read, dmem_write} !== '0)
            $fatal(1, "%s slot %0d invalid controls before grant", name, n);
        pending = done;
        memory = mem_valid;
        wr = mem_store;
        a = dmem_addr;
        data = dmem_wdata;
        $fdisplay(trace, "%0d D %h %b", n, dut.core.completed, pending);
        if (memory) begin
            if ($isunknown(a) || a >= 1024 || a[1:0] != 0 || (wr && $isunknown(data)))
                $fatal(1, "%s invalid RAM access", name);
            $fdisplay(trace, "%0d H %b %h %h", n, wr, a, wr ? data : 32'b0);
        end
        #(BOUND-CAPTURE+9);
        load_data = memory && !wr && accepted ? ram[a[9:2]] : 'x;
        dmem_rdata = load_data;
        dmem_rdata <= #(WB+1401-BOUND-9) 'x;
        #(WRITE-BOUND-10);
        if (!reset && dut.core.regs !== shadow) $fatal(1, "%s early RF change", name);
        @(posedge clk);
        if (interrupt) reset_state();
        if ($isunknown({accepted, commit_valid, dmem_write, dmem_read, redirect}) ||
            commit_valid !== accepted || (accepted && !done) || (redirect && !accepted) ||
            dmem_write !== (accepted && memory && wr) || dmem_read !== (accepted && memory && !wr) ||
            imem_addr !== start_pc || (!reset && (done !== pending || mem_valid !== memory ||
            (memory && (mem_store !== wr || dmem_addr !== a || (wr && dmem_wdata !== data))))))
            $fatal(1, "%s slot %0d unstable head, PC or unreserved side effect", name, n);
        if (dmem_read || dmem_write) begin
            $fdisplay(trace, "%0d M %b %h %h", n, dmem_write, dmem_addr, dmem_write ? dmem_wdata : load_data);
            if (dmem_write) ram[a[9:2]] = dmem_wdata;
        end
        if (commit_valid) begin
            if ($isunknown(commit_rd) || (commit_rd != 0 && $isunknown(commit_data)))
                $fatal(1, "%s unknown RF destination or value", name);
            if (commit_rd != 0) shadow[(commit_rd-1)*32 +: 32] = commit_data;
            $fdisplay(trace, "%0d W %h %h %b %h %h %b", n, commit_pc, commit_insn,
                      commit_fault, commit_rd, commit_rd == 0 ? 32'b0 : commit_data, redirect);
        end
        if (!reset && dut.core.regs !== shadow) $fatal(1, "%s slot %0d RF mismatch", name, n);
        if (interrupt) $fdisplay(trace, "%0d X %0h", n, reset_ps);
        #1;
        $fdisplay(trace, "%0d E %h %b %b %b %b %b", n, imem_addr, pulses[4], pulses[3],
                  pulses[2], pulses[1], pulses[0]);
    endtask

    initial begin
        int count, ordinary, service, valid, blocked_in, hold, ready;
        fd = $fopen("../rv32_surf/board.hex", "r");
        if (SERVICE) trace = $fopen("service.log", "w");
        else trace = $fopen("board.log", "w");
        if (!fd || !trace || $fscanf(fd, "%d", count) != 1 || count < 1)
            $fatal(1, "missing PC-only image or trace");
        repeat (2) @(posedge clk);
        #1;
        repeat (count) begin
            if ($fscanf(fd, "%s%d%d%d%d%d", name, ordinary, service, words, slots, reset_ps) != 6 ||
                words <= 0 || words > 16384 || slots <= 0) $fatal(1, "invalid header");
            for (int i = 0; i < words; i++)
                if ($fscanf(fd, "%h", rom[i]) != 1) $fatal(1, "truncated ROM");
            if (SERVICE == service) begin
                for (int i = 0; i < 256; i++) ram[i] = (32'h9e3779b9 * (i+1)) ^ 32'h55aaff00;
                reset_state();
                previous = 0;
                shadow = 0;
                if (imem_addr !== 0) $fatal(1, "reset missed PC");
                $fdisplay(trace, "program %s", name);
                if (ordinary) reference();
            end
            if (!ordinary) begin
                for (n = 1; n <= slots; n++) begin
                    if ($fscanf(fd, "%d%d%d%d", valid, blocked_in, hold, ready) != 4)
                        $fatal(1, "truncated slot");
                    if (SERVICE == service) step(valid, blocked_in, hold, ready);
                end
            end
            if (SERVICE == service) begin
                active = 0;
                // An interrupted slot already includes the rising reset edge.
                if (!reset || ordinary) begin
                    reset = 1;
                    @(posedge clk);
                    #1;
                end
            end
        end
        repeat (2) @(posedge clk);
        reset_state();
        $fclose(fd);
        $fclose(trace);
        finished = 1;
    end
endmodule

