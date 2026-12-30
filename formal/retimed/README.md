# Prove forwarding and retirement after retiming

The [retimed core](../../rtl/rv32_surf_retimed.sv) compares register numbers
in decode and saves a register-file word for each operand. The
[original core](../../rtl/rv32_surf_core.sv) repeats both lookups in EX.
The [miter](miter.sv) checks that the two controllers agree every cycle
after a synchronous reset, for arbitrary instruction words, load responses
and later resets.

From `wave-rv32/` with Python 3.10+ and Yosys, run

```sh
python3 -B formal/retimed/prove.py --mutations
```

Expect ten proofs and five detected faults for each latency, 1 and 3.
[The saved output](evidence.txt) includes the tool version and source hashes.
Omit `--mutations` for the proofs alone. To check one latency, append its
number to the command. See `build/formal/retimed/L3-proof.log` for the
three-cycle proof and `L3-*.log` in the same directory for counterexamples.

## What the induction establishes

The [driver](prove.py) uses one- and two-step SAT problems. The reset
case begins in arbitrary state. The induction step begins in **any** state
satisfying the relation below. It proves that one more rising edge
preserves the relation. Together these checks cover streams of any length.

- The fetch PC, register files, valid ID and EX instructions, live issue
  tags and valid WB records agree. Both copies of x0 stay zero. Each
  stage's valid bit must match.
  A redirect can leave different bits in an invalid record.
- For each valid EX instruction, both snapshots equal the original core's
  register-file reads. The relation holds while EX waits, even on the cycle
  after a matching WB updates the file. Each saved comparison for a live,
  nonzero destination agrees with the current EX source number.
- The precomputed target and link equal PC plus the immediate and PC plus
  four. The JALR immediate is sign-extended from 12 bits. The driver proves
  this decode invariant so the retimed JALR can use its split addition.

The driver first proves equal operand values, interlocks, issue, redirect,
memory transactions and enabled arithmetic launches from this relation.
It uses that result to prove equal issued tags and redirect targets. Those
two lemmas then simplify the checks for the next state. Reset suppresses
issue, redirect, stalls, launches and memory requests even before the
first reset edge. A WB record counts only when reset is low.

## Checks independent of the original forwarding logic

For each EX operand the monitor starts with the original register-file read
and scans the original tags from WB to the youngest producer. Each live
writer replaces both the candidate word and its wait flag. A newer
unavailable writer hides an older ready one. A misaligned load stops
participating on the cycle its address reaches MEM. Both wait flags and
each ready operand must agree with the retimed core. A separate store
lookup uses only the register file and simultaneous WB.

The order check tracks valid bits, PCs and instruction words across each
stage boundary of the retimed core. It checks holds and redirect kills at
the front end and a bubble on a stalled issue. Absent reset, an instruction
issued at edge `n` reaches WB for retirement at `n + LATENCY + 2`.
This check starts with arbitrary pipeline contents and uses no equivalence
hypothesis.

## Arithmetic boundary and limits

The driver checks both `rv32_surf_exec` instances and their latency parameters,
then uses Yosys `expose -evert` to connect the same arbitrary `valid` and
`result` to both controllers each cycle. The proof compares clock, reset,
launch and, on every launch, both operands and the subtraction bit.
[The executor](../../rtl/rv32_surf_exec.sv) ignores the operands on bubbles.
Both copies therefore receive the same operations from reset. The
[executor proof](../../surfing/exec/prove.py) checks the registered graph's
arithmetic separately.

The model uses two-state values, one rising-edge clock and the
[core's memory interface](../../README.md#cpu-contract). It permits new
read data every cycle, even at an unchanged address. Equivalence preserves
shared decode and execution behavior. It does not establish ISA compliance,
analog pulse timing or physical operation.

## Negative controls

Each mutation edits a temporary copy of the retimed RTL. The test starts
with reset, supplies a short instruction sequence and returns the address
when the memory operation reaches MEM. A test passes only when Yosys finds
a counterexample on the selected edge.

| Log suffix | Injected error | Observable effect |
| --- | --- | --- |
| `priority` | Let all matching slots drive the bypass | An older pending LW blocks a consumer of a younger XORI |
| `stale-snapshot` | Skip the WB refresh during a stall | XOR loses x1 while waiting for the load into x2 |
| `fault-shadow` | Keep a faulting LW in the bypass | The misaligned load hides the earlier write to x1 for an extra cycle |
| `store-data` | Read store data without the WB bypass | SW sees the old value of x1 |
| `lost-retirement` | Clear WB valid for stores | An accepted SW disappears from the retirement stream |
