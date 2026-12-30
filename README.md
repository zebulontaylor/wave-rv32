# In-order RV32 experiments

The [surfing core](surfing/README.md) issues one instruction per clock
when its operands are ready. ADD, ADDI, SUB, AUIPC and word addresses
share a dual-rail arithmetic graph. The [forwarding example](surfing/README.md#follow-two-operands-and-a-store)
shows how two different pending writers feed a subtraction and its result
reaches a store. The controller uses the same program, memory and commit
interfaces as the reference below. The [retimed variant](surfing/README.md#retimed-operand-reads)
moves register reads into decode while preserving the issue schedule.
See the [timing comparison](timing/retimed/README.md) for the effect on
complete programs and the same controller with a conventional adder.

The [target controller](surfing/control/CORE.md) sends branch and jump
targets through a second graph. The [three-graph cores](surfing/ops/CORE.md)
also pulse shifts, comparisons, Boolean operations, branch conditions and
link values. The [matched timing report](timing/control/README.md) includes
external memory service and a conventional implementation on the same
schedule.

The optional [DOT8 core](surfing/dot8/CORE.md) packs eight unsigned
four-bit products into one custom instruction. Two pulses share
one four-lane unit, then an 11-bit adder combines their results.

The [dual-issue core](surfing/dual/README.md) can send two operations to
one adder in a clock cycle. The [program comparison](surfing/dual/bench/README.md)
separates the effect of issuing two instructions from the cost of sharing
the adder. Its clock periods are projections. The [routed adder tests](surfing/physical/README.md#what-changed-after-routing)
show where the pulse model missed electrical failures.

## Five-stage shifter experiment

[rv32_core](rtl/rv32_core.sv) runs a single-issue, in-order RV32I subset.
The default five-stage core executes SLL and SLLI in EX. Set
`PIPELINED_SLL=1` to use the registered two-cycle `sll_pipe` instead.
The [routed shifter](../wave-lab/reports/sky130/README.md) has no legal
two-cycle window without the midpoint register, so `sll_wave` stays separate.

## Run the regression

Keep `wave-lab` beside this repository. From `wave-rv32/`, with Bash, Python 3,
SSH access to CAE, `flock` and tar installed, run

```sh
../wave-lab/scripts/cae.sh wave-rv32
```

The [helper](../wave-lab/scripts/vcs.py) compiles `rtl/sll.sv`,
`rtl/rv32_core.sv` and [tb/rv32_tb.sv](tb/rv32_tb.sv) with VCS. The bench
embeds the instruction words and expected results. It needs no cross compiler.
Look in `build/vcs/run.*/` for the logs and this line in `simulation.log`.

```text
PASS rv32_tb commits=76 requests=11 shifts=64
```

Compare `rv32_reference.log` and `rv32_pipe.log` in the same directory. The
bench checks the ordered WB and memory traces independently of their cycle
numbers. The first column counts rising edges from reset release through
the final WB. A zero destination suppresses the write and its logged data.

| Program | `PIPELINED_SLL` | Commits | Memory requests | Stalls | Redirects | Flushed instructions | Cycles |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 0 | 58 | 8 | 3 | 10 | 20 | 85 |
| Original | 1 | 58 | 8 | 6 | 10 | 20 | 88 |
| Shifts | 0 | 18 | 3 | 2 | 2 | 4 | 28 |
| Shifts | 1 | 18 | 3 | 11 | 2 | 4 | 37 |

The original program checks each WB through PC 240, including three faults.
A loop tests a backward branch. A call returns through an odd JALR operand to
exercise bit-zero clearing. Three immediate load consumers use the result as
an ALU operand, store data and a branch operand. The bench also checks every
memory request, so a wrong-path store fails even if its WB event disappears.

The shift program launches nine shifts, including four pairs on consecutive
clocks. It exercises dependent operands, two writes to the same register,
an ignored write to x0, and wrong-path shifts and stores. A separate reset
after the first two launches checks that neither result reaches WB after
restart. The table excludes this interrupted run.

## Check the pipeline with Yosys

Run `yosys -s formal/check.ys` from `wave-rv32/`. Expect three SAT proofs to
print `SUCCESS!`. The [properties](formal/properties.sv) cover these bounds.

- Five clock steps with arbitrary shifter inputs. After the first three
  steps fill the registers, both outputs must match their own launch times.
- One reset step and eight CPU steps. A taken BEQ must squash two arbitrary
  younger instructions and reach the expected target without touching data
  memory. In the other trace, LW followed by ADDI must stall once and write
  the loaded word plus one for any 32-bit memory response.
- One reset step and twelve CPU steps with `PIPELINED_SLL=1`. Two
  consecutive shifts read the same loaded word. ADD must consume both
  results, and SW must store the sum at address 4 for every loaded word.

These checks cover functional RTL behavior within those traces. They do
not establish physical wave separation or ISA compliance.

## CPU contract

- Reset is active high and synchronous. Fetch starts at byte address zero.
  Instruction and data reads are combinational on separate ports. Memory
  accepts a store on the rising edge with `dmem_write` high in MEM.
- Decode reads the register file with WB forwarding. Execute selects the
  newest available value from MEM or WB. A load dependency holds fetch and
  decode for one clock and inserts an EX bubble. A taken transfer in EX
  discards both younger instructions.
- Count a retirement on a rising edge only when `!reset && commit_valid`.
  On the first reset edge a monitor can still see the previous WB tag,
  but reset clears the register file and suppresses the pending write.
  For each retirement, `commit_pc` and `commit_insn` identify the instruction
  in WB. A nonzero `commit_rd` writes `commit_data`. The store request
  precedes its WB event by one clock.
- The core implements RV32I register and immediate ALU operations, LUI, AUIPC,
  all six conditional branches, JAL, JALR, LW and SW. Unsupported encodings,
  misaligned word accesses and misaligned taken targets set `commit_fault`
  and continue at PC + 4 without a register write or data access. There is
  no trap handler, narrow memory support, fence or system instruction support.

## Shifter timing

[rtl/sll.sv](rtl/sll.sv) provides two standalone tops. Both register `data`
and `shamt` on edge `n` and register `result` at the output.

| Top | Internal register | Output edge in zero-delay RTL |
| --- | --- | --- |
| `sll_pipe` | Partial result after shifts by 1, 2 and 4, plus the two remaining select bits | `n + 2` |
| `sll_wave` | None | `n + 1` |

The bench launches 64 consecutive inputs and checks each top at its RTL
latency. For a physical two-cycle trial, use the
[timing flow](../wave-physical/) with `--design sll`. For same-phase clocks
with period `T`, the latest arrival from launch `n` must meet setup at
`n + 2`. The earliest arrival from launch `n + 1` must stay out until that
edge's hold time ends. Ignoring margins, this requires
`latest / 2 <= T <= earliest`. A short shift-select path can rule out every
period. A multicycle setup exception alone cannot enforce data separation.

Only proceed if the routed design has a common period across corners after
setup, hold, clock uncertainty and internal separation checks. Then replay
back-to-back shifts through the delay-annotated netlist and check launch
`n` at `n + 2`. Compare throughput and area with `sll_pipe` under the same
constraints, including any delay cells.

## How the core reserves writeback

On edge `n`, EX launches forwarded operands into `sll_pipe`. The PC,
instruction, destination and valid bit advance through MEM and `shift_mid`.
Edge `n + 2` captures the result and its WB tag. The register file and
retirement monitor sample that WB event on edge `n + 3`.

An independent SLL or SLLI can launch on `n + 1`. An ordinary one-cycle
operation would use the same WB slot as the shift, so decode waits one
clock. An immediate consumer waits two clocks to take the result from the
WB bypass. Stalls leave the shifter running. Redirects discard younger
instructions before launch and preserve older shift tags. Reset clears
the tags as data drains.

For out-of-order issue, replace the architectural destination tag with a
physical destination and reorder-buffer index plus generation. Reserve
writeback capacity at issue, reject stale completions after a flush and wake
consumers only on a valid capture. Reuse the in-order trace at retirement.

## Estimate internal clock periods

Run the [mapped comparison](timing/screen.sh) from `wave-rv32/` with Yosys,
ABC, OpenSTA and the [SKY130 HD libraries](../wave-physical/README.md).

```sh
export SKY130HD=/path/to/OpenROAD/test/sky130hd
./timing/screen.sh
```

Yosys maps each core once at TT. OpenSTA checks the same netlist at
three cell corners. The register-to-register setup period is the 10 ns
reference period minus the worst setup slack, rounded up to picoseconds.
The screen uses ideal clocks, a 100 ps clock transition, 20 ps uncertainty
and pin capacitance. It excludes routes, external memory, I/O paths,
clock distribution and pulse-width checks.

| `PIPELINED_SLL` | TT period (ps) | FF period (ps) | SS period (ps) | Worst hold slack (ps) | Sequential area (µm²) | Total cell area (µm²) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 6518 | 4128 | 26684 | 259 | 40899 | 82090 |
| 1 | 6030 | 3803 | 25683 | 192 | 44403 | 85292 |

Both TT critical paths start at `commit_rd` and end at the register driving
`dmem_addr[31]`. Multiplying the program cycles by these TT estimates gives
554.03 ns and 530.64 ns for the original program, and 182.504 ns and
223.11 ns for the shift program. The extra stalls outweigh the shorter
period on the shift program. Actual system timing depends on the omitted
paths and loads.

See `build/timing/pipe{0,1}/` for mapped netlists, hashes, tool versions
and area statistics. Each corner has a `critical.rpt` and a `limits.rpt`.
Check the latter for slew, capacitance or fanout violations before using
the estimate.
