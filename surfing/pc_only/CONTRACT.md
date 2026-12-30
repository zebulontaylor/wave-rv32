# PC-only issue and retirement

`rv32_pc_only` connects the [reference ports](../../README.md#cpu-contract)
with `stall` changed to an **input**. Additional one-bit inputs are
`imem_valid` and `dmem_ready`. Additional outputs are `issue`, `done`,
`mem_valid`, `mem_store` and `accepted`.

Use a 40 ns clock with the first rising edge under reset. The simulation
wrapper supplies the following local windows. The synthesizable
`rv32_pc_only_core` exposes the windows as inputs in addition to the ports
above. Only the PC samples the global clock. The memory interface accepts
one transfer on a rising edge when `dmem_read` or `dmem_write` is high.

| Window after rising edge | Input on core | Effect |
| --- | --- | --- |
| 1,000–1,700 ps | `ack` | Clear `done` if the previous slot retired. |
| 2,000–2,700 ps | `drop` | Clear `accepted` and disarm launch. |
| 3,500–4,200 ps | `offer` | If idle, `imem_valid && !stall` arms one launch and holds the instruction. |
| 5,000–6,400 ps | `send` | `issue` launches the instruction, current PC and RF. |
| 11,700–12,400 ps | `receive` | Capture the 134 primary outputs and set sticky `done` for this issue. |
| 30,000–30,700 ps | `decide` | Latch `accepted = done && !stall && (!mem_valid || dmem_ready)`. |
| 31,000–32,400 ps | `return_word` | Launch the writeback wave for an accepted instruction. |
| 32,100–32,800 ps | `write_window` | Capture writeback and open the selected local RF latch for an accepted instruction. |
| 40,000 ps | `clk` rising edge | Accept the memory operation, retire and recapture the PC when `accepted`. |

Set the instruction, `imem_valid` and issue-time `stall` by 3 ns and
hold through 4.2 ns. The instruction input can change after that.
`mem_valid` indicates a pending aligned memory request. `mem_store`
distinguishes writes. Keep the RAM response valid for a load throughout
the return pulse. Set retirement-time `stall` and `dmem_ready` by 29 ns
and hold through 30.7 ns. The decision at 30.7 ns is binding. At that
point the memory has reserved the transfer. It must honor the strobes
at the next rising edge even if readiness then drops. Late changes to
`stall` or `dmem_ready` affect only a later decision. A memory that checks
`ready` again at the rising edge must keep its grant asserted through
that edge. Only reset can cancel a reserved transfer.

If the decision fails, the PC, instruction, completion and primary
outputs remain held. The next decision retries the same operation, with
no second issue. Reset asynchronously cancels pending work and clears
the RF. Hold it through a rising edge to reset the PC, then release it
between 2.7 and 3 ns after that edge.
