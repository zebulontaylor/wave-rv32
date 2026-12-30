# Time the retimed controller with two arithmetic units

The [retimed read ports](../../surfing/README.md#retimed-operand-reads)
reduce the TT register limit from 7,404 ps to 5,893 ps at one-cycle
arithmetic latency. They leave issue, hazards and retirement unchanged.
At a 6,200 ps clock the pulse controller has 307 ps of setup slack and
417 ps of hold slack. A conventional adder in the **same controller
netlist** also fits, with 447 ps of setup slack. These results support
the controller change. They give no evidence of a speed advantage from
surfing in this processor.

## Timing and cell area

The [original constraints](../surf/README.md#clock-and-interface-assumptions)
apply throughout. All maps use the same TT Liberty file for synthesis,
100 ps clock transition, 20 ps uncertainty, a 380 ps high phase and
6 fF loads on external memory outputs. Setup columns give the largest
register path cost in ps. The reference and original rows reuse the
[8,000 ps map](../surf/l1.json). Their register limits are directly
comparable with the shorter-period screens.

| Controller and arithmetic | Flops in map | TT | FF | SS | Estimated cell area (µm²) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reference, five stages | 1,531 | 6,863 | 4,264 | 31,178 | 75,201 |
| Original pulse controller, L = 1 | 1,660 | 7,404 | 4,524 | 31,531 | 124,911 |
| [Retimed pulse boundary, L = 1](l1.json) | 1,772 | 5,893 | 3,637 | 24,887 | 131,222 |
| [Retimed pulse boundary, L = 3](l3.json) | 1,988 | 5,823 | 3,595 | 24,840 | 137,800 |
| [Same gates with carry-select adder, L = 1](fixed.json) | 1,772 | 5,753 | 3,517 | 25,745 | 94,453 |
| [Retimed RTL remapped with ordinary addition, L = 1](conventional.json) | 1,774 | 6,723 | 3,913 | 30,003 | 92,105 |

For the pulse rows, subtract 97 surrogate flops and add the
[registered pulse block](../../surfing/physical/preflight.json) once
using the [original area calculation](../surf/README.md#what-the-mapped-area-includes).
The L = 1 controller map itself occupies 92,796 µm² including surrogate
storage. Its limiting path goes from captured bit 0 through cancellation
of a misaligned load and selection of a JALR operand to PC bit 15.
The array-to-snapshot path takes 1,772 ps. Capture to the launch bank
takes 3,965 ps including both clock offsets. The 65 launch D pins switch
between 538 and 3,644 ps after the clock with up to 44.3 ps of 20–80% slew.

The [fixed comparison](insert.py) uses the L = 1 controller without
remapping it. The `controller.v` digest matches the pulse row's
`mapped.v` digest. The script connects the existing launch and capture
flops through a [four-slice carry-select adder](carry_select.sv).
It keeps the isolation buffers, removes the pulse-specific extra loads
and clock offsets, and times the actual cell loads on ordinary wires.
The adder uses 1,657 µm² and needs 5,622 ps from one register bank to
the other. Decode to the PC-relative target now limits the clock.

An independent [ordinary addition map](registered.sv) also changes the
controller gates during synthesis. The adder needs 6,663 ps. WB to PC
limits the map at 6,723 ps. Comparing only against this slower result
would confuse gate mapping and arithmetic choice.

These are pre-layout estimates with ideal clocks. The scalar macro
clock pin and controller share a nominal rising edge. If the macro's
clock driver adds 232 ps of unmatched delay, the earliest mapped
operand change moves from 538 ps to about 306 ps after that pin's
edge. Matching the clock paths or checking the earlier transition is
necessary to rule out interference with the previous pulse.
The pulse rows omit
the time through the pulse region. Check the
[physical launch and capture measurements](../../surfing/physical/README.md)
separately before using a clock. At L = 1 the register high phase has
89 ps of margin at TT. At SS it fails by 570 ps. At L = 3 the
controller misses a 760 ps period by 5,063 ps at TT. Stretching that
period changes the required pulse capture index.

## Why the controller limits the clock

The [worst TT register path](registers.rpt) starts at captured bit 0.
A misaligned load must stop shadowing an older writer before a JALR
can use that older value as its base. The same cycle then computes
the indirect address and selects the new PC. OpenSTA charges the
following delays, rounded to the nearest picosecond.

| Segment | Last pin | Added ps | Total ps |
| --- | --- | ---: | ---: |
| Local clock offset, clock-to-Q, isolation | `arithmetic.isolate[0].driver/X` | 696 | 696 |
| Load cancellation and forwarding | `_9905_/Y` | 1,375 | 2,070 |
| JALR carry propagation | `_10270_/X` | 2,734 | 4,804 |
| PC selection and drive | `_17553_/D` | 991 | 5,795 |
| Setup and clock uncertainty | PC bit 15 | 97 | 5,892 |

The unrounded cost rounds up to 5,893 ps for the clock bound.
[Other path groups](critical.json) explain why a faster JALR adder
alone has limited value. Decode to the PC-relative target already
needs 5,753 ps. The longest paths from a pending tag and from WB to
the PC need 5,595 and 5,580 ps. Capture to the first tag costs 5,063 ps,
decode to the operand snapshots 4,571 ps and sequential PC increment
3,778 ps. The [later controllers](../control/README.md) move both
targets and branch comparisons, with explicit issue penalties.

The [tuned conventional adder](tuned.json) lowers the synchronous
ADD/SUB cost from 5,622 to 4,063 ps in this same map. The 5,753 ps
decode path still sets the period. Occupied area rises to 95,363 µm².

## Project program times with equal memory service

The example allows 2,500 ps for each external instruction read, data
read and store setup, including interconnect. For each read, add the
request and response costs to the external time. For each store, add the
output cost. The maximum of those three sums and the register cost sets
the period bound. The 2,500 ps assumption leaves all maps register-limited.
At 6,200 ps the retimed pulse controller has 5,416 ps available for
instruction memory, 4,462 ps for loads and 3,292 ps for stores. A 4,500 ps
load would instead require at least 6,238 ps. A real memory also needs
hold checks.

The table multiplies [paired VCS cycle counts](cycles.json) by the
reference's best TT register period of 6,863 ps and the selected
6,200 ps retimed period. The carry-select and pulsed L = 1 versions
use the same schedule. An elapsed-time ratio above one favors retiming.
The [VCS checks](../../tb/rv32_surf.md#compare-the-retimed-operand-reads)
cover both pulse controllers. The adder comparison uses their schedule
and a separate arithmetic proof.

| Program | Reference cycles | L = 1 cycles | Reference µs | Retimed µs | Ratio |
| --- | ---: | ---: | ---: | ---: | ---: |
| Independent | 10,260 | 10,261 | 70.414 | 63.618 | 1.107 |
| Dependent ADDIs | 260 | 516 | 1.784 | 3.199 | 0.558 |
| Mixed | 4,680 | 4,892 | 32.119 | 30.330 | 1.059 |
| C checksum | 1,165 | 1,358 | 7.995 | 8.420 | 0.950 |
| C checksum, four accumulators | 595 | 597 | 4.084 | 3.701 | 1.103 |

## Reproduce

From `wave-rv32/`, check all nine program times and the archived
settings with Python 3.10+. The last command rejects the 6,200 ps
setting for a slower external memory.

```sh
python3 -B timing/surf/check.py
python3 -B timing/retimed/compare.py
python3 -B timing/retimed/compare.py --read-ps 4500
```

To check a fresh [paired VCS regression](../../tb/rv32_surf.md#compare-the-retimed-operand-reads),
pass its downloaded directory to `compare.py --run build/vcs/run.XXXXXXXX`.
It requires the same program image, compiler, source hashes and cycles.

To remap, use the [original synthesis prerequisites](../surf/README.md#reproduce).
The Yosys proof checks all 65 input bits of the carry-select control.
Each mapping command writes its own `build/timing/retimed-*/` directory
with netlists, path reports and a `summary.json`. A completed run can
include failed timing checks.

```sh
export SKY130HD=/path/to/OpenROAD/test/sky130hd
yosys -s timing/retimed/adder.ys
python3 -B timing/retimed/testmap.py l1
python3 -B timing/retimed/testmap.py l3
python3 -B timing/retimed/testmap.py conventional
python3 -B timing/retimed/insert.py
```

For the [path breakdown](critical.py), supply the output directory of
`testmap.py l1`. To compare the tuned scalar adder, supply the output
of `insert.py` followed by the [fully tuned conventional map](../control/README.md#reproduce).

```sh
python3 -B timing/retimed/critical.py build/timing/retimed-l1.XXXXXXXX
python3 -B timing/retimed/tuned.py build/timing/retimed-fixed.XXXXXXXX build/timing/standard.XXXXXXXX
```
