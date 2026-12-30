# Clock the PC and write the RF with a local pulse

[rv32_pc_only_core](core.sv) connects the global rising edge to the
30 variable bits of the word-aligned PC. A local write pulse opens the
selected register-file row. The core accepts at most one instruction
per slot. When a result stalls, a completion latch holds it until a
later decision. The CPU can wait indefinitely without relaunching
the instruction or repeating a store.

The [interface and phase contract](CONTRACT.md) defines issue, memory
reservation, retirement and reset. This variant uses the
[reference instruction subset](../../README.md#cpu-contract).
Like the [single-boundary core](../state_cut/README.md), it performs
each accepted memory transfer on the retirement edge.

## Follow an instruction

The offer window captures the instruction before the primary transmitters
open. The primary graph reads x1 through x31 and computes the complete
[step](../state_cut/step.sv). Its 134 outputs include the PC candidate,
one write enable per RF row, the ALU result or effective address, store
payload, destination and control flags. The receive window captures them
and sets `done`. A held instruction keeps these results even when the
instruction input changes.

For example, a load can complete with `dmem_ready=0`. Its address and
`mem_valid` remain stable. Later offers cannot replace it. Once the memory
reserves a transfer and `stall` is low, the decision sets `accepted`.
The writeback graph selects the RAM response, and the local write window
lets that response propagate through the data latch to the selected row.
The next rising edge retires the load and advances the PC. The next
launch reads the updated RF. The same ordering lets consecutive
`addi x1,x1,1` instructions see each other's results without letting
one addition feed itself.

The decision binds before the RF write. A memory grant must remain a
reservation until the accepting edge even if `dmem_ready` later changes.
Sample commit and transfer outputs only at that edge. Reset cancels a
reservation, immediately clears the RF and control latches, and resets
the PC on a rising edge. A store accepted before reset remains visible.
The acknowledgment window clears `done` while the grant is still present.
The separate drop window then removes the grant and disarms the launch.

## What stores information

| Storage | Bits | Update |
| --- | ---: | --- |
| PC | 30 | Rising edge with synchronous reset or valid retirement |
| RF x1 through x31 | 992 | Selected local row pulse or asynchronous clear |
| Instruction | 32 | Valid, unblocked idle offer |
| Primary result | 134 | Receive window for an armed instruction |
| Commit data | 32 | Accepted writeback window |
| Armed, done and accepted | 3 | Local phase controls and asynchronous clear |

The total is **30 edge-triggered bits and 1,193 level-sensitive bits**.
The RF holds architectural state. The other 201 latch bits keep the
instruction, completion and writeback stable across windows or stalls.
Invalid payloads can retain old data. Compared with the edge-written
[baseline](../state_cut/README.md), replacing clocked RF bits costs
additional local storage. The slot's clock distribution, fast pulse
source, routing and buffers are separate physical costs.

## Graphs and timing

[compile.py](compile.py) uses the primary and writeback graphs proved by
the [state-cut compiler](../state_cut/compile.py). The 57-level primary
contains 33,233 cells. Writeback uses 478 cells over seven levels.
The held results replace the baseline's 2,424 extra alignment relays.
Together the graphs contain 24,473 relays, 8,939 AND, 253 XOR and 46
majority cells. The 1,054 primary and 65 return transmitters launch only
when requested. No second instruction shares these graphs in flight.

On the [single-bit Yosys basis](../state_cut/README.md#what-the-graphs-cost),
4,081 source gates execute in the graphs. Mapping the rest of the core
with both graphs as black boxes gives 1,200 combinational gates, including
1,026 muxes, 89 ANDs, 80 inversions and five ORs. That puts **77.28%**
of the 5,281 gates inside the graphs. The generic latch mapping implements
the RF clear with 992 of those muxes. This fraction depends on how the
storage cells implement reset. It excludes state bits, assist generation,
memories and physical pulse relays. It does not measure energy or the
fraction of the chip driving useful data.

For synthesis use `rv32_pc_only_core`, the generated `pc_only_graph.sv`
and `SYNTHESIS` defined. Supply all eight local windows externally.
Settled Boolean logic represents the dual-rail functions. Ordinary logic
synthesis can collapse the rails and eliminate alignment relays. That
netlist cannot produce traveling pulses by itself.

For simulation, `rv32_pc_only` includes the [nominal phase source](model.sv).
The graph model delays the settled writeback result by 784 ps so the
input response can disappear after transmission. The pulse model instead
propagates both rails through every gate, with 1,400 ps input pulses and
112 ps per assisted level. Primary results span 11,384–12,784 ps and
writeback results span 31,784–33,184 ps after the slot begins. Each level
checks one-hot pulses and return to zero. When reset truncates a pulse
the spacer check still runs. Simulator event scheduling and diagnostic
state are absent from the synthesizable core.

These windows specify an ideal digital model. Real latch timing depends on
the delivered control and data arrivals, including the delay through the
commit latch and the load on each RF row. A functional pass at 40 ns
does not close these paths. See the [RF circuit trials](physical/) and
[controller timing study](../../timing/pc_only/) for physical assumptions.

## Reproduce the checks

From `wave-rv32`, use Python 3.10+, Yosys and the sibling checkouts.

```sh
python3 -B surfing/pc_only/prove.py --out build/rv32_surf/pc
python3 -B formal/pc_only/prove.py --mutations
python3 -B surfing/pc_only/stress/test_phases.py
../wave-lab/scripts/cae.sh wave-rv32-pc-only
../wave-lab/scripts/cae.sh wave-rv32-pc-only-pulses
```

The [graph and storage check](prove.py) generates both models, compares
both settled rails to the step and writeback functions and counts the
storage bits. Treating every latch as simultaneously transparent creates
apparent feedback paths. The check fixes each legal window combination
with and without reset, treats closed latches as arbitrary stable sources
and checks for cycles through all potentially open latches. It also
rejects deliberately overlapping receive and RF write windows.

The [phase proof](../../formal/pc_only/README.md) checks settling and
retirement across arbitrary sequences of legal slots with ideal graph
responses. The [CAE bench](bench/README.md) checks those handshakes
with the generated graphs, including changing input words, load-response
withdrawal, self-dependent operations, redirects and reset interruptions.
The two models produced identical traces over 12,027 slots with 4,798
retirements, 4,051 held slots and 77 cancellations.

The [TT boundary trial](bench/README.md#check-the-tt-boundary-trial)
advances the receive window to 11,500–12,200 ps and the RF write window
to 31,800–32,650 ps. It also gives the instruction and memory interfaces
longer setup or hold intervals. Both models agree across the same 87
programs under these assumptions. The trial changes the external timing
contract and keeps the logic and graph depth fixed.
