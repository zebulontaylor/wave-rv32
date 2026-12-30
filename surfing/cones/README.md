# Generate a CPU executor from registered RTL

Run [emit.py](emit.py) from `wave-rv32` with Python 3.10+, Yosys and
the sibling `wave-eda` checkout. The input has a launch register bank,
combinational logic and a capture register bank. The
[region checker](../../../wave-eda/frontend/README.md) rejects unsupported
state, missing inputs and undriven outputs. For example, generate the
processor's left shift from [its registered module](../../rtl/sll.sv).

```sh
python3 -B surfing/cones/emit.py rtl/sll.sv --top sll_wave \
    --duplicate --capture-lead 2 --nominal 8000 --prove-wrapper \
    --out build/cones/shift
python3 -B surfing/cones/test_emitter.py
```

This emits `sll_wave_exec`. Its public ports are `clk`, `reset`,
`launch`, the original data inputs, `valid` and the original data
outputs. It preserves bus widths, signedness, index directions and
port names. Those control names and `LATENCY` are reserved. Each
accepted launch on edge n produces one result after edge n + LATENCY.
A synchronous reset clears outstanding results. Invalid returns are
zero. There is no backpressure.

## Choose a graph

Omit `--top` for one unambiguous root. Alternatively pass `--manifest FILE`
to fix the clock and data port order. The first named port occupies the
least significant bits. Use `--merge` for identical launch flops or
`--allow-bypass` for direct copies beside logic. The default
[lowering](../../../wave-eda/surfing/lower/) compares automatic mappers
and schedules by data cell count and depth. `--duplicate` enables
replicated transmitters. `--capture-lead 2` permits receivers up to
two levels early. A logical output expression may feed several
distinct registered ports.

Supply `--graph FILE` for an existing pulse graph or `--execution DIR`
for a compiler run or exploration winner. The importer checks the
selected artifacts before use. Both paths require the original RTL
and a fresh Yosys proof of both rails. A graph file or matching hash
alone cannot establish functional equivalence. The additional
`--prove-wrapper` SAT checks response timing, resets, bubbles and
packing against the independent RTL at the requested latency. Complex
multipliers can exceed the direct proof timeout.

For the wider [RV32 operation bank](../ops/logic.sv), given an exported
graph, the following command uses a
[cross-graph timing estimate](../../../wave-eda/surfing/transfer/backannotate/logic6200_profile.json).

```sh
python3 -B surfing/cones/emit.py surfing/ops/logic.sv \
    --graph build/surf_ops/rv32_surf_logic.json \
    --profile ../wave-eda/surfing/transfer/backannotate/logic6200_profile.json \
    --out build/cones/logic
```

## Choose a simulation model

Compile exactly one generated SystemVerilog file per cone. Both
implement `TOP_exec`, where `TOP` is the source module name. Different
source tops have separate private module names.

| File suffix | Contents |
| --- | --- |
| `_exec.sv` | Synthesizable cycle model. It divides the pulse levels across the chosen number of cycles and aligns early results at the receiver. |
| `_pulses.sv` | Event model. Both rails propagate through one uncut network with timed assists, distinct rise and reset delays and asynchronous receiver updates. |
| `_graph.json` and `_manifest.json` | Exact physical graph and logical interface used by the proof. |
| `_model.json` | Graph and file digests, counts, proof selection and latency. |
| `_profile.json` | Timing inputs used by the event model, including their source. |

The pulse files require `--nominal PERIOD_PS` or `--profile FILE`.
Nominal mode uses 112 ps per level and 100 ps receiver delay for
functional experiments. It does not fit the delays to a requested
clock. The [profile format](../exec/TIMING.md) binds to one graph.
For early captures provide `receiver_ps_by_bit`, one integer time per
logical output bit in capture order. Each must fall after the driving
rail rises and before its capture edge, with the next update after
that edge. The generic model uses the CPU rising edge for capture.
Its timed `LATENCY` must match the profile. The cycle model defaults
to one cycle unless a profile or `--latency` selects another value.

Every clock launches a word. Invalid clocks send zero operands with
the validity bit cleared. The event model checks one-hot pulses and
return to zero at every level. It reports the first eight useful
launches as `SURF_CONE` lines. Pass `+cone_trace` to log all launches.
Use the [CAE launcher](../../../wave-lab/scripts/cae.sh) for RTL runs.
Reissue the generation command with `--check` to prove the source
again and reject a stale build. A successful event simulation covers
the specified delays and inputs. Physical clock limits require a
separate routed measurement.
