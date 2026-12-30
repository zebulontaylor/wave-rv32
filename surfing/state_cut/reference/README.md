# Compare a single instruction with the pipeline

From the `wave-rv32` root, run the following with Yosys and Python 3.10 or newer.

```sh
python3 -B surfing/state_cut/reference/prove.py --mutations
```

The driver prints source hashes, the number of exposed state bits and the
proof results. See [evidence.txt](evidence.txt) for an example. The Yosys logs
go to `build/formal/state_cut/reference/`. Omit `--mutations` to skip the
negative test.

The [monitor](monitor.sv) compares [the step and register read functions](../step.sv)
with [rv32_core](../../../rtl/rv32_core.sv) using the default combinational
left shifter. The initial pipeline is clear, x0 is zero and the byte PC is
word aligned. The upper 30 PC bits, all 31 other registers and all 32 instruction
bits are arbitrary. Five independent memory response words check that a load
samples the correct cycle. Younger fetches supply `ADDI x0,x0,0`.

| Reference edge | Observation |
| --- | --- |
| 0 | Fetch the instruction at the supplied PC. |
| 1 | Fetch the fall-through PC. A taken transfer discards this fetch. |
| 2 | Compare operands and the redirect decision. |
| 3 | Check the redirected PC and cleared younger slots when taken. Compare memory direction, active address and store data. |
| 4 | Check retirement PC, instruction, fault, destination and data for a nonzero destination. Compare all write enables and every RF word after the edge. |

The monitor also rules out stalls, early register updates and extra memory,
redirect or retirement events in this window. It checks that a synchronous
reset from arbitrary pipeline state suppresses memory requests and clears all
flops. The step function itself is combinational. The separate
[wrapper proof](../prove.py) checks reset and the generated implementation.

[The driver](prove.py) uses Yosys to flatten the reference, map the RF and
turn synchronous enables and reset into D-input logic. It replaces each
positive-edge flip-flop with corresponding Q and D ports. The monitor connects
five copies in sequence, preserving the reference's decode, ALU, memory and
writeback logic. Two substitutions keep the SAT problem small. The step can
reuse the reference's selected register operands because the same assertion
compares them to the step's own reads. Expected RF updates reuse the reference
writeback value because retirement checks that value and the enable vector
must select exactly the nonzero destination.

The optional mutation removes the JALR bit-zero mask in a temporary copy.
`JALR x1,1(x0)` from reset must jump to zero and write 4 to x1. The altered
decoder faults instead. The driver requires a counterexample to the
retirement comparison.

This is a two-state single-instruction proof. It does not cover hazards between
multiple instructions, clock timing or analog pulse behavior.
