# Compile the RV32 shift, logic and compare unit

The [registered function](logic.sv) accepts a five-bit operation and two
32-bit operands each clock. Its single pulse graph includes the shift
direction, sign fill, comparison predicates and final operation selection.
The [CPU](execute.svh) chooses register or immediate operands, dispatches
between this unit and the arithmetic unit, and consumes branch decisions.
Those dispatch and retirement circuits are outside this graph.

## Rebuild and prove

From `wave-rv32` with Python 3.10+, Yosys and the sibling `wave-eda` and
`wave-physical` checkouts, run

```sh
python3 -B surfing/ops/lower.py --check --compare
python3 -B -m unittest surfing.ops.test_logic
```

[lower.py](lower.py) infers the port manifest from the registered source.
It runs the [generic mapper and relay scheduler](../../../wave-eda/surfing/lower/README.md)
and compares launch replication at uniform capture depth. The graph has
one transmitter per logical launch bit. The output directory defaults to
`build/surf_ops`. It contains `rv32_surf_logic.json`, `manifest.json`,
`mapping.json`, `miter.sv` and `logic_stats.json`. Pass the graph to the
[executor generator](../cones/README.md) with `--graph` to preserve its
exact structure.

The [first SAT check](properties.sv) compares the shared implementation
against [direct operation expressions](reference.sv) after two register
banks. The graph proof then compares both settled rails with that registered
implementation. Both checks use unconstrained operation and operand bits.
The tests bind the operation numbers to the CPU enum, verify packing and
require the reference check to reject a broken sign comparison and a
logical shift substituted for arithmetic shift. Wrapper reset, launch and
valid timing belong to the [executor checks](../cones/README.md).

## Interface

In the packed 69-bit launch word, bits 4–0 hold `op`, bits 36–5 hold
`a`, and bits 68–37 hold `b`. Comparisons and branch decisions set bit
zero of the 32-bit result and clear the other bits. The shifter takes its
count from `b[4:0]`.

| Operation code | Result |
| --- | --- |
| 3 | SLL |
| 4, 17 | Signed less-than for SLT and BLT |
| 5, 19 | Unsigned less-than for SLTU and BLTU |
| 6 | XOR |
| 7, 8 | Logical and arithmetic right shift, respectively |
| 9, 10 | OR and AND, respectively |
| 11 | Pass `b` for LUI |
| 15, 16 | Equal and unequal for BEQ and BNE |
| 18, 20 | Signed and unsigned greater-than-or-equal for BGE and BGEU |
| All others | Zero |

Reversing the bits on both sides of one right shifter implements SLL.
A 33rd bit supplies the sign only for SRA. Signed less-than selects the
left sign when the operand signs differ and otherwise reuses unsigned
less-than. The remaining order predicates use the same comparisons.

## Compare implementations

`--check` compares the generated graph digest and estimates with the
[published values](logic_stats.json). `--compare` also compiles the
[direct registered version](direct.sv) in `build/surf_ops/direct` using
the same options and independently proves its rails. Its source expresses
three shifts and each comparison separately. The table covers each full
logic unit, including the final operation selection.

| Metric | Direct expressions | Shared logic |
| --- | ---: | ---: |
| Data cells including relays | 6,419 | 3,628 |
| Relays | 3,540 | 2,290 |
| Pulse levels | 26 | 26 |
| Physical launch pairs | 71 | 69 |
| Timing spines | 8 | 4 |
| Total physical cells | 8,473 | 4,781 |
| Occupied cell area (µm²) | 197,879.7824 | 109,887.8912 |
| Estimated maximum occupied interval (ps) | 779.582 | 727.561 |
| Estimated output latency (ps) | 2,762.286 | 2,708.481 |

The [Folded/Narrow inventory](../../../wave-physical/surfing/compile/area.py)
counts transmitters, data and timing cells and receivers. It excludes
registered HD banks, routing and whitespace. The [typical-corner
screen](../../../wave-eda/surfing/transfer/compiled/README.md) estimates
pulse occupancy and output latency from topology. Neither estimate
establishes a legal CPU clock or overlapping-wave timing.
