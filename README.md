# Five-stage RV32 shifter experiment

[rv32_core](rtl/rv32_core.sv) runs a single-issue, in-order RV32I subset. Its
execute stage uses the same 32-bit logical left shift as the standalone timing
experiment. The CPU is a conventional five-stage reference. The experiment
asks whether the shifter can accept operands every clock and deliver each
result two clocks later without a register in the shift network.

## Run the regression

Keep `wave-lab` beside this repository. From `wave-rv32/`, with Bash, Python 3,
SSH access to CAE and tar installed, run

```sh
../wave-lab/scripts/cae.sh wave-rv32
```

The [helper](../wave-lab/scripts/vcs.py) compiles `rtl/sll.sv`,
`rtl/rv32_core.sv` and [tb/rv32_tb.sv](tb/rv32_tb.sv) with VCS. The bench
embeds the instruction words and expected results. It needs no cross compiler.
Look in `build/vcs/run.*/` for the logs and this line in `simulation.log`.

```text
PASS rv32_tb commits=58 stalls=3 redirects=10 cycles=85 shifts=64
```

The bench checks each WB event through PC 240, including three expected faults.
A loop tests a backward branch. A call returns through an odd JALR operand to
exercise bit-zero clearing. Three immediate load consumers use the result as
an ALU operand, store data and a branch operand. The bench also checks every
memory request, so a wrong-path store fails even if its WB event disappears.

## Check the pipeline with Yosys

Run `yosys -s formal/check.ys` from `wave-rv32/`. Expect two SAT proofs to
print `SUCCESS!`. The [properties](formal/properties.sv) cover these bounds.

- Five clock steps with arbitrary shifter inputs. After the first three
  steps fill the registers, both outputs must match their own launch times.
- One reset step and eight CPU steps. A taken BEQ must squash two arbitrary
  younger instructions and reach the expected target without touching data
  memory. In the other trace, LW followed by ADDI must stall once and write
  the loaded word plus one for any 32-bit memory response.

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
- At a rising edge with `commit_valid` high, `commit_pc` and `commit_insn`
  identify the instruction in WB. A nonzero `commit_rd` writes
  `commit_data`. The store request precedes its WB event by one clock.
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

## Connecting a two-cycle unit

First model the latency with `sll_pipe`. Launch forwarded operands from EX
and reserve a result slot before issue. Carry valid, destination, PC and
instruction through matching registers. Clear valid for killed work while
the data drains. Hold dependent instructions until capture and keep younger
writes and stores from passing the pending shift. A simple first version can
freeze younger issue until the shift retires. Compare its WB trace with the
reference before allowing independent shifts on consecutive clocks.

For out-of-order issue, replace the architectural destination tag with a
physical destination and reorder-buffer index plus generation. Reserve
writeback capacity at issue, reject stale completions after a flush and wake
consumers only on a valid capture. Reuse the in-order trace at retirement.
