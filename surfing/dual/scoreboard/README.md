# Track pending writes by register number

These variants change how the [two-issue CPU](../README.md) decides
whether each source will be available at launch. All keep the same
two-word fetch queue, pulse interface, memory order and paired retirement.
The scoreboard never lets a younger instruction pass a blocked head.

| CPU | Issue decision | Forwarding | Extra state |
| --- | --- | --- | --- |
| [Original](../rv32_surf_dual.sv) | Compare each decoded source with six destinations | Youngest match | None |
| [Raw fields](rv32_surf_raw.sv) | Compare the instruction's source fields in parallel with decode, then ignore unused sources | Youngest match | None |
| [Availability](rv32_surf_busy.sv) | Index `waiting` with the two source fields, then ignore unused sources | Original destination comparisons | 31 bits |
| [Multiple writers](rv32_surf_scoreboard.sv), `SERIAL_WAW=0` | Index a six-bit reservation mask per register | Youngest live reservation | 186 bits |
| Same table, `SERIAL_WAW=1` | Also wait for previous writers to the same destination | One live reservation | 186 bits |

The raw-field control separates the effect of earlier register indexing
from the effect of storing hazard information. The availability variant
keeps the destination comparisons for selecting data. Those comparisons
no longer decide whether to hold the queue. The two reservation variants
use the table for both decisions. Every implementation keeps the
within-pair dependency test and the WB bypass.

## When one bit suffices

[The availability logic](waiting.svh) sets `waiting[r]` if the next
reader of register `r` would reach EX too early. The bit for x0 is always zero.
An arithmetic writer blocks the immediately following issue. A load
also blocks one more issue while its address is in flight. A newer
writer replaces that status, including a younger partner in the same
pair. A ready XOR can therefore release a name held by an earlier ADD.

Jump links do not clear a previous load's bit at admission. If the jump
faults, the load still supplies the register. An aligned jump redirects
fetch and discards the younger candidates. By the time the target can
issue, the previous load is ready.

## Why keep several writers

[The reservation table](owners.svh) has one row per nonzero register.
Each clock inserts the two accepted writers, advances the existing pairs
and drops the pair entering WB. The read ports register their forwarding
choices on the same edge, so a dropped writer is still available through
WB. Stalls insert zero bits while older reservations advance.

| Mask bits | Stage during decode | Forwarding location at the next issue |
| --- | --- | --- |
| 0 and 1 | EX | Burst result for conventional instructions |
| 2 and 3 | Burst | Captured arithmetic or conventional result |
| 4 and 5 | MEM | WB, including loaded data |

The lower bit in each pair represents the younger writer. `live_slots`
suppresses a misaligned jump link in EX and faulting loads in MEM.
The lowest remaining set bit wins, even if the associated result is
still pending. For example, consider the following pair followed by
a dependent instruction.

```asm
addi x1, x0, 99
lw   x1, 2(x0)
add  x2, x1, x1
```

The load owns the newest reservation until its address reaches MEM.
Misalignment removes the load's write. The older ADDI now supplies
both operands, so x2 receives 198. A table holding only the newest
writer would also need a way to recover that earlier value.

With `SERIAL_WAW=1`, a write-after-write conflict holds the head or
splits a pair. `pair_reason=6` identifies a split when no
[higher-priority reason](../README.md#how-the-two-slots-fill) applies.
A replacement can issue on the same edge that the old writer retires.
The policy eliminates the priority selector but retains the same table
so the cost of serializing writes can be measured separately.

In the [repeated-write test](../bench/README.md), the multiple-writer
policy reaches five simultaneous writers to x1 and takes 709 clocks.
The serialized version takes 1,861. Both execute the same 896
instructions, including 128 misaligned loads. The [timing comparison](../timing/README.md)
separates the cost of these issue decisions from the time to return both
arithmetic results.

## Reproduce the comparison

From `wave-rv32/`, use the [formal checks](../../../formal/dual/README.md)
and the lab's CAE launcher. The two Python generators compare the checked-in
RTL against the shared CPU source. After editing the shared pipeline or
the local `.svh` files, add `--write` to regenerate the corresponding cores.
The [generator tests](test_generators.py) elaborate all four variants
with Yosys and check the common interfaces, reservation widths and single
arithmetic instance.

```sh
python3 -B surfing/dual/scoreboard/generate.py
python3 -B surfing/dual/scoreboard/alternatives.py
python3 -B surfing/dual/scoreboard/test_generators.py
python3 -B formal/dual/prove.py --scoreboard --mutations
python3 -B formal/dual/prove.py --compact --mutations
../wave-lab/scripts/cae.sh wave-rv32-scoreboard
../wave-lab/scripts/cae.sh wave-rv32-scoreboard-pulses
../wave-lab/scripts/cae.sh wave-rv32-busy
../wave-lab/scripts/cae.sh wave-rv32-busy-pulses
python3 -B surfing/dual/timing/compare.py --scoreboards
```
