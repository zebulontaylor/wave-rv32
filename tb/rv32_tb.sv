`timescale 1ns/1ps

module rv32_tb;
    logic clk = 0;
    always #5 clk <= !clk;

    logic [31:0] data, pipe_result, wave_result;
    logic [4:0] shamt;
    logic shifts_done = 0;
    sll_pipe pipe_dut (.clk, .data, .shamt, .result(pipe_result));
    sll_wave wave_dut (.clk, .data, .shamt, .result(wave_result));

    initial begin : shift_stream
        logic [31:0] expected [0:63];
        // Alternate small and large shifts, then drain both pipelines.
        for (int i = 0; i < 66; i++) begin
            data = 32'h9687_a53d ^ (32'h2759_bd15 * i);
            shamt = i[0] ? ~i[5:1] : i[5:1];
            if (i < 64) expected[i] = data << shamt;
            @(negedge clk);
            if (i >= 1 && i <= 64 && wave_result !== expected[i-1])
                $fatal(1, "sll_wave RTL mismatch on launch %0d", i-1);
            if (i >= 2 && pipe_result !== expected[i-2])
                $fatal(1, "sll_pipe mismatch on launch %0d", i-2);
        end
        shifts_done = 1;
    end

    logic ref_done, pipe_done;
    rv32_run reference (.clk, .done(ref_done));
    rv32_run #(.PIPELINED_SLL(1)) trial (.clk, .done(pipe_done));

    initial begin
        wait (ref_done && pipe_done && shifts_done);
        if (reference.retired != trial.retired || reference.requests != trial.requests)
            $fatal(1, "Trace lengths differ");
        for (int i = 0; i < reference.retired; i++)
            if (reference.wb_trace[i] !== trial.wb_trace[i])
                $fatal(1, "Retirement mismatch at index %0d", i);
        for (int i = 0; i < reference.requests; i++)
            if (reference.mem_trace[i] !== trial.mem_trace[i])
                $fatal(1, "Memory mismatch at index %0d", i);
        $display("PASS rv32_tb commits=%0d requests=%0d shifts=64", reference.retired, reference.requests);
        $finish;
    end
endmodule

module rv32_run #(parameter bit PIPELINED_SLL = 0) (input logic clk, output bit done);
    logic reset = 1;
    int trace_fd, retired, requests;
    logic [101:0] wb_trace [0:99];
    logic [96:0] mem_trace [0:15];
    logic [31:0] imem_addr, imem_rdata, dmem_addr, dmem_rdata, dmem_wdata;
    logic dmem_read, dmem_write, commit_valid, commit_fault, stall, redirect;
    logic [31:0] commit_pc, commit_insn, commit_data;
    logic [4:0] commit_rd;
    rv32_core #(.PIPELINED_SLL(PIPELINED_SLL)) dut (.*);

    logic [31:0] rom [0:63], expected_data [0:63];
    logic [4:0] expected_rd [0:63];
    logic [31:0] ram [0:2];

    assign imem_rdata = imem_addr < 256 ? rom[imem_addr[7:2]] : 32'h00000013;
    assign dmem_rdata = dmem_addr < 12 ? ram[dmem_addr[3:2]] : 'x;
    always @(posedge clk) if (dmem_write) ram[dmem_addr[3:2]] <= dmem_wdata;

    task automatic put(input int pc, input logic [31:0] word,
                       input logic [4:0] rd, input logic [31:0] data);
        rom[pc / 4] = word;
        expected_rd[pc / 4] = rd;
        expected_data[pc / 4] = data;
    endtask

    task automatic original_program;
        // Byte PC, instruction, expected destination and expected value.
        put(  0, 32'h00300093,  1,            3);  // addi x1, x0, 3
        put(  4, 32'h00208093,  1,            5);  // addi x1, x1, 2
        put(  8, 32'h00108133,  2,           10);  // add x2, x1, x1
        put( 12, 32'h001111b3,  3,          320);  // sll x3, x2, x1
        put( 16, 32'h00219213,  4,         1280);  // slli x4, x3, 2
        put( 20, 32'h01000293,  5,           16);  // addi x5, x0, 16
        put( 24, 32'hfe42a823,  0,            0);  // sw x4, -16(x5)
        put( 28, 32'hff02a303,  6,         1280);  // lw x6, -16(x5)
        put( 32, 32'h001303b3,  7,         1285);  // add x7, x6, x1
        put( 36, 32'hfe72aa23,  0,            0);  // sw x7, -12(x5)
        put( 40, 32'h00402403,  8,         1285);  // lw x8, 4(x0)
        put( 44, 32'h00802423,  0,            0);  // sw x8, 8(x0)
        put( 48, 32'h00802483,  9,         1285);  // lw x9, 8(x0)
        put( 52, 32'h00748663,  0,            0);  // beq x9, x7, taken
        put( 56, 32'h00002423,  0,            0);  // sw x0, 8(x0)
        put( 60, 32'h00000493,  9,            0);  // addi x9, x0, 0
        put( 64, 32'h0a749a63,  0,            0);  // bne x9, x7, bad
        put( 68, 32'h00300513, 10,            3);  // addi x10, x0, 3
        put( 72, 32'hfff50513, 10,            2);  // addi x10, x10, -1
        put( 76, 32'hfe051ee3,  0,            0);  // bne x10, x0, loop
        put( 80, 32'h00100013,  0,            0);  // addi x0, x0, 1
        put( 84, 32'h00a005b3, 11,            0);  // add x11, x0, x10
        put( 88, 32'h00c0066f, 12,           92);  // jal x12, subroutine
        put( 92, 32'hfa460693, 13,            0);  // addi x13, x12, -92
        put( 96, 32'h00c0006f,  0,            0);  // jal x0, more
        put(100, 32'h00160767, 14,          104);  // jalr x14, 1(x12)
        put(104, 32'h00002023,  0,            0);  // sw x0, 0(x0)
        put(108, 32'h40e587b3, 15,         -104);  // sub x15, x11, x14
        put(112, 32'h0017a833, 16,            1);  // slt x16, x15, x1
        put(116, 32'h0017b8b3, 17,            0);  // sltu x17, x15, x1
        put(120, 32'h01c7d913, 18,           15);  // srli x18, x15, 28
        put(124, 32'h4047d993, 19,           -7);  // srai x19, x15, 4
        put(128, 32'h0129ca33, 20,          -10);  // xor x20, x19, x18
        put(132, 32'h00fa7a93, 21,            6);  // andi x21, x20, 15
        put(136, 32'h010aeb13, 22,           22);  // ori x22, x21, 16
        put(140, 32'h12345bb7, 23, 32'h12345000);  // lui x23, 0x12345
        put(144, 32'h00001c17, 24,         4240);  // auipc x24, 1
        put(148, 32'h00002c83, 25,         1280);  // lw x25, 0(x0)
        put(152, 32'h01900d13, 26,           25);  // addi x26, x0, 25
        put(156, 32'h00402003,  0,            0);  // lw x0, 4(x0)
        put(160, 32'h00000db3, 27,            0);  // add x27, x0, x0
        put(164, 32'h00002123,  0,            0);  // sw x0, 2(x0)
        put(168, 32'h00302e03,  0,            0);  // lw x28, 3(x0)
        put(172, 32'hffffffff,  0,            0);  // .word 0xffffffff
        put(176, 32'h01ac8eb3, 29,         1305);  // add x29, x25, x26
        put(180, 32'h0007c463,  0,            0);  // blt x15, x0, signed
        put(184, 32'h00002023,  0,            0);  // sw x0, 0(x0)
        put(188, 32'h00f05463,  0,            0);  // bge x0, x15, unsigned
        put(192, 32'h00002023,  0,            0);  // sw x0, 0(x0)
        put(196, 32'h00f06463,  0,            0);  // bltu x0, x15, ge
        put(200, 32'h00002023,  0,            0);  // sw x0, 0(x0)
        put(204, 32'h0007f463,  0,            0);  // bgeu x15, x0, finish
        put(208, 32'h00002023,  0,            0);  // sw x0, 0(x0)
        put(212, 32'h00e7cf33, 30,          -16);  // xor x30, x15, x14
        put(216, 32'h001f5f33, 30, 32'h07ffffff);  // srl x30, x30, x1
        put(220, 32'h4017df33, 30,           -4);  // sra x30, x15, x1
        put(224, 32'h007f7f33, 30,         1284);  // and x30, x30, x7
        put(228, 32'h001f6f33, 30,         1285);  // or x30, x30, x1
        put(232, 32'hffff4f13, 30,        -1286);  // xori x30, x30, -1
        put(236, 32'hffff2f13, 30,            1);  // slti x30, x30, -1
        put(240, 32'hffff3f93, 31,            1);  // sltiu x31, x30, -1
        put(244, 32'h00000013,  0,            0);  // bad: nop
        put(248, 32'h00000013,  0,            0);  // nop
        put(252, 32'h0000006f,  0,            0);  // jal x0, 0
    endtask

    task automatic shift_program;
        put( 0, 32'h00300093,  1,     3);  // addi x1,x0,3
        put( 4, 32'h00109113,  2,     6);  // slli x2,x1,1
        put( 8, 32'h01f09193,  3, 32'h80000000); // slli x3,x1,31
        put(12, 32'h00009213,  4,     3);  // slli x4,x1,0
        put(16, 32'h004112b3,  5,    48);  // sll x5,x2,x4
        put(20, 32'h00502023,  0,     0);  // sw x5,0(x0)
        put(24, 32'h00002303,  6,    48);  // lw x6,0(x0)
        put(28, 32'h00131393,  7,    96);  // slli x7,x6,1
        put(32, 32'h00209393,  7,    12);  // slli x7,x1,2
        put(36, 32'h00039663,  0,     0);  // bne x7,x0,+12
        put(40, 32'h00309413,  8,    24);  // squashed slli
        put(44, 32'h00102023,  0,     0);  // squashed sw
        put(48, 32'h00809013,  0,     0);  // slli x0,x1,8
        put(52, 32'h000094b3,  9,     3);  // sll x9,x1,x0
        put(56, 32'h00c0006f,  0,     0);  // jal x0,+12
        put(60, 32'h00002023,  0,     0);  // squashed sw
        put(64, 32'h00001493,  9,     0);  // squashed slli
        put(68, 32'h00002503, 10,    48);  // lw x10,0(x0)
        put(72, 32'h00a485b3, 11,    51);  // add x11,x9,x10
        put(76, 32'h00259613, 12,   204);  // slli x12,x11,2
        put(80, 32'h00160693, 13,   205);  // addi x13,x12,1
        put(84, 32'h00100713, 14,     1);  // addi x14,x0,1
        for (int pc = 88; pc < 256; pc += 4) put(pc, 32'h00000013, 0, 0);
    endtask

    task automatic check_access(input logic write, input int addr, input int value);
        if (dmem_write !== write || dmem_read !== !write || dmem_addr !== addr ||
            (write && dmem_wdata !== value))
            $fatal(1, "Unexpected memory request read=%b write=%b addr=%h data=%h",
                   dmem_read, dmem_write, dmem_addr, dmem_wdata);
    endtask

    task automatic run_program(input bit stress);
        int transactions, stalls, redirects, commits, next_pc;
        int launches, pairs, flushed;
        logic [2:0] pending;
        logic expect_fault;
        launches = 0;
        pairs = 0;
        flushed = 0;
        pending = 0;
        transactions = 0;
        stalls = 0;
        redirects = 0;
        commits = 0;
        next_pc = 0;
        @(negedge clk);
        reset = 0;
        $fdisplay(trace_fd, "program=%s", stress ? "shifts" : "original");
        // Sample the request in MEM and the older instruction in WB before
        // nonblocking assignments advance the pipeline on this edge.
        for (int cycle = 1; cycle <= 100; cycle++) begin
            @(posedge clk);
            if ($isunknown({dmem_read, dmem_write, stall, redirect, commit_valid}))
                $fatal(1, "Unknown control at cycle %0d", cycle);
            if (stall) stalls++;
            if (redirect) begin
                redirects++;
                flushed += 1 + int'(dut.id.valid);
            end
            if (dut.shift_wb !== pending[2] || (dut.shift_wb && !commit_valid))
                $fatal(1, "Shift WB tag mismatch at cycle %0d", cycle);
            if (dut.shift_launch) begin
                launches++;
                if (pending[0]) pairs++;
            end
            pending = {pending[1:0], dut.shift_launch};
            if (dmem_write || dmem_read) begin
                mem_trace[requests] = {dut.mem.instr.pc, dmem_write, dmem_addr,
                                       dmem_write ? dmem_wdata : dmem_rdata};
                requests++;
                $fdisplay(trace_fd, "%0d MEM pc=%0d write=%b addr=%h data=%h",
                          cycle, dut.mem.instr.pc, dmem_write, dmem_addr, dmem_write ? dmem_wdata : dmem_rdata);
                if (stress) case (transactions)
                    0: check_access(1, 0, 48);
                    1, 2: check_access(0, 0, 0);
                    default: $fatal(1, "Extra memory access to %h", dmem_addr);
                endcase
                else case (transactions)
                    0: check_access(1, 0, 1280);
                    1: check_access(0, 0, 0);
                    2: check_access(1, 4, 1285);
                    3: check_access(0, 4, 0);
                    4: check_access(1, 8, 1285);
                    5: check_access(0, 8, 0);
                    6: check_access(0, 0, 0);
                    7: check_access(0, 4, 0);
                    default: $fatal(1, "Extra memory access to %h", dmem_addr);
                endcase
                transactions++;
            end
            if (commit_valid) begin
                expect_fault = next_pc == 164 || next_pc == 168 || next_pc == 172;
                if (commit_pc !== next_pc || commit_insn !== rom[next_pc / 4] ||
                    commit_fault !== expect_fault || commit_rd !== expected_rd[next_pc / 4] ||
                    (commit_rd != 0 && commit_data !== expected_data[next_pc / 4]))
                    $fatal(1, "Expected PC %0d rd=%0d data=%h fault=%b, got PC %h insn=%h rd=%0d data=%h fault=%b",
                           next_pc, expected_rd[next_pc / 4], expected_data[next_pc / 4], expect_fault,
                           commit_pc, commit_insn, commit_rd, commit_data, commit_fault);
                wb_trace[retired] = {commit_pc, commit_insn, commit_fault, commit_rd,
                                     commit_rd == 0 ? 32'b0 : commit_data};
                retired++;
                $fdisplay(trace_fd, "%0d WB pc=%0d insn=%h fault=%b rd=%0d data=%h",
                          cycle, commit_pc, commit_insn, commit_fault, commit_rd, commit_rd == 0 ? 0 : commit_data);
                commits++;
                if (next_pc == (stress ? 84 : 240)) begin
                    $display("program=%s pipe=%b commits=%0d requests=%0d stalls=%0d redirects=%0d flushed=%0d cycles=%0d launches=%0d consecutive_pairs=%0d",
                             stress ? "shifts" : "original", PIPELINED_SLL, commits, transactions, stalls,
                             redirects, flushed, cycle, launches, pairs);
                    if (transactions != (stress ? 3 : 8) || commits != (stress ? 18 : 58) ||
                        redirects != (stress ? 2 : 10) || flushed != 2 * redirects ||
                        stalls != (stress ? 2 : 3) + (PIPELINED_SLL ? (stress ? 9 : 3) : 0) ||
                        cycle != commits + 4 + stalls + flushed || pending !== 0 ||
                        launches != (PIPELINED_SLL ? (stress ? 9 : 2) : 0) ||
                        pairs != (PIPELINED_SLL && stress ? 4 : 0))
                        $fatal(1, "Unexpected program totals");
                    @(negedge clk);
                    reset = 1;
                    return;
                end
                if (stress) next_pc += (next_pc == 36 || next_pc == 56) ? 12 : 4;
                else case (next_pc)
                    52: next_pc = 64;
                    76: begin
                        next_pc = expected_data[72 / 4] == 0 ? 80 : 72;
                        expected_data[72 / 4]--;
                    end
                    88: next_pc = 100;
                    100: next_pc = 92;
                    96: next_pc = 108;
                    180, 188, 196, 204: next_pc += 8;
                    default: next_pc += 4;
                endcase
            end
        end
        $fatal(1, "Timeout waiting for PC %0d", next_pc);
    endtask

    initial begin
        if (PIPELINED_SLL) trace_fd = $fopen("rv32_pipe.log", "w");
        else trace_fd = $fopen("rv32_reference.log", "w");
        if (trace_fd == 0) $fatal(1, "Cannot open CPU trace");
        original_program();
        @(negedge clk);
        run_program(0);
        shift_program();

        // Reset after launching PC 4 and PC 8. The datapath drains while
        // the next run checks for any stale WB tag or memory request.
        @(negedge clk);
        reset = 0;
        repeat (5) @(negedge clk);
        if (PIPELINED_SLL && !(dut.mem.shift && dut.shift_mid.valid))
            $fatal(1, "Missing in-flight shifts at reset");
        reset = 1;
        run_program(1);
        $fclose(trace_fd);
        done = 1;
    end
endmodule
