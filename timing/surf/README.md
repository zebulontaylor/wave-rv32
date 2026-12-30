# Time the RV32 controller and the arithmetic boundary

Use this screen to check whether the control paths, bypasses and memory
ports can keep up with a proposed pulse period. The [CPU regression](../../tb/rv32_surf.md)
counts cycles. The [transistor experiment](../../surfing/physical/README.md)
checks a separate arithmetic circuit. Neither measures the clock of an
integrated layout.

**A one-cycle receiver is the plausible match for this controller.**
At TT the [one-cycle screen](l1.json) leaves 596 ps of register setup
slack at 8,000 ps and 417 ps of hold slack. At that spacing only one arithmetic
wave is in flight. The [three-cycle screen](l3.json) misses setup by
5,788 ps at 760 ps. Stretching that clock to fit the controller while
keeping the three-cycle capture index would let newer words reach the
receiver before the scheduled sample.
The [retimed comparison](../retimed/README.md) moves both operand reads
into decode and tests the same arithmetic interface at 6,200 ps.

## Register and pulse limits

The setup columns give the minimum period implied by each mapped
register path in ps. They exclude the pulse region and external memory.
All rows use the plain flip-flop mapping. The reference netlist is
identical in both comparisons.

| Controller | Flops | TT setup | FF setup | SS setup | Worst hold (ps) | Sequential area (µm²) | Cell area (µm²) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Reference | 1,531 | 6,863 | 4,264 | 31,178 | 259 | 30,649 | 75,201 |
| Surfing, L = 1 | 1,660 | 7,404 | 4,524 | 31,531 | 259 | 33,232 | 86,485 |
| Surfing, L = 3 | 1,872 | 6,548 | 4,182 | 28,576 | 259 | 37,476 | 93,304 |

At TT with a 380 ps high phase, the L = 1 clock has 89 ps of high
margin. The L = 3 clock at 50% duty has 56 ps of low margin. Both
register maps pass the electrical limits at TT and FF. At SS, even the
8,000 ps period misses setup and the clock runs 570 ps short on high
width. No setting here establishes a common clock across corners.

## Where the time goes

Each number below is the TT register setup cost in ps, including the
clock offsets. The L = 1 critical path starts at the register
holding a read-port address and ends at PC bit 6. L = 3 is limited by
capture bit 0 to PC bit 31. That low address bit can cancel a
misaligned load, changing which older value a jump sees. The comparison
includes both the alignment and forwarding logic.

| Path | L = 1 | L = 3 |
| --- | ---: | ---: |
| Any register to the launch bank | 5,194 | 4,798 |
| Captured result to launch | 4,494 | 4,665 |
| Pending tags to launch | 4,241 | 4,396 |
| WB to launch | 3,998 | 4,253 |
| Register-file data to launch | 3,151 | 3,268 |
| Any register to the newest tag | 6,847 | 5,979 |
| Captured result to next PC | 6,996 | 6,548 |

**Forwarding before capture cannot recover the missing cycle at 760 ps.**
For a launch at edge n, the nominal receiver updates at 2,100 ps.
Even ignoring the 255 ps launch advance, the edge at n + 3 is only
180 ps later. The current upper-bit path alone needs about 2,038 ps
after Q. To estimate that cost, remove the capture clock delay,
clock-to-Q and launch advance from the worst bit 2–31 path
(`data_feedback` in [the report](l3.json)). This optimistic comparison
assumes a correct, already selected source with the same drive and
leaves out any new validity or hold checks.

The [initial electrical trial](../../surfing/physical/measurements/estimated-tt-760-152-train/timing.json)
illustrates the issue independently. The latest receiver D transition
finished about 2,203 ps after launch, including the local capture clock
delay in the reported timing reference. An input phase of −255 ps
would need the next launch word by 2,025 ps. The original −152 ps
phase already failed a transmitter guard. The processor therefore
only consumes registered returns.

## Memory and program throughput

At 8,000 ps TT the instruction read has 7,245 ps and a load has
6,363 ps left for external logic and wiring. The screen subtracts
both the request and response legs from the period, charging the
20 ps guard on each leg. The store address, data and enable paths
consume up to 2,955 ps before external setup and wiring. A real
memory still needs independent early and late checks. At 760 ps
even the two controller legs of a data read exceed the period by
843 ps.

The [same C checksum](../../tb/rv32_surf.md#cycles-and-stalls) takes
597 cycles with four accumulators and L = 1, against 595 cycles for
the reference. A dependent chain of 256 ADDIs needs 516 cycles,
against 260. Input buffering can group independent instructions into
a burst. A single-issue front end still supplies at most one useful
operation per processor clock, and a dependent instruction has to
wait for each operand’s youngest matching producer.

## Reproduce

From `wave-rv32/`, use Python 3.10+, Yosys with ABC, OpenSTA (`sta`) and
the [SKY130 HD Liberty files](../../../wave-physical/README.md).

```sh
export SKY130HD=/path/to/OpenROAD/test/sky130hd
python3 -B timing/surf/screen.py --plain-dff --drive --latency 1 \
    --period-ps 8000 --high-ps 380 --advance-ps 255 --capture-ps 215
python3 -B timing/surf/screen.py --plain-dff --drive --latency 3 \
    --period-ps 760 --high-ps 380 --advance-ps 255 --capture-ps 215
python3 -B timing/surf/screen.py
```

Each command maps the reference (`PIPELINED_SLL=0`) and surfing controller
at TT and analyzes the same netlists at TT, FF and SS. The script prints a
fresh directory under `build/timing/`. Open `summary.json` for source and
library hashes, settings, areas, path delays and violation counts.
Each core has `mapped.v`, `map.ys`, `stats.json` and a directory per corner.
The timing reports name the launch and capture cells. `launch.tsv` lists
the arrival and slew bounds of all 65 macro inputs. A completed run can
contain rejected settings. Check `register_slack_ps`, the register path
hold slack, pulse widths, external budgets and the electrical reports.

For an offline check of the archived input hashes, timing arithmetic,
expected failures and combined area, run `python3 -B timing/surf/check.py`.
It reads the saved reports without invoking the synthesis tools.

## What the mapped area includes

[The boundary model](boundary.sv) keeps a 65-bit launch bank, a 32-bit
capture bank and validity tracking. Yosys exposes the transmitter and
stored-result ports and removes the pulse region before mapping. The
cycle graph's internal delay registers contribute no area or timing.
The [physical block](../../surfing/physical/preflight.json) already
includes the launch latches, capture flops, transmitters, receivers and
local pulse clocks. For an approximate combined cell area, remove the
97 surrogate `dfxtp_1` cells at 20.0192 µm² each and add the physical
block's 40,367.4656 µm² once. This gives 124,911 µm² at L = 1
and 131,730 µm² at L = 3, before routing and global clock distribution.

## Clock and interface assumptions

The [OpenSTA constraints](paths.tcl) use ideal clocks, 100 ps clock
transition, 20 ps setup and hold uncertainty and a 6 fF load on each
external memory output. The two pulse settings use a 380 ps high phase.
The narrow-high test checks both phases of every mapped flop. The
reported pulse margin is the raw Liberty margin before distribution
error. The mapping omits a clock tree, routing, process variation within
a die, external memories and a physical connection to the macro.

The input timing proxy requires D to arrive before a clock advanced
255 ps, including the proxy's flop setup time. The real interface has
a [transparent-low latch behind an input inverter](../../../wave-physical/surfing/compile_io/README.md#what-the-compiler-adds).
Its transmitter must see a stable input when the assist pulse arrives.
The surrogate clock advance models the input deadline. The actual latch
timing and the previous pulse's tail still require electrical checks.
The `transmitter` report shows the surrogate Q output and does not feed
a second launch bank.

With `--drive`, a `buf_12` drives each input. Its load includes a
surrogate D pin plus 18 fF, about 19.7 fF at TT. That budget includes
the real input inverter's 10.9 fF rising pin capacitance and local wiring.
Each capture Q drives a `buf_2` input plus 4.4 fF to approximate the
6 fF load in the transistor test. At 8,000 ps TT the launch D transitions
span 642–4,873 ps after the previous clock, with 20–80% slew of
29.2–47.1 ps. The nominal input ramp is 48 ps between those thresholds.
The command delays the capture clock by 215 ps, close to the observed 214.3 ps TT clock insertion. Late
capture reduces the time available to forward a result.

The `receiver` path treats the stored result as an external input with
zero arrival delay. Its hold slack describes how long the macro must
retain the old word after the root edge. At TT the reported −200 ps
requires a new transition no earlier than 200 ps after the edge. The
−73 ps setup cost allows the old word to settle up to 73 ps after that
edge. Check these requirements against the pulse data separately.

## Electrical control

The [unbuffered control](control.json) uses the original mapping choices
and a 10 ns, 50% duty reference clock. On the surfing controller, one
register-file enable drives 32 enabled flops. Each corner reports 924 slew and
28 capacitance violations. At TT the worst slew reaches 3.102 ns for a
1.484 ns limit. `--plain-dff` expands the enables into
feedback multiplexers so ABC can buffer their fanout. Apply the same
option to both cores before comparing the clock or area. The
`max_slew.rpt`, `max_capacitance.rpt` and `max_fanout.rpt` files list
violations of limits present in the libraries.
