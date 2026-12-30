# Compare the execution controllers at a common memory latency

The [Fast controller](../../surfing/ops/CORE.md) uses three pulse
graphs. Its register paths need **4,257 ps** at TT. The same controller
with all three operations implemented in conventional gates needs
**4,152 ps**. Both admit a 4,600 ps trial on the mapped paths. At that
period both take the same time per program. The pulse result excludes
propagation inside each macro, so it cannot establish a working chip
frequency.

## Find the critical path of the conventional core

All three [conventional maps](standard.py) use the Fast pipeline,
the same 1,918 registers, the same control gates and the same
[logic function](../../surfing/ops/reference.sv). The arithmetic
modules sit between the existing launch and receive banks. Each map
retains the launch drivers and isolation buffers. The macro
loads, macro ports and local clock offsets are removed. No pulse
regions remain. The controller has no timing exceptions for
potentially unsensitizable paths.

| Conventional map | Scalar ADD/SUB ps | Target ADD ps | Logic ps | TT limiting path | Area µm² |
| --- | ---: | ---: | ---: | --- | ---: |
| [Four 8-bit slices](standard.json) | 5,622 | 4,514 | 2,313 | [Subtract select → result bit 27](standard.rpt) | 100,499 |
| [Tuned scalar](scalar.json) | 4,063 | 4,514 | 2,313 | Target input bit 40 → result bit 31 | 101,409 |
| [Both adders tuned](tuned.json) | 4,063 | 3,620 | 2,313 | [MEM source selection → saved target bit 1](tuned.rpt), 4,152 ps | 101,467 |

The [adder sweep](../ordinary/README.md) tests multiple slice widths.
The [tuned scalar](ordinary_add.sv) computes addition and subtraction
in parallel and selects the result. The [target adder](../ordinary/target.sv)
only needs addition. In the tuned map `bypass[1].slot[9]` selects
the valid return for the MEM instruction. That affects whether its
destination is available for forwarding, whether EX can issue and
whether to save a target in `ctrl_saved[1]`. The path takes 4,061 ps
through the destination D pin plus 91 ps setup and uncertainty.
Decode to the operand snapshot takes 4,113 ps, WB to saved target
4,105 ps and scalar arithmetic 4,063 ps. Speeding up just the longest
path leaves only 39 ps to the next one.

The earlier [five-stage CPU](../surf/l1.json) has a different schedule.
Its worst register path is WB destination bit 3 to PC bit 31 at
6,863 ps. The [retimed single-cycle adder controller](../retimed/README.md)
gets to 5,753 ps with conventional gates. Its limit is decode to the
PC-relative target even with the [faster scalar adder](../retimed/tuned.json).

## Which changes reduce the clock bound

All costs are picoseconds using the [common clock and I/O assumptions](../surf/README.md#clock-and-interface-assumptions).
TT is 25 °C at 1.80 V, FF is −40 °C at 1.95 V, SS is −40 °C at
1.40 V. The three corner columns give register costs. The final column
also includes external memory service. The 380 ps clock high phase
leaves 89 ps at TT and 167 ps at FF. It **fails by 570 ps at SS**.
Stretching the low phase alone cannot fix that failure.

| Controller | Pulse units left outside STA | TT | FF | SS | TT with memory |
| --- | --- | ---: | ---: | ---: | ---: |
| [Target](target.json) | Scalar and target | 6,038 | 3,994 | 24,310 | 6,038 |
| [Target with conventional target](target-fixed.json) | Scalar | 5,765 | 3,727 | 24,013 | 5,765 |
| [Ops](ops.json) | Scalar, target and logic | 4,594 | 2,990 | 18,866 | 5,408 |
| [Ops with conventional target and logic](ops-fixed.json) | Scalar | 4,514 | 2,710 | 19,236 | 5,408 |
| [Fast](fast.json) | Scalar, target and logic | 4,257 | 2,693 | 17,583 | 4,257 |
| [Fast with conventional target and logic](fast-fixed.json) | Scalar | 4,514 | 2,669 | 19,236 | 4,514 |
| [Fast, conventional and tuned](tuned.json) | None | 4,152 | 2,516 | 17,709 | 4,152 |

Moving [branch and jump targets](../../surfing/control/CORE.md)
off the local carry chain still leaves 6,038 ps from scalar capture
bit 0 to the target launch bank. The branch decision can prevent a
new launch. Ops also moves the comparison to a graph. Its static limit
of 4,594 ps runs between the target receive and launch banks. The
scalar-to-target path is close at 4,570 ps. [Mapped gate checks](../../formal/path_check/README.md)
block both paths in settled states but do not rule out transients.
The screen keeps both paths. A store imposes a higher
bound because the register file still drives the data bus late in MEM.

Fast [prepares stores earlier and records alignment at issue](../../surfing/ops/CORE.md#stage-the-store-data-earlier).
Its [longest register path](fast.rpt) now runs from the MEM source
selector to target launch bit 62. WB to target takes 4,210 ps and
scalar-to-scalar feedback takes 2,159 ps. The control work still
matters even when the data calculation is entirely outside STA.

Each read allows 2,500 ps for external memory and wiring, plus the
two measured CPU legs. A store needs the CPU output delay plus the
same 2,500 ps. Take the maximum of these three constraints and the
register cost. Ops requires 2,908 + 2,500 = 5,408 ps for a store.
Fast needs 1,371 + 2,500 = 3,871 ps for a store, 1,371 + 247 + 2,500
= 4,118 ps for a load and 464 + 328 + 2,500 = 3,292 ps for fetch.
With conventional adders and logic, the load constraint drops to
4,022 ps. Memory setup and hold still need verification with an actual
memory.

At the [4,600 ps TT trial](fast-clock.json) the Fast controller has
343 ps setup and 417 ps hold slack. The tuned conventional core has
448 ps setup and 417 ps hold slack. Neither has a TT maximum slew,
capacitance or fanout violation. With the pulse interface, each
transmit bank has 255 ps of clock advance and each receiver has
215 ps delay. Relative to the preceding rising edge, the launch
data pins have these mapped windows.

| Bank | Earliest ps | Latest ps | Maximum 20–80% slew ps |
| --- | ---: | ---: | ---: |
| Scalar | 614 | 3,287 | 48 |
| Target | 598 | 3,923 | 43 |
| Logic | 683 | 3,166 | 43 |

These pre-layout maps assume ideal clocks and exclude internal routing.
The [scalar and target hardware](../../surfing/physical/README.md)
and [logic graph](../../surfing/ops/LOGIC.md) require separate
electrical checks. The [4,600 ps scalar pair](../../surfing/physical/measurements/estimated-tt-4600-255-pair/timing.json)
and [timing profile](../../../wave-eda/surfing/transfer/backannotate/fast4600_profile.json)
cover the scalar circuit in isolation. A delay added to the macro clock alone reduces
the earliest data margin. A matching clock tree, both data extremes,
the pulse train and capture conditions all matter.

## Account for storage and area

The [Q-pin count](state.json) assigns each mapped Fast flip-flop
exactly once. Ops uses the same groups except the 33 store bits.
The cycle model's internal graph timing cuts are absent.

| Role | Fast bits |
| --- | ---: |
| Register file, including 32 bits for x0 | 1,024 |
| Fetch PC | 32 |
| Decode and execute | 65 + 107 |
| Two in-flight tags and WB | 150 + 103 |
| Operand snapshots and source matches | 64 + 6 |
| Saved target, redirect flags and return valids | 31 + 3 + 6 |
| Store candidate and WB select | 33 |
| Scalar, target and logic launch/receive proxies | 97 + 96 + 101 |
| Total | 1,918 |

The CPU has 992 writable register-file bits. Each 75-bit tag carries
a valid bit, PC, full instruction, destination and five control bits.
The commit interface exposes instruction and PC, so those values
survive through WB. Target bit 0 is always ignored. The target
subtract control is tied low. Logic pin names identify the operands
even where the graph and timing model pack them in different orders.

The Fast controller map is 92,419 µm². For a first-order occupied-cell
estimate, remove 193 surrogate flops at 20.0192 µm² each, add two
[registered scalar blocks](../../surfing/physical/preflight.json)
at 40,367.4656 µm² each and add the [unregistered logic cells](../../surfing/ops/logic_stats.json)
at 109,887.8912 µm². The 101 logic interface proxies stay in this
estimate. That gives about **279,178 µm²** versus **101,467 µm²**
for the tuned conventional gate map. Neither includes memory, floorplan
whitespace, global clock distribution or routed interconnect.

## Project paired program times

Multiply the [reference and retimed cycles](../retimed/cycles.json)
and the [matched Ops and Fast cycles](../../tb/rv32_surf_coverage.json)
by the indicated periods. Values are projected microseconds. The
conventional substitution uses the same registered operation timing
and [arithmetic proofs](../ordinary/check.ys). The [VCS regressions](../../tb/rv32_surf_control.md)
check the CPU schedules. The 4,257 ps column is only a controller bound.
The last column applies a common 4,600 ps trial period to both Fast
implementations.

| Program | Cycles, reference / retimed / Fast | Reference 6,863 | Retimed 5,753 | Tuned 4,152 | Pulse bound 4,257 | Trial 4,600 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Independent | 10,260 / 10,261 / 10,261 | 70.414 | 59.032 | 42.604 | 43.681 | 47.201 |
| Dependent ADDIs | 260 / 516 / 516 | 1.784 | 2.969 | 2.142 | 2.197 | 2.374 |
| Mixed | 4,680 / 4,892 / 5,658 | 32.119 | 28.144 | 23.492 | 24.086 | 26.027 |
| C checksum | 1,165 / 1,358 / 1,745 | 7.995 | 7.813 | 7.245 | 7.428 | 8.027 |
| Four accumulators | 595 / 597 / 696 | 4.083 | 3.435 | 2.890 | 2.963 | 3.202 |

A dependent instruction waits for a registered result. Conditional
branches wait two clocks for comparison, even when untaken. That
explains why faster clocks can still lose to the five-stage core on
dependent ADDIs and why a checksum with four independent accumulators
has a different outcome from the single chain.

## Reproduce

Run from `wave-rv32/`. Python 3.10+ checks the controller inputs,
maps, summaries, archived reports and all nine paired schedules.
The second invocation rejects the 4,600 ps setting for slower memory.

```sh
python3 -B timing/control/check.py
python3 -B timing/control/check.py --memory-ps 3000
```

Use the [synthesis prerequisites](../surf/README.md#reproduce).
Every timing command prints a new output directory in `build/timing/`.
Replace each `XXXXXXXX` with the corresponding run suffix.
`--fixed` replaces the target and, when present, the logic graph.
Only `standard.py` also replaces the scalar pulse interface.

```sh
export SKY130HD=/path/to/OpenROAD/test/sky130hd
yosys -s timing/retimed/adder.ys
yosys -s timing/ordinary/check.ys
python3 -B timing/control/map.py
python3 -B timing/control/map.py --fixed
python3 -B timing/control/map.py --ops
python3 -B timing/control/map.py --ops --fixed
python3 -B timing/control/fast.py
python3 -B timing/control/fast.py --fixed
python3 -B timing/control/state.py build/timing/ops.XXXXXXXX build/timing/fast.XXXXXXXX
python3 -B timing/control/fast_clock.py build/timing/fast.XXXXXXXX
python3 -B timing/control/standard.py build/timing/fast-fixed.XXXXXXXX
python3 -B timing/control/standard.py build/timing/fast-fixed.XXXXXXXX \
  --rtl timing/control/ordinary_add.sv --module ordinary_add
python3 -B timing/control/standard.py build/timing/fast-fixed.XXXXXXXX \
  --rtl timing/control/ordinary_add.sv --module ordinary_add --target timing/ordinary/target.sv
```
