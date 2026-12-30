# Execute arithmetic, logic and control with three pulse graphs

Select [rv32_surf_ops](../../rtl/rv32_surf_ops.sv) for the wider
execution pipeline or [rv32_surf_fast](../../rtl/rv32_surf_fast.sv)
for the same schedule with earlier store and alignment checks.
Both retain the [RV32 subset and ports](../../README.md#cpu-contract).
Each supported instruction issues to one result graph. A branch or
jump may also need the independent target graph.

| Graph | Inputs | Work performed |
| --- | --- | --- |
| [Scalar arithmetic](../exec/README.md) | A, B and subtract | ADD, ADDI, SUB, AUIPC, LW and SW addresses, JAL and JALR link values |
| [Logic and comparison](LOGIC.md) | A, B and a five-bit operation | Shifts, signed and unsigned comparisons, Boolean operations, LUI and all six conditional branch decisions |
| [Transfer target](../control/README.md) | Base and offset | PC-relative branch and JAL targets, indirect JALR targets |

The [execution stage](execute.svh) launches the link calculation even
for jumps that discard the link in x0. An illegal instruction launches
no result graph. Counting launches alone overstates useful work because
there are also unused branch candidates and faulting operations.

## Forwarding and control hazards

An operation issued on edge n has a registered result after n + 1.
The earliest dependent issue is n + 2 for every register writer except
LW, which needs n + 3. No instruction forwards a value from an incomplete
wave. The [same newest-writer rule](../README.md#issue-and-forwarding)
applies to both result graphs. The common tag records which valid
return to use, so independent instructions can issue on successive
clocks without colliding at WB.

A branch target starts in ID and its comparison starts on issue n.
The front end keeps the sequential instruction in ID until it sees
the comparison at n + 2. On a taken, aligned branch the controller
discards that instruction and updates the PC. On a fall-through it
moves the waiting instruction to EX for issue as early as n + 3.
A taken misaligned branch retires a fault and falls through.
JAL and JALR retain the [target controller's schedule](../control/CORE.md#distinguish-the-kill-and-the-pc-update).

This choice costs two clocks on every conditional branch. For example,
256 untaken branches take 771 clocks instead of 261 on the target-only
variant. The 10,240 independent additions still launch on consecutive
clocks. These counts include pipeline fill and stop at the last WB.

## Stage the store data earlier

In `rv32_surf_ops`, a store reads the register file in MEM. The
[fast variant](fast.py) reads one slot earlier and saves a 32-bit
candidate plus a single forwarding bit. Consider this sequence.

```asm
addi x3, x0, 7
lw   x3, 0(x1)
sw   x3, 0(x2)
```

The store needs x3 only for data, so it can issue immediately.
When the store reaches slot 0 the ADDI is in WB and the LW is in MEM.
The controller saves 7 from WB. If the load is aligned, the new bit
selects the load's WB word one cycle later. If the load faults,
the saved 7 remains the correct word. Older writers have already
retired and younger writers cannot reach WB in time.

The same variant checks the low two address bits during issue.
A misaligned load still shadows an older writer through slot 0.
Its destination disappears in MEM, preserving the original stalls.
A branch uses the saved alignment only on a taken decision. Because
a conditional branch never writes a register, its target fault
does not participate in the source selection logic.

## What still uses registers

Fetch, register-file updates, decode, operand snapshots, producer
matching, issue, redirects and retirement remain clocked. The sequential
PC increment, immediate decoding, jump alignment, forwarding selectors,
tag validity and memory strobes use conventional logic. The CPU stores
full instruction words and PCs through WB for its commit interface.
Reset discards all pending graph returns. The graph's internal cycle-model
registers represent timing cuts and are absent from the
[physical boundary and storage count](../../timing/control/README.md).

## Reproduce

Use the [processor setup](../README.md#run-the-checks) from `wave-rv32/`.

```sh
python3 -B surfing/control/core.py
python3 -B surfing/ops/core.py
python3 -B surfing/ops/fast.py
../wave-lab/scripts/cae.sh wave-rv32-ops
../wave-lab/scripts/cae.sh wave-rv32-ops-pulses
../wave-lab/scripts/cae.sh wave-rv32-fast
../wave-lab/scripts/cae.sh wave-rv32-fast-pulses
```

If a source changes, regenerate each affected top in dependency order
using `--write`. The [logic proofs](LOGIC.md#rebuild-and-prove) and
[controller checks](../../formal/ops/README.md) complement the instruction
and memory trace comparisons. Use the [comparison report](../../timing/control/README.md)
to separate schedule changes, external memory service and the assumed
clock period.
