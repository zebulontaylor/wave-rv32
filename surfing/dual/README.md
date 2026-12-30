# Issue two RV32 instructions to one surfing adder

[rv32_surf_dual](rv32_surf_dual.sv) fetches and retires up to two
instructions per CPU clock from one thread. It sends ADD, ADDI, SUB,
AUIPC and LW or SW address calculations through one
[scalar graph](../exec/README.md). Two independent arithmetic instructions
can launch overlapping pulses in the same CPU clock. Each lane has its
own conventional shifter, logic and comparison hardware. Fetch, branch
targets, memory, forwarding and retirement use ordinary clocked logic.

Set `DUAL=0` for the one-wide control. It fetches one word, issues at
most one instruction and uses the first arithmetic slot. Both settings
use the [reference RV32 subset and fault behavior](../../README.md#cpu-contract)
and the same arithmetic latency.

The [scoreboard variants](scoreboard/README.md) change how decode finds
pending writers. One adds a bit per register to decide when to stall.
Another records all six possible writers and uses the table to select
forwarded operands as well.

## How the two slots fill

The instruction port supplies `imem_rdata` at `imem_addr` and
`imem_rdata2` at `imem_addr + 4`, including across an eight-byte
boundary. Both addresses wrap modulo 2³². A two-word queue in decode
consumes zero, one or two adjacent words. If the head is ready but the
second word cannot issue, the second word becomes the new head. Only
the first incoming word enters the queue and fetch advances by four.
A blocked head holds the whole queue while older results drain.

The unnumbered ports describe the older instruction. At a rising edge,
`issue` and `issue2` count instructions entering execution.
`surf_launch` and `surf_launch2` count the subset requesting arithmetic.
When both flags are high, two instructions use the same arithmetic graph.
A load paired with a branch issues two instructions and uses one
arithmetic pulse. A write to x0 can use a pulse and discard the result.

| `pair_reason` | Meaning on an issue edge, in priority order |
| --- | --- |
| 1 | `DUAL=0` |
| 2 | The head is a control transfer or an unsupported instruction |
| 3 | The second instruction is JAL, JALR or unsupported, or both instructions need memory |
| 4 | The second instruction needs the first destination at launch |
| 5 | An older pending result blocks the second instruction |
| 0 | Both instructions issue |

With no issue, `pair_reason` is zero. `stall` identifies a bubble
caused by the head waiting on an older result. A conditional branch may
end a pair. A branch at the head, JAL and JALR always issue alone.
An aligned taken transfer clears the younger queue and prevents either
younger word from launching. A misaligned taken target faults and
continues in order. JALR clears bit zero before checking alignment.

## Latency and forwarding

For an issue on edge n, the controller holds both operand banks steady
through the [five-pulse burst](../control_burst/pair.sv). In the 6,200 ps
event model the two arithmetic launches occur 1,550 and 2,310 ps after
the CPU edge. The [earlier launch schedules](../control_burst/early.py)
move them to 1,000 and 1,760 ps. Three more fast clocks drain the graph.
Idle slots supply zero operands. The untimed model implements the two
arithmetic equations directly for cycle checks and proofs.

| CPU edge | Event |
| --- | --- |
| n | Register both requests and their ordered tags |
| n + 1 | Capture the two results in MEM |
| n + 2 | Sample the one data-memory request and advance both tags to WB |
| n + 3 | Retire the older instruction and then its partner |

A full stream has six issued instructions awaiting retirement between
CPU edges. The 760 ps interval separates the first two pulses *within*
a burst. It does not set the sustained CPU issue rate.

Each decode source selects the youngest matching nonzero destination
across the two EX, two burst and two MEM tags. Within each pair the
younger slot wins. If no tag matches, the saved register value includes
both simultaneous WB writes. This also allows two independent writers
to the same register to retire in order.

| Producer issued at n | Earliest issue of a consumer needing the value at launch |
| --- | --- |
| Conventional logic, comparison or shift | n + 1 |
| ADD, ADDI, SUB or AUIPC | n + 2 |
| LW | n + 3 |

A load blocks readers until MEM resolves alignment, even when it will
fault. A misaligned load loses its destination, exposing the older
value. Decode checks every source again on the next attempt.

Only one instruction per pair may access data memory. A store needs
its base at launch and its data at MEM. During the burst, the controller
reads the store register and incorporates both current WB writes.
It saves that word and three flags at n + 1. Those flags select an
older partner's result or either incoming WB value. The partner takes
priority, followed by the younger WB and then the older WB. A faulting
load cannot set a flag. An older store ignores a younger write to its
data register.

Synchronous reset cancels outstanding tags, suppresses requests and
restarts fetch at zero. Count each `commit_valid` or `commit_valid2`
only when reset is low.

## Follow a checksum iteration

The [compiled checksum](../../tb/rv32_surf_checksum.c) loads a word,
increments the pointer, adds the loaded word and tests the loop bound.
For a taken iteration with the pointer and accumulator ready, the
schedule is as follows.

| Issue edge | Older instruction | Younger instruction |
| --- | --- | --- |
| n | `lw a3,0(a1)` | `addi a1,a1,4` |
| n + 1 and n + 2 | Waiting for a3 | |
| n + 3 | `add a0,a3,a0` | `bne a1,a2,loop` |
| n + 4 and n + 5 | Refill after the taken branch | |
| n + 6 | Start the next iteration | |

The load and increment both read the old pointer. The branch uses the
new pointer. Issuing the increment alongside the load leaves one more
empty slot while waiting for the load. Pairing the branch with the add
saves one clock per taken iteration relative to one-wide issue.

## Verify the controller

Run from `wave-rv32/` with the sibling checkouts. The
[proofs](../../formal/dual/README.md) use Yosys. The
[program regressions](bench/README.md) use the lab's CAE launcher.
The [timing comparison](timing/README.md) checks the mapped controller
and burst interfaces separately.

```sh
python3 -B formal/dual/prove.py --mutations
../wave-lab/scripts/cae.sh wave-rv32-dual
../wave-lab/scripts/cae.sh wave-rv32-dual-pulses
../wave-lab/scripts/cae.sh wave-rv32-dual-early-pulses
../wave-lab/scripts/cae.sh wave-rv32-dual-short-pulses
python3 -B surfing/dual/timing/compare.py
```

Compare the [program counts](bench/results.json) with the period and
area of each implementation. The two-wide design needs two adjacent
instruction words per fetch, four source reads in decode, one late
store read and two register writes. A system throughput estimate must
include the time to supply those words and accept each data request.
Two conventional adders with the same controller have the same issue
schedule. The clock period and cell area distinguish those arithmetic
implementations.
