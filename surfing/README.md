# Run the in-order RV32 core with a surfing execution unit

[rv32_surf_core](../rtl/rv32_surf_core.sv) sends ADD, ADDI, SUB, AUIPC
and every LW or SW address through one [32-bit dual-rail graph](exec/README.md).
With independent operands, the next instruction can issue on the next
clock. At the default three-cycle arithmetic latency, the core can track
three outstanding launches before the first capture. Shifts, comparisons,
logic, LUI, link values and branch targets use conventional logic.

The core uses the [reference ISA subset and memory ports](../README.md#cpu-contract).
It retires in order and has no memory wait states. Only the execution
unit uses traveling pulses. Fetch, decode, dependency checks, redirects,
memory, the register file and writeback use ordinary clocked logic.

The [program results](../tb/rv32_surf.md#cycles-and-stalls) show why
the instruction order matters. With three-cycle capture, the independent
stream launches 10,240 operations on consecutive clocks. A chain in which
each ADDI needs the previous result can issue only once every four clocks.
The [controller timing screen](../timing/surf/README.md) rules out a
760 ps processor clock. At 8,000 ps, one-cycle capture meets the TT
controller timing checks with one arithmetic word in transit.
The [retimed controller](../timing/retimed/README.md) meets the same
register checks at 6,200 ps with either a pulse boundary or an ordinary
registered carry-select adder.

To move more work into pulse logic, see the
[target calculator](control/CORE.md) and the
[three-graph controllers](ops/CORE.md). The latter calculate every
supported instruction's result, address or branch decision with a
pulse graph. Their [timing screen](../timing/control/README.md) lists
the remaining clocked state.

The separate [DOT8 top](dot8/CORE.md) uses the same in-order pipeline
and adds one custom instruction. Its two four-lane dot products share
a pulse circuit within one processor cycle.

## Run the checks

Keep the sibling repositories together. Run these commands from
`wave-rv32/` with Python 3.10+, Yosys and Make. The VCS runs also need
Bash, SSH access to CAE, `flock`, tar and local Clang and LLD with RV32I
support for the C programs.

```sh
make -C ../wave-lab rv32-surf-proof
../wave-lab/scripts/cae.sh wave-rv32-surf
../wave-lab/scripts/cae.sh wave-rv32-retimed
../wave-lab/scripts/cae.sh wave-rv32-pulses
../wave-lab/scripts/cae.sh wave-rv32-slow
```

The first command checks the graph and the [forwarding and CPU properties](../formal/surf.sv).
Run `yosys -s formal/surf.ys` for just the three processor proofs. The
first checks arbitrary inputs to the five-slot bypass. Two 26-step
checks exercise the complete core and generated cycle graph. One covers
the dependency sequence below with an arbitrary loaded word, including
overflow and a misaligned load. The other covers repeated writes, two
unconstrained wrong-path instructions and reset during four pending
operations. These bounded checks cover specific programs.

The [VCS regression](../tb/rv32_surf.md) compares the reference core and
each surfing configuration with an independent instruction model. Check
`summary.log` and `rv32_surf.json` in the printed `build/vcs/run.*/` directory.

| Target | Execution model | What it checks |
| --- | --- | --- |
| `wave-rv32-surf` | Synthesizable dual-rail graph with register cuts modeling transit | Issue, forwarding and ordered retirement at latencies 1, 2, 3 and 5 |
| `wave-rv32-retimed` | Both controller variants at latencies 1 and 3 | Identical event streams, including 864 fault and forwarding sequences |
| `wave-rv32-pulses` | Uncut graph with traveling assist windows, delayed rail events and receiver latches | Overlap, pulse return to zero and the same CPU behavior at latency 3 |
| `wave-rv32-slow` | Uncut pulse graph at 8,000 ps with a 380 ps high phase | Launch and capture timing in the one-cycle event model |

The [delay profiles](exec/TIMING.md) set the pulse spacing in simulation.
The [electrical measurements](physical/README.md) count complete
launches before the first receiver input switches. Pulses can overlap
after that first transition. See the [fitted pulse tests](../tb/rv32_surf.md#run-the-pulse-models)
for both overlap metrics and the optional gated transmitter.

## Issue and forwarding

An instruction issues on a rising edge when `issue` is high. Every
issued instruction, including a single-cycle logic operation, reserves
the same number of slots through writeback. Each slot carries the PC,
instruction, destination, fault and operation flags, and the conventional
result. A dependent consumer can use that result before the producer
retires. This arrangement lets an independent XOR issue between two
ADDs without a writeback collision.

For a producer issued on edge `n`, let `L` be the positive integer
`LATENCY` parameter. The arithmetic receiver updates **after** edge
`n + L`. The memory port samples its request on edge `n + L + 1`.
The register file and retirement monitor sample WB on edge `n + L + 2`.

| Producer | First dependent issue | Stalls for the next instruction when L = 3 |
| --- | --- | ---: |
| Conventional logic, shift or comparison | n + 1 | 0 |
| ADD, ADDI, SUB or AUIPC | n + L + 1 | 3 |
| Aligned LW | n + L + 2 | 4 |
| Any writer used only as SW data | n + 1 | 0 |

Each EX source checks slots from youngest to oldest, ending at WB.
The first matching nonzero destination wins. A pending younger ADD
hides an older ready value of the same register. A younger XOR can
override an older pending ADD immediately. An unavailable winner
holds fetch, decode and EX while a bubble enters slot zero. Both
operands are selected again on every stalled cycle so a value remains
available after it moves from a bypass into the register file.

The store base follows the same rule. For the store data, a third
register-file read port waits until MEM. By then all older writes have
retired except a possible simultaneous WB, which forwards directly to
`dmem_wdata`. A younger writer cannot reach WB before that store.

## Retimed operand reads

Use [rv32_surf_retimed](../rtl/rv32_surf_retimed.sv) in place of
`rv32_surf_core` with the same ports, execution unit and `LATENCY`.
The controller reads both registers during decode and records which
pending destinations could match each source. A simultaneous writeback
replaces a stale value read from the register file.

During an EX stall, the match bits move with the older instructions.
A matching WB refreshes the saved word even if a younger writer hides
it. EX checks that a matched destination still exists before selecting
the youngest one. For example, if a younger load faults after a hidden
writer retired, the saved word supplies that older write. The
[shadow test](../tb/rv32_surf.md#compare-the-retimed-operand-reads)
varies the spacing of these instructions.

Decode also computes PC-relative targets and links. For JALR, adding
the signed 12-bit offset changes the high 20 bits by at most one.
The controller computes the three high candidates in parallel and
selects using the low carry and offset sign. On redirect it clears
the two younger valid bits. Any unused payload may remain in those slots.

The [induction harness](../formal/retimed/README.md) compares both
controllers with shared arithmetic returns. Run
`python3 -B formal/retimed/prove.py` to check latencies 1 and 3.

## Follow two operands and a store

Use the [RV32 timeline](../../wave-lab/traceview/rv32/README.md) to step
through measured instruction and bypass events from the regression.
The [load trace](../formal/surf.sv) starts at PC 0 after reset. Edge 1
fetches the first instruction. Let `w` be the 32-bit word read from address 0.

| Issue edge | Instruction | Operand source or effect |
| ---: | --- | --- |
| 3 | `lw x1,0(x0)` | Memory responds on edge 7 |
| 8 | `addi x2,x1,1` | Takes w from WB after four stalls |
| 9 | `addi x3,x1,3` | Reads w from the register file |
| 13 | `sub x4,x3,x2` | Takes x3 from the receiver and x2 from WB on the same edge |
| 14 | `sw x4,4(x0)` | Launches the address while SUB is in flight. On edge 18, WB supplies 2 to the store |

The next instruction tries to load x2 from address 2. It blocks readers
of x2 until the address reaches MEM. The misalignment cancels the request
and destination, revealing the previous value `w + 1`. The fault retires
in sequence and execution continues at PC + 4.

## Redirects and reset

A taken, aligned transfer resolves in EX and discards fetch and decode.
Neither younger instruction can launch. All older tags keep moving.
A misaligned taken target retires a fault without redirecting or writing
the link register. JALR clears bit zero before the alignment check.

Synchronous reset suppresses issue and memory requests, clears all tags
and registers, and restarts fetch at zero. The uncut model can still
have pulses in flight. Its validity pipeline discards those returns.
A store accepted before reset has already changed memory. Count commits
only when `!reset && commit_valid`.
