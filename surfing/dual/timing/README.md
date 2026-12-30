# Compare the dual-issue controller with one shared adder or two ordinary adders

The [dual-issue core](../README.md) can accept two independent ADD or SUB
instructions on one CPU edge. Its original **conventional TT critical path is
4,953 ps** from `commit_data[1]` to `imem_addr[26]`. Both ordinary
adders finish in 4,147 ps. The shared pulse version clears the estimated
interface checks at 5,200 ps. The two versions issue and retire on the
same cycle schedule, so pairing helps both. Sharing the adder costs
about 5% in projected program time and 25% in cell area at these settings.
With a [scoreboard](#scoreboards-and-earlier-source-reads), the shortest
ordinary period is **4,718 ps**. Sharing still requires the same pulse schedule.

These are pre-layout estimates. The [program results](../bench/README.md)
test the issue schedule and the pulse event model. A pulse model can
produce the expected answers even if a mapped controller or clock
generator fails timing. The [earlier extracted adder](../../physical/README.md#what-changed-after-routing)
failed at 760 ps. The tests below use the estimated loads only.

## Critical paths and area

The [timing script](compare.py) maps each controller once with the
arithmetic unit as a black box. It then restores that same set of gates
for each connection. The [ordinary version](fixed.sv) uses one
[carry-select adder](../../../timing/control/ordinary_add.sv) per active
lane. Each computes both the sum and difference with 7, 7, 9 and 9-bit
slices. The [SAT check](proof.sv) evaluates the actual mapped gates
against both 32-bit arithmetic expressions for arbitrary operands and
operation bits.

| Core | CPU flops | TT register cost (ps) | FF register cost (ps) | SS register cost (ps) | Ordinary area (µm²) | Shared area at 5,200 ps (µm²) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| One issue | 1,805 | 4,867 | 2,970 | 21,060 | 91,527 | 132,677 |
| Two issues | 2,415 | 4,953 | 3,060 | 21,471 | 155,353 | 194,130 |

In the [longest dual path](critical.rpt), the first lane forwards
writeback bit 1 to a JALR target alignment check. That check can cancel
a destination. The source comparison then determines whether an older
load still blocks issue. The issue decision selects the next fetch PC.
Each adder path starts at bit 8 of its B operand and ends at bit 30 of
the same lane's MEM result. The one-wide controller is limited by
`lane[0].src_a.select_q[5]` to `imem_addr[31]`.

The [earlier full-width target](before.json) took 6,581 ps from
`decoded[57]` to `direct_target[31]`. Separating the signed high-word
adjustment from the low 21-bit sum shortened the target calculation.
A remaining path from the second store flag to `dmem_wdata[10]` took
3,427 ps plus store setup. Saving the candidate word and three forwarding
flags one stage earlier cut the worst store interface cost to 1,775 ps
before store setup. These comparisons use separate controller maps.

The [maps and per-corner checks](results.json) count 2,533.68 µm² per
ordinary adder. The dual pulse map has 153,353.33 µm² including operand
selection and 32 extra flops that save the older result. Add the
[40,367.47 µm² macro](../../physical/preflight.json) with 65 latches and
32 more flops, then the [409.14 µm² generator](../../../../wave-physical/surfing/burst_clock/dual/README.md).
The one-wide pulse version still clocks the same macro and supplies zero
on the second launch. Area excludes memory, routing, clock distribution
outside the blocks and physical implementation of the delay shunts.

## Scoreboards and earlier source reads

Reading the source fields before decode finishes saves 35 ps without
adding state. The [scoreboard variants](../scoreboard/README.md) also
read the fields early. Compare each with the raw-field row to isolate
the benefit of saving hazard information. The table uses the conventional
TT limit and the 5,200 ps shared-adder estimate.

| Issue logic | Extra flops | Critical path | TT (ps) | Ordinary (µm²) | Shared (µm²) |
| --- | ---: | --- | ---: | ---: | ---: |
| Decoded sources | 0 | `commit_data[1]` → `imem_addr[26]` | 4,953 | 155,353 | 194,130 |
| Raw fields | 0 | `decoded[57]` → `direct_target[22]` | 4,918 | 154,557 | 193,334 |
| Availability | 31 | `decoded[58]` → `direct_target[22]` | 4,795 | 158,108 | 196,885 |
| Multiple writers | 186 | [`decoded[61]` → `direct_target[22]`](owner.rpt) | 4,718 | 164,623 | 203,400 |
| Serialize writers | 186 | `decoded[58]` → `decoded2[111]` | 4,816 | 165,166 | 203,943 |

Relative to raw fields, the 31-bit table gives 2.6% more clock rate
for 2.3% more ordinary cell area. The 186-bit table permits 4.2% more
clock rate for 6.5% more area. Its table reads take up to 3,629 ps
and its updates take 4,575 ps. The branch target now sets the period.
A load takes 4,714 ps, leaving just 4 ps before it becomes the limit.
The [per-corner results](scoreboards.json) include the source selection
and operand capture paths. Each variant remaps the whole controller,
so small differences in unrelated paths can come from mapping.

Serializing writers also adds stalls for repeated destinations.
The other policies keep the same [program schedules](../bench/README.md).
All five clear the estimated 5,200 ps interface checks. At that common
period, shortening the issue logic alone does not improve throughput.

## Memory and clock assumptions

OpenSTA checks the TT map again at FF and SS using [these constraints](paths.tcl).
Clocks are ideal, with 100 ps transitions and 20 ps uncertainty. External
memory outputs drive 6 fF. Inputs have a 100 ps transition. Read costs add
request delay, 2,500 ps of memory and interconnect service, then response
delay. Stores add 2,500 ps for external setup and interconnect. Dual fetch
requires both adjacent words in parallel, including when PC and PC + 4
cross an aligned fetch boundary. A memory that serializes those reads
would change the cycle counts. External hold times remain unmodeled.

| Core | TT fetch (ps) | TT load (ps) | TT store (ps) | Ordinary TT period (ps) | Ordinary FF period (ps) | Ordinary SS period (ps) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| One issue | 3,278 | 4,129 | 3,801 | 4,867 | 3,560 | 21,060 |
| Two issues | 3,402 | 4,604 | 4,275 | 4,953 | 3,806 | 21,471 |

The conventional periods take the largest register, synchronous reset
or memory cost and assume 50% duty. At FF, loads limit both maps.
The two-issue TT core has 328 ps of internal hold slack. A 4,500 ps
external load instead requires 6,604 ps. The [reference core](../../../timing/surf/l1.json)
uses its original 6,863 ps TT register limit with the same memory model.

## Fit two launches into one CPU cycle

Each CPU edge launches the operand banks. Five local rising edges spaced
about 760 ps apart send the two words and drain the registered macro.
The [selector and save bank](../../control_burst/boundary.sv) switch the
65-bit bus once, keep the second word through drain, then reconnect the
first bank. Edge five saves the older result before the macro output
flops change to the younger result.

| TT CPU period (ps) | First edge (ps) | Older return by (ps) | Younger return by (ps) | Guarded selector reset slack (ps) |
| ---: | ---: | ---: | ---: | ---: |
| 6,200 | 1,548.485–1,550.157 | 5,182 | 5,559 | See below |
| 5,500 | 993.013–993.789 | 4,626 | 5,003 | +267.158 |
| 5,300 | 993.001–993.789 | 4,626 | 5,003 | +67.158 |
| 5,200 | 993.010–993.789 | 4,626 | 5,003 | −32.843 |
| 5,200 with shorter tail | 993.004–993.789 | 4,626 | 5,003 | +103.925 |

The [original generator](../../../../wave-physical/surfing/burst_clock/direct.json)
records a 50% selector fall by 5,729.292 ps. It lacks the 10% fall
measurement used by the [earlier launch generator](../../../../wave-physical/surfing/burst_clock/dual/results.json).
That check reserves 20 ps before the next CPU edge. Shortening the last
four delay loads lets the selector reset within 5,200 ps. The two
5,200 ps cases have the same clock and data arrival estimates.

For the short-tail case, the measured clock drives equivalent loads.
The timing estimate combines those measurements with separate adder and
controller results as follows.

- Both operands reach the macro pins within 577 ps including uncertainty.
  A further 255 ps of required lead sets 832 ps as the earliest first
  clock. The measured 993.004 ps lower bound leaves 161 ps.
- The [TT training](../../physical/measurements/estimated-tt-760-255-train/results.json)
  and [CPU samples](../../physical/measurements/estimated-tt-760-255-cpu/results.json)
  give a projected selector window of 420–569.401 ps after the first
  local edge. The input ramp must start after the 380 ps high phase
  and meet the transmitter and latch checks at the next edge.
  With 53 ps select slew and 19.7 fF per macro input, the guarded
  transition range across all 65 bits is 440.809–546.974 ps.
  Measured high time and spacing narrow the window to 420.015–569.276 ps.
  The second enable reaches the combining NAND at least 45.977 ps
  before the first releases it. Moving select 25 ps in either
  direction breaks a guard.
- The first macro word was stable 2,822.5–3,432.5 ps after launch.
  The fifth edge is four intervals later. With 142 ps of guarded setup,
  transfer to the saved bank has 75 ps of setup and 392 ps of hold
  margin. Its low pulse clears the minimum width by 56 ps.
- Allow 591 ps from the fifth edge to the first MEM bank. Reserve
  550 ps for the macro output flop after that edge and another 418 ps
  to the second bank. The slower path leaves 197 ps at 5,200 ps.
  The latest guarded selector reset at 5,096.075 ps leaves less margin.
  This is a bound at the measured setting. Changing the CPU period
  requires rechecking the clock and the data.

The FF and SS rows cover controller gates only. At FF the selector delay
shrinks, and the burst lacks matched transistor measurements. At SS the
380 ps low phase misses its width requirement by 858 ps. Neither corner
qualifies for a pulse program-time projection.

## Reproduce

Run from `wave-rv32/` with the sibling repositories and Python 3.10+.
The offline checks verify input hashes, recompute timing margins and
reject the original selector reset at 5,200 ps, two mistimed selector
edges and a slow memory.

```sh
python3 -B surfing/dual/timing/compare.py
python3 -B surfing/dual/timing/compare.py --scoreboards
python3 -B surfing/dual/bench/report.py
```

For a fresh map install [Yosys, ABC, OpenSTA and SKY130 HD](../../../../wave-physical/README.md).
The script prints a separate temporary directory for each command.
It contains `controller.v`, `fixed.v`, `pulse.v`, `proof.log` and
per-corner timing reports under each variant. Expect the mapped hashes,
areas and path summaries to match the archives with the listed versions.

```sh
export SKY130HD=/path/to/OpenROAD/test/sky130hd
python3 -B surfing/dual/timing/compare.py --remap
python3 -B surfing/dual/timing/compare.py --scoreboards --remap
```
