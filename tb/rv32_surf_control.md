# Compare branch and execution timing

From `wave-rv32/`, run `python3 -B tb/rv32_surf_coverage.py` with Python
3.10+ and the sibling checkouts. It checks the [saved source hashes,
events and cycle counts](rv32_surf_coverage.json) against the
[16 program images](../surfing/control_burst/programs.hex.xz).
No compiler or CAE login is needed for this replay.

## Which instructions use the pulse graphs?

The [wide controller](../surfing/ops/CORE.md) routes the result of each
legal instruction through one of two units. A separate adder can launch
a target in the same cycle. The table counts the [eight common programs](rv32_surf.md#cycles-and-stalls)
so that programs added to stress a single path do not dominate the totals.

| Unit | Operations | Launches |
| --- | --- | ---: |
| Scalar | ADD, ADDI, SUB, AUIPC, LW and SW addresses, JAL and JALR links | 13,510 |
| Logic | Three shifts, two comparisons, three bitwise operations, LUI and six branch conditions | 2,750 |
| Target | PC plus offset or forwarded JALR base plus offset | 536 |

Of the 16,270 retirements, ten unsupported words launch neither result
unit. The bench still checks launches for discarded writes to x0 and
operations that fault after execution. For the `useful_classes` counts,
the checker excludes faulting instructions and arithmetic whose only
destination is x0. It keeps every successful memory request and
control transfer, including untaken branches. That leaves **15,262
instructions across 23 operation classes**. Immediate and register forms
share a class when they use the same logic function.

A target launch is additional work. Of 536 candidate calculations,
512 overlap a result launch. A candidate may be discarded if the branch
falls through. The wider design still uses conventional control,
register storage and memory interfaces. The [logic profile](../surfing/ops/LOGIC.md)
extrapolates delays to this graph. It does not certify a 6,200 ps
processor clock. See the [target timing model](../surfing/control/README.md)
and [shared-adder accounting](../surfing/control_burst/usage.py) for their
different clock schedules.

## Where the cycles go

Each row runs the same instructions on the retimed scalar core, the
[dedicated target adder](../rtl/rv32_surf_control.sv), the
[shared burst adder](../surfing/control_burst/rv32_surf_burst.sv)
and the two wider controllers. The `ops` and `fast` event streams match
byte for byte, including forwarding choices. Counts end at the final
retirement, so the redirect of a jump past the image does not delay a
later instruction.

| Program | Retimed | Target | Burst | Ops and fast |
| --- | ---: | ---: | ---: | ---: |
| Independent arithmetic | 10,261 | 10,261 | 10,261 | 10,261 |
| Mixed | 4,892 | 5,029 | 5,029 | 5,658 |
| Four C accumulators | 597 | 647 | 646 | 696 |
| 256 untaken branches | 261 | 261 | 261 | 771 |
| 256 taken branches | 771 | 1,026 | 1,026 | 1,281 |
| 256 JALs | 771 | 1,026 | 1,026 | 1,026 |
| Setup and 256 JALRs | 773 | 1,283 | 1,028 | 1,283 |

A dedicated target adder accepts a branch or JAL when ID advances into
EX. The return can precede a stalled branch decision. An aligned JALR
launches in EX after forwarding its base. Its one extra launch cycle
accounts for the larger JALR penalty. The burst adder computes only
taken targets. It uses the next pair of waves for link and target.
The wider cores wait two clocks for a conditional branch decision
even when it falls through. A dependent shift or Boolean operation
can also wait one more clock for its source.

## Collect fresh comparisons

Use the [CAE prerequisites](rv32_surf.md) and Yosys. Run the commands
from `wave-rv32/`. Each command prints a separate `build/vcs/run.*`
directory. The aggregate check reads these directories in any order.

```sh
for core in control burst ops fast
do
    ../wave-lab/scripts/cae.sh "wave-rv32-$core" || exit "$?"
    ../wave-lab/scripts/cae.sh "wave-rv32-$core-pulses" || exit "$?"
done
```

Each run compares the retimed reference and its candidate against
[sequential execution and an issue model](rv32_surf_control.py). The
bench resets between killing the younger instructions and receiving
a JALR target. A leftover target after reset fails the check.
`control_adversarial` includes signed offset limits, JALR sums with
each combination of the bottom two bits, bad loads hiding older
writes and branch candidates that return during a stall. JALR clears
bit zero. A set bit 1 raises a fault.

`retimed.log` and `target.log` use the [standard event codes](rv32_surf.md#check-an-operand-or-a-stalled-instruction).
In `target.log`, `C` records the base and offset, `U` the raw sum and
`K` the kill. `R` records the actual redirect. The wide models also
record logic issue (`O`), return (`Q`) and branch wait (`B`).
`control.json` gives counters by program. Each `target_NAME.log` uses
the scalar launch format with `pc` or `jalr` as the base source.
Each `logic_NAME.log` contains decimal cycle, launch bit, hexadecimal
operation code, A, B, result and PC. Zero fields mark bubbles.

To refresh the report, pass the eight run directories after
`python3 -B tb/rv32_surf_coverage.py --record`. The script checks
image and source hashes, matches every event to the model and requires
identical raw traces between each cycle and pulse pair. If the programs
change, refresh the shared image with
`python3 -B surfing/control_burst/usage.py --run "$burst_pulses" --record`
using the timed burst directory first.
