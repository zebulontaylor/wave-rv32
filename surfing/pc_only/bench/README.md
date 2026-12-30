# Check PC-only issue, local writes and stalls

From `wave-rv32/`, run both models against the same RV32 programs and
[phase schedule](../CONTRACT.md). Use the
[CAE setup](../../../../wave-lab/README.md#run-vcs-on-cae) with Python 3.10+,
Yosys and the sibling checkouts. The first run generates both graph models.

```sh
../wave-lab/scripts/cae.sh wave-rv32-pc-only
../wave-lab/scripts/cae.sh wave-rv32-pc-only-pulses
```

Each command prints a separate `build/vcs/run.*/` directory. Check the
last line of `summary.log` for zero transfer and validation exit codes.
`pc.hex` contains instructions and input transitions. It carries no
expected PC, response, retirement or register values. The
[driver](rv32_pc_only_tb.sv) fetches using the CPU's PC and applies stores
to its own RAM only on accepted rising edges. The
[checker](run.py) executes the words with a separate
[RV32 interpreter](../../../tb/rv32_surf.py), then applies the offer,
stall, readiness and reset schedule to the resulting instruction stream.

The graph model uses a terminal delay to keep the return word available
while the local RF latches are open. The timed model propagates both rails
through 57 primary and seven return levels. Both use nominal simulation
windows. Agreement checks the digital protocol at these windows. It
doesn't establish a maximum clock rate or an electrical margin.

## What the bench checks

* The launch, completion, grant, return and local write pulses each rise
  at most once per slot, at their assigned times. The PC can change only
  on a rising edge. Every RF row must match the accepted write before that
  edge. A stalled instruction keeps its completion without a second launch.
* Each test replaces the fetched instruction and the RAM response with X
  outside their input intervals. It inverts stall and readiness 1 ps after
  the required hold interval. A reservation must survive that reversal.
* The first accepted instruction after reset is checked like every other
  one. Reset interrupts ADDI, LW and SW at 25 different positions including
  1 ps before and after key transitions. Two more resets interrupt held
  memory operations. Each must cancel the pending retirement, clear the
  RF and restart the PC at zero.
* `feedback` executes 32 consecutive `addi x1,x1,1` instructions.
  `loop` revisits one store and load with a decreasing trip count.
  The [stress schedules](../stress/phases.py) hold instructions for up to
  17 decisions, including a JALR whose destination is also its source.
  `mixed` uses seeded RV32 instructions with independent random delays.

## Check the TT boundary trial

Use a separate graph and pulse run to test the
[earlier capture windows](../trial.py) proposed for the
[TT controller](../../../timing/pc_only/). From `wave-rv32/`, run

```sh
../wave-lab/scripts/cae.sh wave-rv32-pc-only-tt
../wave-lab/scripts/cae.sh wave-rv32-pc-only-tt-pulses
```

Both pairs execute the same programs. Each sweep follows its own latch
boundaries, so reset timestamps can differ between the two schedules.
The input and latch intervals below are in ps after the PC edge.

| Interval | Nominal | TT trial |
| --- | ---: | ---: |
| Instruction valid and issue stall | 3,000–4,200 | 2,900–4,800 |
| Instruction word | 3,000–4,200 | 3,000–4,800 |
| Receive latch | 11,700–12,400 | 11,500–12,200 |
| Retirement stall and memory readiness | by 29,000 through 30,700 | by 29,000 through 31,200 |
| Load response | 30,900–32,400 | 30,500–32,800 |
| RF write window | 32,100–32,800 | 31,800–32,650 |

The trial uses `pc_tt.hex` and the models in `build/rv32_surf/pc_tt/`.
The graph depths, logic and pulse spacing stay the same. RAM can return
the word for a pending load before the grant interval ends. Only an
accepted load launches it.

## Read and replay the events

Every program starts with `program NAME` in `pc.log`. Each row starts
with a decimal slot number. Addresses and words are hexadecimal.

| Row | Fields |
| --- | --- |
| `S` | PC at offer, five pulse bits, completion sampled at 13 ns, PC after the rising edge |
| `H` | Pending memory direction, address and store data sampled at 13 ns |
| `M` | Accepted memory direction, address and transferred word |
| `W` | Retired PC, instruction, fault, destination, value and redirect |
| `X` | Reset assertion time in ps within the slot |

Pulse bits run left to right from launch through completion, grant,
return and local write. A held load can show `11000`, several `00000`
rows and then `00111`. Only the final row has a matching `M` and `W`.
Memory direction is one for a store. The local write pulse opens an
RF row only when the destination is enabled.

Run `python3 -B surfing/pc_only/bench/check.py` offline. It rebuilds the
expected events, compares the stimulus, transcript and source hashes with
[the recorded pair](evidence.json), and rejects five corrupted traces.
Add `--tt` to check [the trial pair](trial.json) instead.
To record a new pair, append `--record GRAPH_DIR PULSE_DIR` with the
two run directories. The tool requires both checks to have passed and the
event logs to match byte for byte.
