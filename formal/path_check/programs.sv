module programs (
    input wire clk, reset, stores, misalign, two_loads,
    output wire checked
);
    // Select a program on the reset edge and hold it for the trace.
    reg store_test, fault, pair;
    reg [3:0] cycle;
    always @(posedge clk) begin
        if (reset) begin
            store_test <= stores;
            fault <= misalign;
            pair <= two_loads;
            cycle <= 0;
        end else cycle <= cycle + 1;
    end

    wire [31:0] pc;
    reg [31:0] insn;
    always @* begin
        insn = 32'h00000013; // nop
        if (store_test) begin
            case (pc)
                0:  insn = 32'h01000813; // addi x16,x0,16
                12: insn = 32'h01002023; // sw x16,0(x0)
                16: insn = 32'h01102023; // sw x17,0(x0)
            endcase
        end else begin
            case (pc)
                0: insn = pair ? 32'h00002203 : 32'h00d00213; // lw x4,0(x0) or addi x4,x0,13
                4: insn = fault ? 32'h00102203 : 32'h00002203; // lw x4,1 or 0(x0)
                8: insn = pair ? 32'h00220067 : 32'h00320067; // jalr x0,2 or 3(x4)
            endcase
        end
    end

    wire [64:0] macro_tx, ctrl_tx;
    wire [31:0] addr, wdata;
    wire [9:0] store_path;
    wire [14:0] load_path;
    wire load_open;
    wire [31:0] response = pair ? 32'd14 : 32'd13;
    wire [64:0] launch = {1'b0, pair ? 32'd2 : 32'd3, response};
    wire read, write, stall, tx_next, bypass_nand, store_open, commit_fault;
    // These programs use the adders only. All subtraction and logic
    // launches are checked below so an unexpected operation fails.
    wire [68:0] logic_tx;
    rv32_surf_core dut (
        .clk(clk), .reset(reset), .imem_addr(pc), .imem_rdata(insn),
        .dmem_rdata(response), .dmem_read(read), .dmem_write(write),
        .dmem_addr(addr), .dmem_wdata(wdata), .stall(stall), .commit_fault(commit_fault),
        .macro_tx(macro_tx), .macro_stored(macro_tx[31:0] + macro_tx[63:32]),
        .ctrl_tx(ctrl_tx), .ctrl_stored(ctrl_tx[31:0] + ctrl_tx[63:32]),
        .logic_tx(logic_tx), .logic_stored(32'd0),
        .load_open(load_open), .load_path(load_path),
        .store_open(store_open), .store_path(store_path),
        .tx_next(tx_next), .bypass_nand(bypass_nand)
    );

    reg failed;
    reg ok;
    always @* begin
        ok = !macro_tx[64] && logic_tx == 0;
        if (store_test && (cycle == 7 || cycle == 8)) begin
            ok = ok && store_open && write && addr == 0 &&
                 (cycle == 7 ? (wdata == 16 && store_path == 10'b0000010101) :
                               (wdata == 0  && store_path == 10'b1111101010));
        end
        if (!store_test && pair && cycle == 4)
            ok = ok && stall && read && addr == 0 && load_path == 15'b000101011100100;
        if (!store_test && pair && fault && cycle == 5)
            ok = ok && load_open && load_path == 15'b111010100011011;
        if (!store_test && cycle == 5)
            ok = ok && !write && addr == fault && read == !fault &&
                 stall == !fault && tx_next == fault && bypass_nand;
        if (!store_test && cycle == 6)
            ok = ok && commit_fault == fault &&
                 ctrl_tx == (fault ? launch : 65'd0) &&
                 tx_next == !fault;
        if (!store_test && cycle == 7 && !fault)
            ok = ok && ctrl_tx == launch;
    end
    always @(posedge clk) failed <= !reset && (failed || !ok);
    assign checked = cycle == 8 && !failed && ok;
endmodule
