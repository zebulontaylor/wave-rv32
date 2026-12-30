# PC-only clock with two outstanding instructions

[The core](core.sv) issues at most one instruction per slot into a single
57-level dual-rail graph. It implements the [reference subset](../../README.md#cpu-contract)
with the [single-flight memory and commit ports](../pc_only/CONTRACT.md).
`stall` is an input. The additional outputs `occupied[1:0]` and `busy[30:0]`
show reserved result slots and outstanding writes to x31 through x1.

## Issue and retirement

An offer needs `imem_valid && !stall`, a free result slot, no outstanding
control or memory operation and no conflict with `busy`. Admission freezes
the PC and instruction tag in that slot. The `issue` pulse reserves it and
launches the current PC, instruction and all 31 writable RF rows. The
primary transmitter closes before any local RF write. An instruction
such as `addi x1,x1,1` therefore reads the old value of x1.

At the first rising edge after an ordinary launch the fetch PC advances
by four bytes. An older instruction can still be waiting for retirement.
No unresolved branch, jump or memory instruction can have a younger
operation behind it. These opcodes keep the PC at their own address
until retirement, then capture the graph's next PC. The core has no
branch prediction, squash path or exception vector. A fault continues
at PC + 4. `commit_pc` always comes from the retiring tag.

| Instruction opcode | Reads | Reserves | Holds PC until retirement |
| --- | --- | --- | --- |
| Register ALU | rs1, rs2 | rd | No |
| Immediate ALU | rs1 | rd | No |
| LUI, AUIPC | — | rd | No |
| LW, JALR | rs1 | rd | Yes |
| JAL | — | rd | Yes |
| SW, branch | rs1, rs2 | — | Yes |
| Other | — | — | No |

The scoreboard checks the indicated source and destination fields even
if the function bits later prove illegal. It never reserves x0. Only the
oldest instruction can clear its original reservation. A fault that
reports `commit_rd == 0` still clears the row it reserved. A replacement
writer can issue later in the same slot interval, after this clear.

A launch in period n reserves a receiver for period n+1, whether or not
the older result can retire. A failed retirement decision retains the
head, data, busy bit and any younger result. A full queue blocks issue.
The first possible retirement is edge n+2. If that succeeds, the slot
can be reused in period n+2. Independent ALU operations sustain one
launch per period. Reading or overwriting the previous instruction's
destination (RAW or WAW) costs one launch opportunity even with the
memory port always ready.

For example, `addi x1,x0,7`, `addi x2,x0,9`, `add x3,x1,x2` launch in
periods 0, 1 and 3. The first and second add-immediates overlap. The
first retirement clears x1 before the period-2 offer, but x2 is still
busy. The period-3 offer sees both written values.

## Local windows

[The simulation wrapper](model.sv) supplies eight active-high windows.
Offsets are in ps from each rising edge. `SERVICE=0` uses a 5,000 ps
period. `SERVICE=1` uses 6,350 ps. Its input deadline budgets 300 ps
for PC propagation and 2,500 ps for instruction memory. The
[bench](bench/rv32_pc_board_tb.sv) drives the instruction 2,500 ps
after the ideal PC edge and withholds `dmem_ready` at the first
decision for each memory access. This gives RAM another period
to respond. The bench uses a behavioral array.

| Window | 5,000 ps | 6,350 ps | Effect |
| --- | --- | --- | --- |
| `ack` | 80–240 | 100–550 | Release the retired head and snapshot the previous launch's return slot. |
| `drop` | 300–420 | 700–1,150 | Select the next head and drop the previous grant. |
| `offer` | 500–700 | 2,850–3,300 | Freeze admission and the selected instruction tag. |
| `send` | 850–2,250 | 3,500–4,900 | Reserve the slot and destination and open the primary transmitters. |
| `receive` | 2,400–2,750 | 3,700–4,150 | Capture the preceding period's result in its reserved slot. |
| `decide` | 2,940–3,150 | 4,300–4,750 | Reserve retirement when `done && !stall && (!mem_valid || dmem_ready)`. |
| `return_word` | 3,300–4,700 | 4,900–6,300 | Launch the retiring instruction's 7-level writeback graph. |
| `write_window` | 4,250–4,670 | 5,800–6,250 | Capture writeback and open the selected RF row. |

The input deadline for `imem_valid`, `stall` and a valid fetched word is
450 ps in the short profile and 2,800 ps in the longer one. Hold them
through the offer. Set retirement-time `stall` and `dmem_ready` by 2,900
or 4,250 ps and hold through the decision. Hold a granted load response
valid throughout `return_word`. `mem_valid` and `mem_store` describe the
head's pending request. A grant is binding. Later backpressure applies
to a future decision. Accept a memory transfer only on the rising edge
with `dmem_read` or `dmem_write` asserted. Count retirement on that same
edge if `commit_valid`. Only a nonzero `commit_rd` makes `commit_data`
architecturally meaningful.

Reset cancels open reservations, clears the RF and suppresses memory
and retirement immediately. Hold reset through a rising edge to clear
the PC, then release it after `drop` and before the offer inputs are due.
An interrupted pulse can drain, but its slot has lost its return token.
The first offer after release can issue.

## Timing and storage assumptions

Each graph level takes exactly 112 ps in the digital model. A launch
pulse lasts 1,400 ps. The next launch precedes the first graph's leading
output by 1,384 ps or 34 ps. In the longer profile the new transmitters
are already active while the previous pulse crosses the last level.
The graph has no intermediate storage. The phase source, memory, latch
and control delays require separate electrical checks. The short profile
allows only 120 ps for `drop`. The [mapped controller screen](../../timing/pc_board/README.md)
rejects both schedules at TT. In particular, the longer schedule
misses the admission latch setup even at the specified fetch deadline.

| Storage | Bits | Control |
| --- | ---: | --- |
| Word-address PC | 30 | Rising edge of `clk` |
| Writable RF | 992 | Reset or granted row write pulse |
| Two PC and instruction tags | 124 | Offer |
| Two primary results | 268 | Receive |
| Register reservations | 31 | Reset, issue or release |
| Occupied and completed flags | 4 | Reset, issue, receive or release |
| Current and next head, accepted | 3 | Reset, drop or decide |
| Armed, launch slot, pending, return slot | 4 | Reset, offer or ack |
| Retiring data | 32 | Granted write window |

The core has 1,458 level-sensitive bits in addition to the 30 clocked
bits. The local windows still need distribution, pulse-width control
and timing margins. Only the wrapper uses delayed events to generate
them. The core exposes them as ports.

## Reproduce the checks

From `wave-rv32/`, run

```sh
python3 -B surfing/pc_board/windows.py
python3 -B formal/pc_board/prove.py --mutations
../wave-lab/scripts/cae.sh wave-rv32-pc-board-pulses
```

[The window checker](windows.py) reads both schedules from the wrapper
and checks that each receiver opens inside its data pulse. An
unconstrained loop check can treat mutually exclusive latches as
transparent together. The checker substitutes each latch's enable mux,
allows arbitrary held values and tests all 29 phase and reset cases
with Yosys. It splits the offer by head and occupancy so that only
occupied tags can block issue. The [inductive checks](../../formal/pc_board/README.md)
cover the scoreboard and ordered retirement separately.

The [CAE regression](bench/README.md) generates both graphs, exercises
both schedules and compares the internal rails against distinct launches.
See `build/vcs/run.*/summary.log`, `board.log`, `service.log` and
`board.json` for the results.
