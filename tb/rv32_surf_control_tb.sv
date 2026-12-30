`timescale 1ps/1fs

module rv32_surf_control_tb;
    logic clk = 0;
    wire reference_done, control_done;
    rv32_control_trial #(.CONTROL(0)) reference (.clk, .done(reference_done));
    rv32_control_trial #(.CONTROL(1)) candidate (.clk, .done(control_done));
    always begin
`ifdef RV32_TIMED_CONTROL
        #(candidate.core.dut.arithmetic.PERIOD_PS-380) clk <= 1;
`else
        #5820 clk <= 1;
`endif
        #380 clk <= 0;
    end
    initial begin
        wait (reference_done && control_done);
        $display("PASS rv32_surf_control_tb traces complete");
        $finish;
    end
endmodule

module rv32_control_trial #(parameter bit CONTROL = 1) (input logic clk, output bit done);
    logic reset = 1;
    logic [31:0] imem_addr, imem_rdata, dmem_addr, dmem_rdata, dmem_wdata;
    logic dmem_read, dmem_write, commit_valid, commit_fault, stall, redirect;
    logic [31:0] commit_pc, commit_insn, commit_data;
    logic [4:0] commit_rd;
    logic [31:0] rom [0:16383], ram [0:255];
    int fd, log_fd, words, commits;
    string name;

    if (CONTROL) begin : core
`ifdef RV32_FAST
        rv32_surf_fast dut (.*);
`elsif RV32_OPS
        rv32_surf_ops dut (.*);
`elsif RV32_BURST
        rv32_surf_burst dut (.*);
`else
        rv32_surf_control dut (.*);
`endif
    end else begin : core
        rv32_surf_retimed #(.LATENCY(1)) dut (.*);
    end
    wire [31:0] pc = core.dut.ex.instr.pc;
    wire [31:0] mem_pc = core.dut.mem.instr.pc;
    wire issue = core.dut.issue;
    wire launch = core.dut.surf_launch;
    wire valid = core.dut.surf_valid;
    wire kill, candidate, returned;
    wire [31:0] base, offset, target;
`ifdef RV32_OPS
    wire op_launch, op_return, branch_wait;
    wire [4:0] op;
    wire [31:0] left, right, value;
`endif
    if (CONTROL) begin
        assign {kill,candidate,returned} = {core.dut.kill,core.dut.ctrl_launch,core.dut.ctrl_valid};
        assign {base,offset,target} = {core.dut.ctrl_base,core.dut.ctrl_offset,core.dut.ctrl_result};
`ifdef RV32_OPS
        assign {op_launch,op_return} = {core.dut.logic_launch,core.dut.logic_valid};
        assign branch_wait = core.dut.branch_wait;
        assign {op,left,right,value} = {core.dut.logic_op,core.dut.logic_a,
                                       core.dut.logic_b,core.dut.logic_result};
`elsif RV32_BURST
        logic [31:0] link_pc, next_a, next_b;
        logic check_second, subtract;
        always @(posedge clk) begin
            if (!reset) begin
                if (core.dut.first_a !== (redirect ? link_pc : imem_addr) ||
                    core.dut.first_q !== core.dut.first_a + 32'd4)
                    $fatal(1, "%m invalid fetch/link burst");
                if (check_second &&
                    ({core.dut.second_a,core.dut.second_b,core.dut.second_sub} !== {next_a,next_b,subtract}
                     || core.dut.second_q !== (subtract ? next_a-next_b : next_a+next_b)))
                    $fatal(1, "%m invalid target/data burst");
            end
            check_second <= !reset && (launch || candidate);
            {next_a,next_b} <= candidate ? {base,offset} : {core.dut.surf_a,core.dut.surf_b};
            subtract <= launch && core.dut.surf_sub;
            link_pc <= pc;
        end
`endif
    end else begin
        assign {kill,candidate,returned} = 0;
`ifdef RV32_OPS
        assign {op_launch,op_return,branch_wait} = 0;
`endif
    end
    // Keep the arithmetic and logic graphs idle while draining the final WB.
    assign imem_rdata = imem_addr < 4*words ? rom[imem_addr[15:2]] : 32'hffffffff;
    assign dmem_rdata = dmem_addr < 1024 ? ram[dmem_addr[9:2]] : 'x;
    always @(posedge clk) if (dmem_write) ram[dmem_addr[9:2]] <= dmem_wdata;

    // Cancel an issued JALR between kill and target return.
    task automatic cancel_jump;
        words = 3;
        rom[0] = 32'h00000067; // jalr x0,0(x0)
        rom[1] = 32'h00002023; // sw x0,0(x0)
        rom[2] = 32'h00002023;
        reset = 0;
        repeat (2) @(negedge clk);
        @(posedge clk);
        if ({kill, candidate, redirect} !== 3'b110)
            $fatal(1, "%m missing JALR before reset");
        @(negedge clk);
        reset = 1;
        @(posedge clk);
        if ({redirect, kill, candidate, dmem_read, dmem_write} !== '0)
            $fatal(1, "%m effect during reset");
        @(negedge clk);
    endtask

    task automatic run_program;
        int retired;
        bit redirected;
        retired = 0;
        redirected = 0;
        reset = 0;
        $fdisplay(log_fd, "program %s", name);
        for (int n = 1; n <= commits*8+16; n++) begin
            @(posedge clk);
            if ($isunknown({redirect, kill, candidate, returned, stall, issue, launch, valid,
                            imem_addr, commit_valid, dmem_read, dmem_write}) ||
                (dmem_read && dmem_write)) $fatal(1, "%m bad control at %s %0d", name, n);
            if (redirected) $fdisplay(log_fd, "%0d T %h", n, imem_addr);
            redirected = redirect;
            if (redirect) $fdisplay(log_fd, "%0d R", n);
            if (kill) $fdisplay(log_fd, "%0d K", n);
            if (candidate) $fdisplay(log_fd, "%0d C %h %h", n, base, offset);
            if (returned) $fdisplay(log_fd, "%0d U %h", n, target);
`ifdef RV32_OPS
            if ($isunknown({op_launch,op_return,branch_wait}) ||
                (op_launch && launch) || (op_return && valid))
                $fatal(1, "%m bad logic controls in %s at cycle %0d", name, n);
            if (op_launch) $fdisplay(log_fd, "%0d O %h %h %h %h", n, pc, op, left, right);
            if (op_return) $fdisplay(log_fd, "%0d Q %h", n, value);
            if (branch_wait) $fdisplay(log_fd, "%0d B", n);
`endif
            if (stall) $fdisplay(log_fd, "%0d S %h %b %b", n, pc, core.dut.wait_a, core.dut.wait_b);
            if (issue && pc < 4*words)
                $fdisplay(log_fd, "%0d E %h %0h %0h", n, pc, core.dut.src_a.select_slot,
                          core.dut.src_b.select_slot);
            if (launch) $fdisplay(log_fd, "%0d L %h %b %h %h", n, pc, core.dut.surf_sub,
                                  core.dut.surf_a, core.dut.surf_b);
            if (valid) $fdisplay(log_fd, "%0d V %h", n, core.dut.surf_result);
            if (dmem_read || dmem_write)
                $fdisplay(log_fd, "%0d M %h %b %h %h", n, mem_pc, dmem_write, dmem_addr,
                          dmem_write ? dmem_wdata : dmem_rdata);
            if (commit_valid) begin
                $fdisplay(log_fd, "%0d W %h %h %b %h %h", n, commit_pc, commit_insn, commit_fault,
                          commit_rd, commit_rd == 0 ? 32'b0 : commit_data);
                retired++;
                if (retired == commits) begin
                    @(negedge clk);
                    reset = 1;
                    @(negedge clk);
                    return;
                end
            end
        end
        $fatal(1, "%m timeout at %s after %0d instructions", name, retired);
    endtask

    initial begin
        int count;
        fd = $fopen("../rv32_surf/control.hex", "r");
        if (CONTROL) log_fd = $fopen("target.log", "w");
        else log_fd = $fopen("retimed.log", "w");
        if (!fd || !log_fd || $fscanf(fd, "%d", count) != 1 || count < 1)
            $fatal(1, "%m missing program or trace");
        repeat (2) @(negedge clk);
        if (CONTROL) cancel_jump();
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
        $fclose(log_fd);
        done = 1;
    end
endmodule
