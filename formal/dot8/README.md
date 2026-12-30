# Check the DOT8 controller

[The DOT8 core](../../rtl/rv32_surf_dot8.sv) shares a four-lane multiplier
between the two halves of each 32-bit operand. Its two partial sums enter
the CPU together. A dependent instruction waits until WB for their sum.

From `wave-rv32/`, with the sibling `wave-array/` checkout, Python 3.10+
and Yosys, run

```sh
python3 -B formal/dot8/prove.py --mutations
```

Expect one word check, eight control checks, four detected mutations
and three scalar checks. Omit `--mutations` for the proofs alone. The
[saved summary](evidence.txt) lists the exact inputs. Yosys writes the
proofs and counterexamples under `build/formal/dot8/`.

## What each check covers

**Controller induction.** The [monitor](controller.sv) starts the controller
in arbitrary state, proves the invariant on a reset edge and checks that
every subsequent edge preserves it. Instruction and load data, later resets,
scalar arithmetic responses and both 10-bit DOT8 responses and their valid bit
are unconstrained. This includes missing and stray returns.

The invariant ties the instruction encoding to its operands, destination and
both saved DOT8 tags. It checks register snapshots and saved comparisons
while EX waits. A separate lookup scans WB, MEM and the newest issue tag
in order. A newer writer replaces both the data and wait flag. A missing
DOT8 return cancels the destination in MEM, so an older writer can supply
the operand on that edge. Store data uses only the register file and WB.

The remaining checks track accepted instructions through redirects, holds,
bubbles and reset. They compare every writeback, including its destination,
data and fault bit, and all 32 register-file updates. Reserved CUSTOM_0
encodings fault without a register or memory write.

**Word result.** The [word check](word.svh) uses two instances of the
[DOT4 arithmetic](../../../wave-array/rtl/dot4.sv) at the actual operand
pins. An independent expression multiplies each of eight unsigned nibble
pairs and sums the products with 32-bit arithmetic. From arbitrary state,
a launch at edge `n` must retire that word with its PC, instruction and
destination at `n + 3` unless reset intervenes. The four SAT steps span
one transaction and allow neighboring launches. The controller proof checks
that the pins carry the newest operands and that reset clears pending work.

This composition assumes the receiver provides both partial sums after
edge `n + 1`. The [executor checks](../../surfing/dot8/prove.py) cover the
arithmetic graph and alternating-edge protocol separately. The controller
checks model one rising-edge clock and two-state values. They do not
measure physical pulse timing.

**Scalar compatibility.** One-step induction compares every stored field
and the memory, launch and control ports with
[the retimed scalar CPU](../../rtl/rv32_surf_retimed.sv) at latency 1.
The only restriction on fetched words is
`(imem_rdata & 0xfe00707f) != 0x0000000b`. This excludes exactly DOT8
and includes reserved and unsupported instructions. The two controllers
receive identical arbitrary scalar responses. This comparison checks
compatibility with the implemented subset, including its fault behavior.

## Negative controls

[The driver](prove.py) edits temporary copies only. Each test requires an
actual counterexample on the specified step, counting the reset edge as
step 1. Timeouts and elaboration errors fail the run.

| Log | Injected error | First expected failure |
| --- | --- | --- |
| `early-read.log` | Treat a pending DOT8 as ready | A dependent XOR tries to issue at step 6 |
| `lost-second.log` | Suppress the second tag of consecutive launches | WB loses the second result at step 9 |
| `fault-shadow.log` | Ignore a missing DOT8 return | The failed instruction hides the older x1 at step 7 |
| `truncated.log` | Drop bit 10 of the final sum | The all-ones product sum of 1800 changes at step 8 |
