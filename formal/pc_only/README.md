# PC-only phase and retirement checks

Run both SAT checks and four negative tests from `wave-rv32` with Python 3.10+
and Yosys.

```sh
python3 -B formal/pc_only/prove.py --mutations
```

The driver prints source hashes and a PASS line per check. See
[evidence.txt](evidence.txt) for sample output. Yosys logs go to
`build/formal/pc_only/`. Omit `--mutations` to check only the actual RTL.

## What is checked

[The extractor](windows.py) flattens [the controller](../../surfing/pc_only/core.sv)
and exposes the storage feedback. It checks that only the 30 PC flops use
the rising edge of the global clock. It preserves the actual D, enable and
polarity of each of the 1,193 latch bits. From low to high the packed state
contains PC, x1 through x31, instruction, effects, commit data, done, armed and
accepted. [The phase model](phase.sv) applies these equations in the
[specified windows](../../surfing/pc_only/CONTRACT.md).

[The settling check](settle.sv) starts each window with arbitrary stored
bits, external signals and graph outputs. The write-data latch feeds the RF
while both are transparent. Two evaluations must reach a fixed point, checked
by a third evaluation. Other windows must settle in one. It checks each row's
gate, idle retention, reset suppression of launches and external effects,
immediate clearing of RF and control latches on reset, and PC clearing on the
reset clock edge. Reset must span a rising edge before restart. Stale payloads
may remain in invalid latches.

[The slot check](slot.sv) starts just after `drop` with any architectural PC
and RF. A pending completion retains the original instruction and its
[step effects](../../surfing/state_cut/step.sv). An idle slot can have any
old instruction, effects or commit data. Both start disarmed with no grant.
Reset establishes the idle case. The check proves the same conditions at the
next slot boundary, so the result covers arbitrarily many fetch waits, stalled
completions, memory retries and successive instructions.

The monitor checks the launch pulse and operands, completion capture,
reservation, return arguments, RF update, retirement, redirects and memory
strobes. It supplies fresh arbitrary issue and decision inputs on every slot.
Ready and stall can change again after the binding decision. A blocked slot
keeps its instruction and effects without a second launch or transfer. A
retiring slot updates the RF before the PC edge and releases the completion.
The next launch reads that RF, including for back-to-back uses of the same
register. An indefinitely blocked environment need never make progress.

## Proof boundary

The local controls follow the documented order, including the overlap between
`return_word` and `write_window`. The [graph ports](graphs.sv) are replaced
with ideal replies at the corresponding receive windows. The primary must
supply the result for the checked launch. The return must supply the selected
load response or ALU result throughout the write window, including its tail
after the transmit pulse closes. The response is stable during transmission.
The reference function has a separate
[pipeline comparison](../../surfing/state_cut/reference/README.md).

These are two-state, settled-window checks. They do not establish physical
pulse widths, race freedom, delay matching or analog latch behavior. In
particular the first evaluation of a transparent RF row may still see the
previous writeback value. Readout and retirement rely on settling before the
window closes. Memory accepts the reserved transfer once at the rising edge.

The negative tests require SAT counterexamples on the first slot after
reset. They clear a blocked store prematurely, expose that store before a
grant, revoke a reserved store after a late readiness change and invert the
RF data for `ADDI x1,x1,1`.
