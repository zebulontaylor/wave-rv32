# Which paths can an instruction exercise?

The [three-graph controller](../../rtl/rv32_surf_ops.sv) has a 4594 ps
register setup requirement at the [mapped TT corner](../../timing/control/ops.json).
Two of the longest reported paths cross gates that block propagation in
settled states. Keep both paths in STA. The proofs below do not model
glitches, relative input arrival times, or interconnect.

| From and to | Setup cost (ps) | Mapped logic |
| --- | ---: | --- |
| `ctrl_rx[1]` to `ctrl_tx[33]` | 4594 | A deciding branch uses the saved target, leaves EX idle and has no destination to forward. |
| Falling `capture[0]` to rising `ctrl_tx[33]` via `_8652_` | 4570 | A load or store forces this NAND output high. |
| Rising `capture[0]` to rising `ctrl_tx[33]` via `_8657_` | 3960 | A faulting load releases an older WB result for JALR. |
| MEM instruction bit 20 to `dmem_wdata[4]` | 2908 | Consecutive stores read x16 and x17. This cost excludes external setup. |

With a 2500 ps external store requirement, the store takes 5408 ps of
a 6200 ps period. The remaining 792 ps is the budget for any additional
delay on that path.

## Check the mapped gates

From `wave-rv32/`, set `SKY130HD` to the directory of
[SKY130 HD Liberty files](../../../wave-physical/README.md). Use the
output directory printed by the first command in place of the example
`build/timing/ops.egap3aue`.

```sh
python3 -B timing/control/map.py --ops
python3 -B formal/path_check/prove.py --report build/timing/ops.egap3aue
```

Expect three `PASS` lines. The optional `--report` runs OpenSTA in a temporary
directory and prints the 3960 ps path with 2.240516 ns of setup slack.
The [checker](prove.py) pins the exact netlist and Liberty hashes because
the [gate probes](probes.svh) depend on instance names and cell functions.
A new map needs its own path analysis.

Yosys imports the Liberty functions and proves the tag invariant by
induction from one synchronous reset edge. Instructions, memory responses
and all three macro returns are unrestricted for this proof. A deciding
branch has no live target return, so the mux `_7183_` selects
`ctrl_saved[1]`. Its zero `rd` also blocks `_7190_`. For a load,
`_8652_` combines the MEM bypass select with address bit 0. An aligned
load has bit 0 clear, a fault deselects MEM, and a store has no writeback
destination. Each case keeps the NAND output high.

## Program checks

The [bounded checks](programs.sv) run for one reset edge and nine
post-reset steps. They connect each registered adder input to a
combinational sum and check that no subtract or logic operation launches.

- With memory word zero set to 14, execute `lw x4,0(x0)`, `lw x4,1(x0)`,
  then `jalr x0,2(x4)`. The second load faults. WB supplies 14, and the
  jump launches target 16. All 15 nodes on the 3960 ps path toggle in
  the reported directions. The other gate inputs allow propagation in the
  final state. Multiple inputs change on this edge, so this example does
  not establish a unique cause or a longest reachable path.
- Changing the second load to `lw x4,0(x0)` adds a stall before JALR.
  The same one-cycle difference holds with `addi x4,x0,13` as the first
  producer, memory word zero set to 13 and a jump offset of 3.
- Execute `addi x16,x0,16`, two NOPs, `sw x16,0(x0)` and `sw x17,0(x0)`.
  Both stores write address zero. All ten nodes from the low bit of the
  source index to data bit 4 switch in the reported directions while the
  mux side inputs allow propagation.

The [CPU regression](../../tb/rv32_surf_control.py) includes the store
sequence and a dependent load and jump in `store_path` and `load_path`.
