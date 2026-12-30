# Calculate control-transfer targets with a pulse graph

[rv32_surf_control](../../rtl/rv32_surf_control.sv) has two copies of
the [32-bit arithmetic graph](../exec/README.md). One executes ADD,
ADDI, SUB, AUIPC and the address calculations for LW and SW. The second
computes every branch and jump target. Its [two inputs](README.md)
come from one of two places.

- When ID advances a legal branch or JAL into EX, launch its PC plus
  sign-extended displacement. A branch may turn out to be untaken.
- On issue of an aligned JALR, launch the forwarded rs1 plus the
  sign-extended offset. This preempts any younger ID candidate. Clear
  bit zero of the result before writing the PC.

The target and scalar graph can launch on the same edge. An EX stall
prevents another launch from ID. Each accepted request has a one-cycle
arithmetic latency. The target graph's result and valid bit update
**after** the next rising edge. An instruction that remains blocked in
EX can use the saved target later.

## Distinguish the kill and the PC update

Let n be the EX issue edge. An aligned taken transfer asserts `kill`
on n and clears the two younger valid bits. The front end waits for
`redirect`, which means the target is ready to enter the PC. Older tags
and the link write continue toward WB. Alignment is checked using
the two low operand bits. A misaligned taken transfer retires a fault,
suppresses the link and lets the sequential instruction proceed.

| Transfer | First target launch | PC update | First target instruction issues |
| --- | --- | --- | --- |
| Taken B or JAL | n − 1, earlier if stalled | n + 1 | n + 4 |
| Aligned JALR | n | n + 2 | n + 5 |
| Untaken B | n − 1, earlier if stalled | None | Fall-through issues as early as n + 1 |

The saved word is invalidated when a new request enters the target
pipeline. For example, two consecutive branches may both launch even
when only the second is taken. The first result cannot overwrite the
second candidate. Reset cancels the saved word, pending redirect and
both request tags. The [induction checks](../../formal/control/README.md)
cover this ordering for arbitrary instruction streams.

Compared with the [retimed controller](../README.md#retimed-operand-reads)
each taken direct transfer costs one extra clock and an indirect jump
costs two. The cost can fall outside the measured run when the final
instruction itself redirects. For example, 256 taken branches need
1,026 clocks against 771. All 256 untaken branches finish in 261 clocks
on either implementation.

## Run it

From `wave-rv32/`, use the [usual prerequisites](../README.md#run-the-checks).

```sh
python3 -B surfing/control/core.py
../wave-lab/scripts/cae.sh wave-rv32-control
../wave-lab/scripts/cae.sh wave-rv32-control-pulses
```

The generator compares this top against its
[retimed source](../../rtl/rv32_surf_retimed.sv). Use `--write` after
editing [the extension](core.py). The VCS tests check candidate operands,
saved targets, wrong-path kills, redirect edges and ordered retirement.
See the [timing comparison](../../timing/control/README.md) for paths
between the two arithmetic units. The [wider variant](../ops/CORE.md)
also computes branch decisions in a pulse graph.
