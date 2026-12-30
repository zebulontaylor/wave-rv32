`timescale 1ps/1fs

module rv32_surf_state_tb;
    logic clk = 0, reset = 1;
    wire [31:0] imem_addr, imem_rdata, dmem_addr, dmem_rdata, dmem_wdata;
    wire dmem_read, dmem_write, commit_valid, commit_fault, stall, redirect;
    wire [31:0] commit_pc, commit_insn, commit_data;
    wire [4:0] commit_rd;
    logic [31:0] rom [0:16383], ram [0:255];
    int fd, log_fd, words, commits;
    string name;

    rv32_state_cut dut (.*);
    always #20000 clk <= !clk;
    assign imem_rdata = imem_addr < 4*words ? rom[imem_addr[15:2]] : 32'h00000037;
    assign dmem_rdata = dmem_addr < 1024 ? ram[dmem_addr[9:2]] : 'x;
    always @(posedge clk) if (dmem_write) ram[dmem_addr[9:2]] <= dmem_wdata;

    task automatic cancel_store;
        words = 2;
        rom[0] = 32'h02a00093; // addi x1,x0,42
        rom[1] = 32'h00102023; // sw x1,0(x0)
        ram[0] = '1;
        reset = 0;
        @(posedge clk);
        if ({commit_valid, commit_rd, commit_data} !== {1'b1, 5'd1, 32'd42})
            $fatal(1, "bad write before reset");
        @(negedge clk);
        // Interrupt after the memory receivers have updated, before retirement.
        #19500 reset = 1;
        @(posedge clk);
        if ({commit_valid, redirect, dmem_read, dmem_write} !== '0)
            $fatal(1, "side effect during reset");
        @(negedge clk);
        if (ram[0] !== '1 || imem_addr !== 0 || dut.regs !== '0)
            $fatal(1, "reset missed a store or architectural state");
    endtask

    task automatic run_program;
        bit redirected;
        redirected = 0;
        reset = 0;
        $fdisplay(log_fd, "program %s", name);
        for (int n = 1; n <= commits; n++) begin
            @(posedge clk);
            if ($isunknown({redirect, imem_addr, dmem_read, dmem_write, commit_pc, commit_insn,
                            commit_fault, commit_rd}) || {commit_valid, stall} !== 2'b10 ||
                (dmem_read && dmem_write) ||
                (commit_rd != 0 && $isunknown(commit_data)) ||
                commit_pc != imem_addr || commit_insn != imem_rdata)
                $fatal(1, "bad retirement in %s at %0d", name, n);
            if (redirected) $fdisplay(log_fd, "%0d T %h", n, imem_addr);
            redirected = redirect;
            if (redirect) $fdisplay(log_fd, "%0d R", n);
            if (dmem_read || dmem_write)
                $fdisplay(log_fd, "%0d M %h %b %h %h", n, commit_pc, dmem_write, dmem_addr,
                          dmem_write ? dmem_wdata : dmem_rdata);
            $fdisplay(log_fd, "%0d W %h %h %b %h %h", n, commit_pc, commit_insn, commit_fault,
                      commit_rd, commit_rd == 0 ? 32'b0 : commit_data);
        end
        @(negedge clk);
        reset = 1;
        @(negedge clk);
    endtask

    initial begin
        int count;
        fd = $fopen("../rv32_surf/control.hex", "r");
        log_fd = $fopen("state.log", "w");
        if (!fd || !log_fd || $fscanf(fd, "%d", count) != 1 || count < 1)
            $fatal(1, "missing program or trace");
        repeat (2) @(negedge clk);
        cancel_store();
        repeat (count) begin
            if ($fscanf(fd, "%s %d %d", name, words, commits) != 3 ||
                words <= 0 || words > 16384 || commits <= 0)
                $fatal(1, "invalid header");
            for (int i = 0; i < words; i++)
                if ($fscanf(fd, "%h", rom[i]) != 1) $fatal(1, "truncated image");
            for (int i = 0; i < 256; i++) ram[i] = (32'h9e3779b9 * (i+1)) ^ 32'h55aaff00;
            run_program();
        end
        $fclose(fd);
        $fclose(log_fd);
        $display("PASS rv32_surf_state_tb traces complete");
        $finish;
    end
endmodule
