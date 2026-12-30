# Measure dual issue, retirement and pulse overlap

The [dual-issue core](../README.md) keeps up to **six issued instructions**
awaiting retirement. **Two arithmetic instructions** can occupy its one
adder at the same instant. The [scoreboard variants](../scoreboard/README.md)
change how the CPU detects conflicts. Keeping a reservation for every
writer preserves the schedule of the original six destination comparisons.
Serializing writes to the same register costs 1,152 extra clocks on
the repeated-write test.

## What fits in six slots

Each instruction counts from its EX issue edge up to, but excluding,
its retirement edge. This interval lasts three clocks on both issue
widths and two on [the five-stage reference](../../../README.md#cpu-contract).
The mean includes pipeline fill and drain through the final retirement.
Each run starts from reset with its own copy of instruction and data
memory. Both instruction words are available together. Data memory
accepts one request per cycle without wait states.

| Program | Retired | Reference clocks | One-wide clocks | Dual clocks | Serialized clocks | Dual IPC | Dual mean in flight | Dual peak | Pairs using both pulses |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Independent | 10,256 | 10,260 | 10,261 | 5,133 | 5,133 | 1.998 | 5.994 | 6 | 5,120 |
| Eight accumulators | 1,032 | 1,036 | 1,038 | 523 | 524 | 1.973 | 5.920 | 6 | 516 |
| Dependent chain | 256 | 260 | 516 | 516 | 771 | 0.496 | 1.488 | 2 | 0 |
| Mixed | 4,347 | 4,680 | 4,892 | 3,099 | 4,340 | 1.403 | 4.208 | 6 | 392 |
| C checksum | 775 | 1,165 | 1,358 | 1,165 | 1,165 | 0.665 | 1.996 | 5 | 193 |
| C checksum, four sums | 493 | 595 | 597 | 497 | 499 | 0.992 | 2.976 | 6 | 101 |
| Repeated writes | 896 | 1,028 | 1,157 | 709 | 1,861 | 1.264 | 3.791 | 6 | 320 |

One-wide uses `DUAL=0`. The dual column applies to the original,
raw-field, compact availability and multiple-writer designs. Serialized
uses `SERIAL_WAW=1`. All columns run identical instruction images.
IPC counts every retirement. The [saved counters](results.json) also
give useful IPC and occupancy, excluding faults and discarded ALU writes
to x0. This filter still counts a nonzero register write that a later
instruction overwrites. The independent stream stresses issue bandwidth.
The eight-accumulator test uses every sum in the final store of 4,608.

The [C kernels](../../../tb/rv32_surf_checksum.c) each read 192 words
in address order and store `0x9b3da560`. In `sum4`, 144 pairs split
because both instructions need memory, 96 because an older result blocks
the second instruction, and 51 because the head is a control transfer.
Only two clocks stall on the head. In `dependency`, all 255 adjacent
pairs need the previous result. The reference forwards an ADDI after
one clock. The dual core needs two clocks even when its partner is idle.

## Scoreboard checks

The [bench](rv32_dual_tb.sv) records the live writer mask or waiting bits
on every edge. The [checker](run.py) executes each program sequentially
with the [RV32 interpreter](../../../tb/rv32_surf.py), predicts availability
by register and checks both issue slots, forwarding choices, arithmetic
returns, redirects, requests and ordered retirement. A separate reset
interrupts a producer and a store before the store can change memory.

In `waw`, the first two pairs both write x1 twice. A misaligned load
to x1 takes a fifth reservation and temporarily hides the previous
writer. The reader must recover that older value when alignment cancels
the load. A later pair places a second bad load behind a write to x1.
Each of 64 repetitions stores the difference 99 at byte address 4.

The first [writer trace](results.json) shows the live x1 mask growing
from `000011` to `001111` to `111101` on edges 3–5. Its low bit is
the younger EX slot. On edge 7 the load loses its reservation while
the two older writes of 1 and −1 retire in order. Edge 8 issues ADD
and SW with −1 available. Edge 10 stores that value at address zero.

Serializing the writes eliminates the overlap and splits 384 candidate
pairs on destination conflicts. The 31-bit availability table tracks
only the latest producer's readiness. It needs at most three waiting
registers at once on these programs and uses the regular forwarding
comparisons to recover hidden values.

## Follow two pulses through one adder

The first arithmetic pair in `independent` issues on edge 11 and retires
on edge 14. At PC 64, `0xffffffff + 1` produces zero. At PC 68,
`0 - 1` produces `0xffffffff`. The 5,200 ps [event model](../../control_burst/early.py)
records these times relative to the issue edge.

| Time (ps) | Event |
| ---: | --- |
| 1,000 | First local rising edge |
| 1,499 and 1,501 | The 65-bit selector bus holds the older word and then the younger word |
| 1,509 | All transmitter pairs encode the older operand |
| 1,760 | Second local rising edge |
| 2,269 | All transmitter pairs encode the younger operand |
| 2,356 | The younger word is at TX while the older word is at logic level 8 |
| 2,874 | The first receiver input for the older word rises |
| 3,203 | Its last receiver input falls |

Both words are in transit for 605 ps before any older receiver input
fires. Including the older receiver pulse extends the overlap to 934 ps.
The checker evaluates all 89 level-8 values from the older operand using
the [Boolean graph](../../exec/graph.json) and checks all 65 transmitter
values against the younger one. The selector probes sample 1 ps before
and after the modeled handoff. They cannot resolve analog glitches.

Across all 13 programs, 11,945 issue edges accept a pair. Of those pairs,
7,039 send two instructions through the adder, 7,036 with distinct
packed operands and 6,200 with two useful instructions. The count excludes
dummy slots and the three repeated drain pulses. It includes launches
whose addresses later fault. The [results](results.json) include three
consecutive pairs and their absolute times for each CPU period.

## Project program time

Multiply the measured clock count by the [mapped TT period](../timing/README.md).
For the four-sum checksum, the reference takes an estimated 4,083.5 ns.
The dual controller with two ordinary adders takes 2,461.6 ns at
4,953 ps. Sharing one pulse adder takes 2,584.4 ns at 5,200 ps.
These correspond to 47.0, 78.0 and 74.3 million input words per second.
The issue schedule explains the improvement over the reference.
The two ordinary adders finish the same number of cycles sooner.

The [scoreboard timing screen](../timing/README.md#scoreboards-and-earlier-source-reads)
changes the projection even when the instruction schedule stays fixed.
With two ordinary adders, reading raw register fields gives 78.6 million
words per second on the same checksum. The compact table raises this
to 80.6 million and the multiple-writer table to 81.9 million. With
the shared adder at the same 5,200 ps setting, all three need 497 clocks.

The projections assume 2,500 ps memory service and use the same
[reference map](../../../timing/surf/README.md). The ordinary adder
comparison uses the proven cycle contract. The pulse runs check fitted
digital delays at 6,200, 5,500 and 5,200 ps for the original controller,
and at 5,500 ps for the [scoreboards and raw-field control](../scoreboard/README.md).
Other eligible points printed by the report extrapolate that schedule.
The [extracted arithmetic circuit](../../physical/README.md#what-changed-after-routing)
failed its earlier electrical tests. These projections do not establish
a routed processor clock.

## Reproduce

From `wave-rv32/`, use Python 3.10+ for the saved comparison and
negative checks. The tests change an owner bit, retirement data, memory
data, pulse time, graph value and selector operands. They also insert an
unexpected store and remove a pulse observation.

```sh
python3 -B surfing/dual/bench/test_trace.py
python3 -B surfing/dual/bench/report.py
```

For fresh traces, use [the CAE launcher](../../../../wave-lab/README.md#run-vcs-on-cae)
and a local Clang and LLD with RV32I support. In Bash, run the following
commands in order. Each command prints a separate `build/vcs/run.*/`
directory with `summary.log`, `dual.json` and per-core logs.

```sh
(
    for target in dual dual-pulses dual-early-pulses dual-short-pulses \
                  scoreboard scoreboard-pulses busy busy-pulses
    do
        ../wave-lab/scripts/cae.sh "wave-rv32-$target" || exit "$?"
    done
)
```

Pass the eight directories in that order to
`python3 -B surfing/dual/bench/report.py --logs`. The report checks
the snapshot hashes and compares each cycle's events across runs.
It compares issue, arithmetic, memory and retirement even between
designs with different internal probes. The run-specific checker
verifies the probes separately. Add `--write` to replace the archive
after changing a source or compiler.
