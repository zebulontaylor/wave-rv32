# Share one surfing adder between two operations

[`rv32_surf_pair`](pair.sv) accepts two independent 32-bit additions
or subtractions on a slow CPU edge. Both answers are available before
the next one. It uses the [registered scalar graph](../exec/README.md)
twice, one 760 ps interval apart. Both words are in flight together
inside the same 1,093 gates. There are three more clocks to drain the
pipeline. The second input stays on the bus during all three.

[`rv32_surf_burst`](rv32_surf_burst.sv) uses this unit for fetch and
execution in a single-issue core. It retires **0.132519 instructions/ns**
across the 16 control programs at an assumed 6.2 ns CPU period. At the
same period the [retimed core](../../timing/retimed/README.md) retires
**0.138401 instructions/ns**. Sharing removes a second physical adder
from the [separate-target design](../control/CORE.md). It costs an
extra cycle when a taken transfer has another instruction to fetch.
The [dual-issue core](../dual/rv32_surf_dual.sv) instead connects both
operand slots to instructions.

## Follow a pair through the controller

* A normal CPU edge starts `pc + 4` for fetch. If EX issues an ADD,
  SUB, AUIPC, load or store at that edge, the second word computes
  its result or address. The core saves both second operands and the
  subtract bit after forwarding, so the mux sees stable data. Decode,
  comparisons, shifts, bitwise operations and hazard checks use ordinary
  logic.
* For a taken aligned branch or jump, `kill` invalidates younger work.
  While fetch is invalid, the PC register holds the issuing instruction's
  PC. Word 0 then gives the JAL or JALR link. Word 1 adds the offset to
  the issuing PC or forwarded JALR base. The controller checks alignment
  with a two-bit sum at issue, ignoring JALR bit 0. A fault suppresses
  both the redirect and the register write.
* On the next CPU edge, `redirect_pending` selects the returned target,
  with bit 0 cleared. A jump saves the link in the existing MEM tag.
  Ordinary arithmetic and addresses use the same tag's result field.
  The receiver has fixed latency. Validity comes from the issuing tag.
* A stall holds fetch and decode. No new arithmetic request is accepted.
  Old operand bits can recirculate on idle slots, and the pulse model
  runs through reset. Synchronous reset clears the pending redirect,
  pipeline validity and second operands. Consumers ignore unowned results.

## Interpret the pulse model

Use the same `rv32_surf_pair` port list for either core. Supply both
`{sub, b, a}` words from registers and qualify each result with the
corresponding controller valid bit. Without `RV32_TIMED_BURST`, the
pair is a combinational arithmetic oracle for checking the CPU schedule.
With that define, [generate.py](generate.py) instantiates a single
calibrated pulse graph with the following event schedule. Times are ps
from the CPU rising edge. Both clock high times are 380 ps.

| Time | Event |
| ---: | --- |
| 1,295 | Sample first operands at the macro pins |
| 1,550 | Launch word 0 |
| 1,570 | Start selecting word 1, with 480 ps modeled mux delay |
| 2,310 | Launch word 1 |
| 2,906 | Check all word 1 TX rails and all 89 word 0 level-8 pairs together |
| 3,070 | Repeat word 1 |
| 3,830 | Repeat word 1 and clock the receiver for word 0 |
| 4,590 | Save the old receiver Q, repeat word 1 and clock the receiver for word 1 |
| 4,950 | Saved word 0 visible |
| 5,140 | Word 1 visible at macro Q |
| 5,729 | Release select |
| 6,200 | CPU consumes both answers |

The model delays the receiver clock 215 ps and its output 335 ps.
A 32-bit bank clocked on all five local edges saves the previous answer
on the fifth. The CPU samples only after both results settle. The
[earlier schedules](early.py) advance the first edge to 1,000 ps and
adjust the gap between bursts for dual issue. They use the same graph
and local pulse spacing. VCS checks stability 255 ps before each pulse,
both requested input words, simultaneous dual-rail activity and the two
returned sums. The delay statements model the clock and data interface.
The [electrical bench](physical/README.md) drives that interface with
transistors.

## Count the work that reaches retirement

The timed CAE run observed 30,349 overlapping pairs including the
reset and cancellation tests. [usage.py](usage.py) follows each
returned PC through stalls and flushes to the retired instruction it
fetched. It counts a second result only for an actual register write
to a nonzero destination, a successful memory access or a target whose
fetch retires. An aligned jump with a live link can use both results.
The three drain words earn no credit.

| Program | Retired | Retimed cycles | Shared cycles | Both results used | Shared retired/ns |
| --- | ---: | ---: | ---: | ---: | ---: |
| independent | 10,256 | 10,261 | 10,261 | 9,596 | 0.161212 |
| dependency | 256 | 516 | 516 | 0 | 0.080020 |
| mixed | 4,347 | 4,892 | 5,029 | 1,483 | 0.139417 |
| sum4 | 493 | 597 | 646 | 299 | 0.123090 |
| jump | 256 | 771 | 1,026 | 255 | 0.040244 |
| indirect | 257 | 773 | 1,028 | 255 | 0.040323 |
| [All 16 programs](usage.json) | 24,918 | 29,039 | 30,328 | 13,250 | 0.132519 |

Of the 13,250 pairs, 12,724 combine a sequential PC with execution
and 526 combine a link with its target. Another 13,354 cycles use one
answer and 3,724 use neither. Total time at 6.2 ns is 188.034 µs,
including stalls and flushes, versus 180.042 µs on the retimed core.
These times exclude reset between programs.

## Read the timing and storage estimates

The [TT map](tt.json) includes the [operand selector, saved-result
bank and isolation buffers](boundary.sv). The clock generator and
registered arithmetic graph are separate macros. [OpenSTA](paths.tcl)
uses ideal clock distribution, 20 ps uncertainty, a 19.7 fF input
load per adder bit and 6 fF memory pins. Memory and route delays
remain outside this estimate.

| Path | Budget (ps) | Cost (ps) | Spare (ps) |
| --- | ---: | ---: | ---: |
| Slow register paths, including forwarding to the second operands | 6,200 | 4,975 | 1,225 |
| Operand registers through first select | 1,295 | 669 | 626 |
| First macro Q to saved D, launch to fifth edge | 3,040 | 2,822.5 + 142 | 75.5 |
| Fifth edge through the saved bank to PC or MEM | 1,610 | 846 | 764 |
| Second macro Q to PC or MEM | 1,060 | 826 | 234 |

The [nominal TT760 measurements](../physical/README.md) place the
first output in a common stable interval of 2,822.5–3,432.5 ps
after launch. This leaves 392.5 ps after the saved-bank edge.
The [direct selector](../../../wave-physical/surfing/burst_clock/direct.json)
starts about 20 ps after launch. Its two trees enable the new word
before dropping the old one. The guarded STA estimate places the mux
transition 442–547 ps after the root, inside a projected 420–569.401 ps
window. That window assumes the nominal data ramp and measured latch
and transmitter margins. The first extracted route fails electrical
checks, so these are pre-layout budgets.

The map assigns all 1,711 flops to groups. The register file has 1,024
bits, PC 32, decode and EX 172, two tags 212, commit 103, snapshots and
matches 70, second operands 65, saved first answer 32 and pending redirect
one. The first operands reuse PC and constants. The 32 receiver flops
inside the arithmetic macro are included in its area separately.

The projected occupied cell area is 90,630.672 µm² for the controller
and selector, 40,367.4656 µm² for the [registered adder](../physical/preflight.json)
and 431.664 µm² for the clock circuit, totaling **131,429.802 µm²**.
For the [two-adder target map](../../timing/control/target.json), removing
193 proxy flops at 20.0192 µm² each and adding two registered adders
gives **172,915.840 µm²**. Both estimates exclude the global clock tree,
trim capacitor area, placement whitespace and memories.

## Reproduce

From `wave-rv32`, run the offline checks against the saved program
image, generated RTL, arithmetic profile and TT reports.

```sh
python3 -B surfing/control_burst/generate.py
python3 -B surfing/control_burst/usage.py
python3 -B surfing/control_burst/screen.py
```

For a fresh TT map, set `SKY130HD` to the directory containing
`sky130_fd_sc_hd__tt_025C_1v80.lib`. The timing command leaves the
Yosys and OpenSTA reports under `build/timing/control-burst.*`.
Run both [CAE regressions](../../tb/rv32_surf_control.md) and use the
retrieved pulse run to verify the schedule and coverage.

```sh
python3 -B surfing/control_burst/screen.py --remap
../wave-lab/scripts/cae.sh wave-rv32-burst
../wave-lab/scripts/cae.sh wave-rv32-burst-pulses
python3 -B surfing/control_burst/usage.py --run build/vcs/run.ID
```
