// The reference overwrites the candidate from oldest to youngest. Check
// arbitrary source IDs, RF values, tags, readiness and all five results.
module surf_bypass_properties (
    input logic [4:0] src,
    input logic [31:0] rf_data,
    input logic [24:0] rd,
    input logic [4:0] ready,
    input logic [159:0] values,
    output logic correct
);
    logic blocked, wait_ref;
    logic [31:0] value, expected;
    rv32_surf_bypass dut (.*);

    always_comb begin
        wait_ref = 0;
        expected = 0;
        if (src != 0) begin
            expected = rf_data;
            for (int i = 4; i >= 0; i--)
                if (src == rd[5*i +: 5]) begin
                    expected = values[32*i +: 32];
                    wait_ref = !ready[i];
                end
        end
        correct = blocked == wait_ref && (wait_ref || value == expected);
    end
endmodule

module surf_cpu_properties #(
    parameter integer FLUSH = 0
) (
    input logic clk,
    input logic [31:0] dmem_rdata,
    input logic [31:0] wrong_path,
    output logic correct
);
    logic [4:0] step = 0;
    wire reset = step == 0 || (FLUSH && step == 16);
    logic [31:0] imem_addr, imem_rdata, dmem_addr, dmem_wdata;
    logic [31:0] commit_pc, commit_insn, commit_data;
    logic [4:0] commit_rd;
    logic commit_valid, commit_fault, stall, redirect, dmem_read, dmem_write;
    logic [31:0] sample;

    rv32_surf_core dut (.*);

    always_ff @(posedge clk) begin
        step <= step + 1;
        if (step == 7) sample <= dmem_rdata;
    end

    // FLUSH puts a ready XORI over a pending ADDI, then makes a branch
    // wait for the next ADDI. Either younger instruction can be arbitrary.
    // Reset interrupts a store in MEM and three launches behind it.
    function automatic [31:0] program_word(
        input logic [31:0] pc,
        input logic restart,
        input logic [31:0] speculative
    );
        program_word = 32'h00000013;
        if (FLUSH) begin
            if (restart) begin
                case (pc)
                    0: program_word = 32'h00202423; // sw x2,8(x0)
                    4: program_word = 32'h0000006f; // jal x0,0
                    default: ;
                endcase
            end else begin
                case (pc)
                    0:  program_word = 32'h00100093; // addi x1,x0,1
                    4:  program_word = 32'h00504093; // xori x1,x0,5
                    8:  program_word = 32'h00108113; // addi x2,x1,1
                    12: program_word = 32'h00011663; // bne x2,x0,+12
                    16, 20: program_word = speculative;
                    24: program_word = 32'h00202023; // sw x2,0(x0)
                    28: program_word = 32'h00900113; // addi x2,x0,9
                    32: program_word = 32'h00a00113; // addi x2,x0,10
                    36: program_word = 32'h00b00113; // addi x2,x0,11
                    default: ;
                endcase
            end
        end else begin
            case (pc)
                0:  program_word = 32'h00002083; // lw x1,0(x0)
                4:  program_word = 32'h00108113; // addi x2,x1,1
                8:  program_word = 32'h00308193; // addi x3,x1,3
                12: program_word = 32'h40218233; // sub x4,x3,x2
                16: program_word = 32'h00402223; // sw x4,4(x0)
                20: program_word = 32'h00202103; // lw x2,2(x0), misaligned
                24: program_word = 32'h00410333; // add x6,x2,x4
                28: program_word = 32'h00602423; // sw x6,8(x0)
                default: ;
            endcase
        end
    endfunction
    assign imem_rdata = program_word(imem_addr, step > 16, wrong_path);
    wire correct_insn = commit_insn == program_word(commit_pc, step > 16, 0);

    function automatic logic retires(
        input logic [31:0] pc,
        input logic [4:0] dest,
        input logic [31:0] data,
        input logic fault
    );
        retires = commit_valid && commit_pc == pc && commit_rd == dest
                  && correct_insn
                  && commit_fault == fault && (dest == 0 || commit_data == data);
    endfunction

    always_comb begin
        correct = !dmem_read && !dmem_write && !redirect && !stall;
        if (!reset && FLUSH) begin
            correct = !dmem_read && dmem_write == (step == 23)
                      && (!dmem_write || (dmem_addr == 8 && dmem_wdata == 0))
                      && stall == (step >= 6 && step <= 8)
                      && redirect == (step == 9 || step == 20 || step == 23)
                      && (step != 10 || imem_addr == 24)
                      && (step != 17 || imem_addr == 0);
            case (step)
                8:  correct = correct && retires(0, 1, 1, 0);
                9:  correct = correct && retires(4, 1, 5, 0);
                10: correct = correct && retires(8, 2, 6, 0);
                14: correct = correct && retires(12, 0, 0, 0);
                24: correct = correct && retires(0, 0, 0, 0);
                25: correct = correct && retires(4, 0, 0, 0);
                default: correct = correct && !commit_valid;
            endcase
        end else if (!reset) begin
            // x4 is always 2, even when one ADDI overflows. The faulting
            // load leaves x2 intact. Both stores consume WB on the same edge.
            correct = !redirect
                      && stall == ((step >= 4 && step <= 7) || (step >= 10 && step <= 12)
                                   || (step >= 16 && step <= 18))
                      && dmem_read == (step == 7) && (!dmem_read || dmem_addr == 0)
                      && dmem_write == (step == 18 || step == 24)
                      && (step != 18 || (dmem_addr == 4 && dmem_wdata == 2))
                      && (step != 24 || (dmem_addr == 8 && dmem_wdata == sample + 3));
            case (step)
                8:  correct = correct && retires(0, 1, sample, 0);
                13: correct = correct && retires(4, 2, sample + 1, 0);
                14: correct = correct && retires(8, 3, sample + 3, 0);
                18: correct = correct && retires(12, 4, 2, 0);
                19: correct = correct && retires(16, 0, 0, 0);
                20: correct = correct && retires(20, 0, 0, 1);
                24: correct = correct && retires(24, 6, sample + 3, 0);
                25: correct = correct && retires(28, 0, 0, 0);
                default: correct = correct && !commit_valid;
            endcase
        end
    end
endmodule
