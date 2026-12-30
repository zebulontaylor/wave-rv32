# One instruction between architectural updates

[rv32_state_cut](core.sv) executes the [reference subset](../../README.md#cpu-contract)
with one instruction in flight. The PC and register file update together.
Each non-reset rising edge retires one instruction and accepts its memory
request, if any, on **that same edge**. This changes the reference's
request-to-retirement spacing. It keeps the order of requests, register
writes, redirects and faults.

The next launch sees every older write, including a load to its source
register. A branch chooses the next PC before another instruction launches.
There is no younger store to squash and no bypass or pending destination
to check. This assumes separate, combinational instruction and data reads
with no wait states. For memory waits and a local RF write pulse, use the
[PC-only controller](../pc_only/CONTRACT.md).

## Follow a load

1. The transmitters encode the 30 high PC bits, the instruction and all
   992 bits of x1 through x31. x0 and the low PC bits are zero. A 57-level
   graph reads both operands and computes the [complete step](step.sv),
   including decode, immediate selection, ALU result, address alignment,
   faults, redirect, next PC and 31 write enables.
2. The result doubles as a byte address. Thirty-three asynchronous
   receivers hold this bus and the read flag through the memory access.
   The other 101 pairs continue through 24 relay levels without storage.
3. A second, seven-level graph selects the RAM response for LW and the
   result bus otherwise. Its transmitters see zero on the inactive RAM
   input. The control, store and writeback pulses reach the edge together.
   A synchronous reset clears the PC and RF and suppresses the transfer.

The only persistent CPU state is 30 PC bits and 31 × 32 RF bits. The 33
receivers add temporary storage in the pulse model. The [registered RTL
banks](regions.sv) define compiler boundaries only. The generated CPU has
no instruction, match, valid or pipeline registers. Its settled model
represents the receivers as wires.

## Lower and verify

Run from `wave-rv32` with Python 3.10+, Yosys and the sibling checkouts.
The [lowerer](../../../wave-eda/surfing/lower/README.md) maps each region
with the generic mapper and relay scheduler and proves both rails against
the registered RTL. The [CPU proof](prove.py) checks the clock and every
stored bit, then compares one transition from arbitrary state, instruction,
reset and data response. The [pipeline comparison](reference/README.md)
checks the step against the five-stage core with a clear initial pipeline.

```sh
out=build/rv32_surf/state
python3 -B surfing/state_cut/compile.py --out "$out" --refresh
python3 -B surfing/state_cut/prove.py --out "$out"
python3 -B surfing/state_cut/reference/prove.py --mutations
../wave-lab/scripts/cae.sh wave-rv32-state
../wave-lab/scripts/cae.sh wave-rv32-state-pulses
python3 -B surfing/state_cut/analyze.py --out "$out" --image build/rv32_surf/control.hex
```

The compiler writes `primary.json`, `bridge.json`, `writeback.json`,
`state_cut_graph.sv`, `state_cut_pulses.sv` and `state_cut.json` under
`$out`. Use `--check` to verify digests without regenerating. Compile
[core.sv](core.sv) with exactly one generated model. The CAE targets use the
[program and tool setup](../README.md#run-the-checks). Compare `state.log`
under the printed run directories. The [bench](rv32_surf_state_tb.sv)
checks reset during a pending store as well as the program traces.

For the smaller graph with ordinary asynchronous RF ports, run

```sh
out=build/rv32_surf/state_ports
python3 -B surfing/state_cut/prove.py --out "$out" --ports
python3 -B surfing/state_cut/analyze.py --out "$out" --ports --image build/rv32_surf/control.hex
```

That model also needs [step.sv](step.sv) for `rv32_cut_read`. The CPU proof
and workload analysis cover both variants. The two CAE targets exercise
the full graph.

## What the graphs cost

[Inventory](inventory.py) counts one single-bit Yosys gate per source
operation after the same technology mapping on each side of the graph
boundary. This includes NOT and MUX gates and excludes storage, physical
relays and transmitters. The primary region covers 4,049 gates including
1,984 RF-read muxes. Writeback covers another 32. Outside the graph are
32 muxes to mask the inactive RAM port, three AND gates and four inversions.
With native synchronous reset and enable flops, the denominator is 4,120.
Expanding their 1,022 reset and 992 enable muxes with `dffunmap` raises
it to 6,134.

| Quantity | Full graph | Ordinary RF reads |
| --- | ---: | ---: |
| Covered source gates | 4,081 | 2,097 |
| Share with native storage controls | 99.05% | 50.90% |
| Share with explicit reset and enable muxes | 66.53% | 34.19% |
| Primary pulse levels | 57 | 46 |
| Data cells including alignment and writeback | 36,135 | 15,399 |
| Relays included in data cells | 26,897 | 11,985 |
| Transmitters / asynchronous receivers | 1,119 / 33 | 191 / 33 |
| Pulse-cell footprint subtotal, µm² | 928,220 | 382,657 |
| Locally sensitized cell pulses across the suite | 20.12% | 38.58% |

The footprint sums Folded data and Narrow interface cell dimensions from
[the physical library](../../../wave-physical/surfing/compile/README.md).
It excludes the RF, clock and assist distribution, binary logic, memories,
placement and wires. The `cell_weight_pj` field in `activity.json` applies
the [720 ps calibration coefficients](../../../wave-eda/surfing/energy/README.md)
to those cells only. This ranking omits the same surrounding circuits,
including the ordinary read ports, and cannot predict 40 ns CPU energy.

In both models every data cell pulses for each instruction. To estimate
which calculations can affect an observation, [analyze.py](analyze.py)
replays the program image with the sequential CPU model and checks the
graph's consumed outputs. It starts at the PC, write enables, destination,
flags, active memory address, store payload and nonzero register writes.
It traces back through an input pin when changing that pin alone changes
the gate output. For example, an AND passes this test for its left input
when the right one is high. A cell counts at most once per instruction.
Reconvergent paths can cancel, so this local test measures neither exact
global dependence nor energy. Every RF launch bit has at least six private
relays before its first split or logic input. A later RF transmit phase
could remove 5,952 relays if it preserved timing at all those consumers.

## Timing boundary

The nominal event model uses a 40 ns period and 50% duty cycle. For the
full graph the first TX opens 10,793 ps after the falling edge. Each
270 ps pulse advances 112 ps per level. The 33 receivers update 100 ps
after the primary rails rise, leaving 1,804 ps for combinational RAM
readout before the second TX opens. Final pulses straddle the rising edge
by 135 ps on each side. All levels check one-hot validity and return to
zero. Input memory must supply a stable instruction during transmission
and hold the same instruction through retirement.

The two CAE models produced identical traces on 16 programs with 24,918
retirements, 2,141 memory requests, 1,294 redirects and 998 faults.
One instruction per 40 ns slot describes the simulation schedule. The
two pulse paths within a slot carry parts of the same instruction. No
independent instructions overlap. The model supplies ideal assists and
omits real memory delays, output buffering, clock distribution and
electrical setup and hold checks.
