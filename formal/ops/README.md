# Check forwarding and control with three execution graphs

[The ops core](../../rtl/rv32_surf_ops.sv) and
[the fast variant](../../rtl/rv32_surf_fast.sv) use separate graphs for
arithmetic, logic and branch targets. The logic graph evaluates branch
conditions. Each graph accepts an operation at edge `n` and returns its
result after edge `n + 1`. The CPU samples the result in MEM at `n + 2`
and retires at `n + 3` unless reset intervenes.

From `wave-rv32/` with Python 3.10+ and Yosys, run

```sh
python3 -B formal/ops/prove.py --mutations
```

Expect twelve proof obligations and three detected errors per CPU.
Use `--core ops` or `--core fast` to select one core. Omit `--mutations`
for the positive checks alone. The [saved summary](evidence.txt) records
the source hashes. See `build/formal/ops/` for the Yosys logs.

## When the next instruction can issue

The [monitor](monitor.sv) reconstructs both operands by reading the
register file and then considering WB, MEM and the most recent issue,
in that order. A younger match replaces both the data and wait flag.
A nonzero destination in the youngest slot blocks a matching reader.
A value returning in MEM can bypass to EX unless it is a load or the
writer faults. A fault cancels the match. A load becomes available in WB.

The monitor checks the saved source comparisons and register-file
snapshots on every valid EX cycle, including stalls. It also checks the
selected graph and both operands at launch, the result selected in MEM,
every WB record and the next value of each register. The store check
uses the register file and simultaneous WB on the actual memory edge,
including when the fast core prepared the data and forwarding choice a
cycle earlier.

## Branch and jump timing

The monitor decodes the control instructions from their raw words and
evaluates all six conditional branch predicates on the forwarded operands
at issue. It records the predicate and full target independently of the
returning logic and target data.

| Instruction issued at `n` | Required behavior without reset |
| --- | --- |
| Conditional branch | Hold PC and ID at `n` and `n + 1`. Keep EX empty during the wait. At `n + 2`, compare the returned decision with the saved predicate. A taken, aligned transfer redirects on this edge. Otherwise ID enters EX. |
| Aligned JAL | Kill both younger instructions at `n` and update the PC at `n + 1` using the candidate launched from ID. |
| Aligned JALR | Launch the target using forwarded rs1 at `n`. Kill both younger instructions and update the PC at `n + 2`, clearing target bit zero. |
| Misaligned taken target | Retire a fault without redirecting or writing a link. A conditional branch that falls through ignores candidate misalignment. |

For the fast core, the monitor compares each early misalignment flag with
the corresponding full address or branch target. A misaligned LW still
blocks a reader in the first pending slot. In MEM it must reveal the older
writer and suppress the read.

## Proof boundary

The [driver](prove.py) exposes the three executor interfaces in the actual
controller. It models the arithmetic result with 32-bit addition or
subtraction, the target with addition and the logic result with
[the operation reference](../../surfing/ops/reference.sv).
[The logic timing boundary](../../timing/control/boundary.sv) supplies only
the port declaration. Each model returns a valid result at the specified
latency and cancels pending work on reset.

One-step induction starts with arbitrary state and a synchronous reset.
It proves that the source, tag, branch and target invariants hold after
reset and survive each edge. The driver proves the issue, resolution and
launch rules before using them to check the next state. Instruction and
load data and later resets are unconstrained. The checks cover streams of
any length under the graph contracts.

The properties check non-control operations against the CPU's decoded
opcode and source fields. They do not independently validate all scalar
instruction encodings. The models use two-state logic and assume timely
returns. The [logic compiler check](../../surfing/ops/lower.py),
[arithmetic proof](../../surfing/exec/prove.py) and
[target proof](../../surfing/control/prove.ys) cover the execution
functions separately. Physical timing requires separate measurements.

## Negative controls

Each check edits a temporary RTL copy and requires a counterexample on
the selected step after reset. SAT step 1 resets the CPU and step 2
fetches the first instruction.

| Log suffix | Injected error | Expected observation |
| --- | --- | --- |
| `ops-escaped-store` | Release ID one edge early | A wrong-path SW asserts `dmem_write` at step 8 |
| `ops-late-release` | Hold ID through the fall-through decision | BNE delays its successor at step 7 |
| `ops-wrong-lane` | Always forward the arithmetic result | An ADD misses the preceding XORI value at step 6 |
| `fast-shadow` | Select a faulting LW for store forwarding | SW loses the earlier x1 value of 5 at step 8 |
| `fast-bad-address` | Compare low bits without negating the offset | LW requests address 2 at step 8 |
| `fast-bad-branch` | Clear the early branch misalignment flag | A taken BEQ redirects to address 2 at step 6 |
