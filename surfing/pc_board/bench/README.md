# Check two outstanding instructions on the PC-only core

Run the [two-slot core](../CONTRACT.md) against the five-stage reference
and a control that withholds the next instruction until the same two-slot
core drains. The scoreboard lets eight independent accumulators finish
in 1,035 slots instead of 2,064. A chain of dependent adds takes 512 slots
in either mode. The [mapped TT screen](../../../timing/pc_board/README.md)
rejects both clock schedules. The counts below measure how often the
controller advances under the simulated timing assumptions.

## Reproduce the comparison

From `wave-rv32/`, use Python 3.10+, Clang and LLD with RV32I support,
Yosys and the [CAE launcher](../../../../wave-lab/README.md#run-vcs-on-cae).

```sh
python3 -B surfing/pc_board/bench/test_board.py
../wave-lab/scripts/cae.sh wave-rv32-pc-board-pulses
```

The local tests corrupt trace fields, remove and duplicate a store, and
check the probe bit order. The CAE run writes `board.log`, `service.log`,
source snapshots and hashes under the printed `build/vcs/run.*/`.
Look for `PASS wave-rv32-pc-board-pulses 97 cases` and zero regression,
transfer and validation exit codes in `summary.log`. Compare `board.json`
with [the saved counters and probe words](results.json). The two C images
depend on the compiler version, recorded with the image hash.

## Cycles through the final retirement

All five columns run the same instructions and initial RAM. The
[reference](../../../README.md#cpu-contract) uses its default shifter
and combinational reads. Each pair of PC-only columns uses one
[window schedule](../CONTRACT.md#local-windows). In the single mode
the bench suppresses `imem_valid` while a slot is occupied. The two-slot
mode lets the scoreboard decide.

| Program | Retired | Reference | 5 ns single | 5 ns two | 6.35 ns single | 6.35 ns two | Useful pairs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| original | 58 | 85 | 116 | 102 | 124 | 110 | 11 |
| shifts | 18 | 28 | 36 | 31 | 39 | 34 | 4 |
| independent | 10,256 | 10,260 | 20,512 | 10,257 | 20,512 | 10,257 | 8,976 |
| directed | 67 | 98 | 134 | 124 | 146 | 136 | 6 |
| dependency | 256 | 260 | 512 | 512 | 512 | 512 | 0 |
| mixed | 4,347 | 4,680 | 8,694 | 6,091 | 9,587 | 6,984 | 2,046 |
| sum | 775 | 1,165 | 1,550 | 1,163 | 1,743 | 1,356 | 387 |
| sum4 | 493 | 595 | 986 | 739 | 1,179 | 932 | 247 |
| accumulate | 1,032 | 1,036 | 2,064 | 1,035 | 2,065 | 1,036 | 1,029 |
| aliases | 19 | 28 | 38 | 35 | 43 | 40 | 2 |
| **Total** | **17,321** | **18,235** | **34,642** | **20,089** | **35,950** | **21,397** | **12,708** |

At 5 ns, instruction data arrives at +450 ps and a pending request can
retire at the first decision. At 6.35 ns, instruction data arrives at
+2,500 ps and every data request waits one additional slot. This accounts
for all 1,308 extra cycles in each service column. The bench measures
fetch delay from the slot edge and models the RAM grant without adding
a PC propagation delay. The mapped controller misses admission setup
by 905 ps at the 450 ps fetch assumption and 655 ps with the timing
screen’s 2,800 ps fetch assumption.

## Trace a pair

In `board.log`, find `program board_accumulate`. The first two instructions
increment x1 by one and x2 by two. In slot 2, `A 3 00000003` shows both
slots and both destinations reserved. The `P` row samples every dual-rail
gate at level 50 for the older instruction and level 5 for the younger
one. At +2,000 ps both levels are one-hot, and the output receiver is
idle until +2,234 ps in the 112 ps per-level model. The
[checker](run.py) evaluates the Boolean graph from each launch's PC,
instruction and RF contents and compares both full vectors. All eight
accumulators contribute to the final store of 4,608.

The service profile samples the older level 56 and younger **transmitter**
at +3,520 ps, only 14 ps before output arrival. The younger pulse has yet
to cross the first gate. Both profiles give the same pair counts, with
different evidence for how far each pulse traveled.

- `overlaps` counts sampled pairs of consecutive launches. A long stall
  with both results held contributes no additional pairs. A pair is
  useful when **each** instruction is fault-free and writes a nonzero
  destination, accesses memory or performs a control transfer. Among
  14,553 pairs on the ten programs, 12,708 qualify, including 383 with
  a younger branch or jump.
- `mean` counts occupied slots after each issue opportunity through
  the slot ending at retirement, averaged over all program slots. The
  reference counts EX and MEM before WB. In `mixed`, two-slot occupancy
  averages 1.427 at 5 ns. Of 1,743 missed issue opportunities, 1,154
  wait on control or memory, 341 on RAW, 210 on WAW and 38 on both.
  The final drain slot is counted separately.
- Eight stress runs add delayed instructions and data, a stalled
  redirect, one and two held results, invalid bus data and late changes
  to grants. Another 39 cases interrupt execution with reset, cancelling
  48 launches. The [bench](rv32_pc_board_tb.sv) checks local write timing
  and RF contents. The [sequential model](../../../tb/rv32_surf.py)
  supplies expected retirement and memory events, so a stray transfer
  fails even if the instruction never reaches retirement.
