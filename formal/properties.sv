module shift_properties (
    input logic clk,
    input logic [31:0] data,
    input logic [4:0] shamt,
    output logic correct
);
    logic [31:0] wave, pipe, issued, previous, older;
    sll_wave trial (.clk, .data, .shamt, .result(wave));
    sll_pipe reference (.clk, .data, .shamt, .result(pipe));

    always_ff @(posedge clk) begin
        issued <= data << shamt;
        previous <= issued;
        older <= previous;
    end
    assign correct = wave == previous && pipe == older;
endmodule

module cpu_properties (
    input logic clk,
    input logic select_branch,
    input logic [31:0] wrong_path,
    input logic [31:0] dmem_rdata,
    output logic correct
);
    logic [3:0] step = 0;
    logic branch;
    logic [31:0] sample;
    logic [31:0] imem_addr, imem_rdata, dmem_addr, dmem_wdata;
    logic [31:0] commit_pc, commit_insn, commit_data;
    logic [4:0] commit_rd;
    logic commit_valid, commit_fault, stall, redirect, dmem_read, dmem_write;
    wire reset = step == 0;

    rv32_core dut (.*);

    always_ff @(posedge clk) begin
        step <= step + 1;
        if (reset) branch <= select_branch;
        if (step == 4) sample <= dmem_rdata;
    end

    // SAT chooses between two traces. The two younger fetches on the
    // taken branch are unconstrained and can include stores or jumps.
    always_comb begin
        imem_rdata = 32'h00000013;
        case (step)
            1: imem_rdata = branch ? 32'h00000663 : 32'h00002083; // beq x0,x0,+12 or lw x1,0(x0)
            2: imem_rdata = branch ? wrong_path : 32'h00108113;   // addi x2,x1,1
            3: if (branch) imem_rdata = wrong_path;
            4: if (branch) imem_rdata = 32'h00700193; // addi x3,x0,7
            default: imem_rdata = 32'h00000013;
        endcase
    end

    always_comb begin
        correct = 1;
        if (!reset) begin
            correct = !dmem_write && dmem_read == (!branch && step == 4)
                      && stall == (!branch && step == 3) && redirect == (branch && step == 3);
            case (step)
                1, 2, 3: correct = correct && !commit_valid;
                4: correct = correct && !commit_valid && imem_addr == (branch ? 12 : 8)
                             && (branch || dmem_addr == 0);
                5: correct = correct && commit_valid && !commit_fault && commit_pc == 0
                             && (branch ? commit_rd == 0 : commit_rd == 1 && commit_data == sample);
                6: correct = correct && !commit_valid;
                7: correct = correct && (branch ? !commit_valid :
                             commit_valid && !commit_fault && commit_pc == 4 &&
                             commit_rd == 2 && commit_data == sample + 1);
                8: if (branch) correct = correct && commit_valid && !commit_fault &&
                               commit_pc == 12 && commit_rd == 3 && commit_data == 7;
                default: ;
            endcase
        end
    end
endmodule

module cpu_shift_properties (
    input logic clk,
    input logic [31:0] dmem_rdata,
    output logic correct
);
    logic [3:0] step = 0;
    logic [31:0] sample;
    logic [31:0] imem_addr, imem_rdata, dmem_addr, dmem_wdata;
    logic [31:0] commit_pc, commit_insn, commit_data;
    logic [4:0] commit_rd;
    logic commit_valid, commit_fault, stall, redirect, dmem_read, dmem_write;
    wire reset = step == 0;
    wire [31:0] sum = (sample << 1) + (sample << 3);

    rv32_core #(.PIPELINED_SLL(1)) dut (.*);

    always_ff @(posedge clk) begin
        step <= step + 1;
        if (step == 4) sample <= dmem_rdata;
    end

    // The load feeds consecutive launches. ADD reads the first result
    // in decode and takes the second on its WB bypass in execute.
    always_comb begin
        case (imem_addr)
            0:  imem_rdata = 32'h00002083; // lw x1,0(x0)
            4:  imem_rdata = 32'h00109113; // slli x2,x1,1
            8:  imem_rdata = 32'h00309193; // slli x3,x1,3
            12: imem_rdata = 32'h00310233; // add x4,x2,x3
            16: imem_rdata = 32'h00402223; // sw x4,4(x0)
            default: imem_rdata = 32'h00000013;
        endcase
    end

    always_comb begin
        correct = 1;
        if (!reset) begin
            correct = !redirect && stall == (step == 3 || step == 6 || step == 7)
                      && dmem_read == (step == 4) && dmem_write == (step == 11)
                      && (!dmem_read || dmem_addr == 0)
                      && (!dmem_write || (dmem_addr == 4 && dmem_wdata == sum))
                      && !(commit_valid && commit_fault);
            case (step)
                5:  correct = correct && commit_valid && commit_pc == 0 &&
                              commit_rd == 1 && commit_data == sample;
                8:  correct = correct && commit_valid && commit_pc == 4 &&
                              commit_rd == 2 && commit_data == (sample << 1);
                9:  correct = correct && commit_valid && commit_pc == 8 &&
                              commit_rd == 3 && commit_data == (sample << 3);
                11: correct = correct && commit_valid && commit_pc == 12 &&
                              commit_rd == 4 && commit_data == sum;
                12: correct = correct && commit_valid && commit_pc == 16 && commit_rd == 0;
                default: correct = correct && !commit_valid;
            endcase
        end
    end
endmodule
