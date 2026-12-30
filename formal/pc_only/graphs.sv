// Launch and capture are distinct events. Expose each graph port so the
// monitor can check launches before supplying settled dual-rail replies.
module rv32_pc_primary (
    input wire launch,
    input wire [29:0] pc,
    input wire [991:0] regs,
    input wire [31:0] insn,
    output wire [133:0] one, zero
);
endmodule

module rv32_pc_return (
    input wire launch, load,
    input wire [31:0] result, response,
    output wire [31:0] one, zero
);
endmodule
