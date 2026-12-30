# Two-slot scoreboard induction

Run the checks from `wave-rv32` with Python 3.10+ and Yosys.

```sh
python3 -B formal/pc_board/prove.py --mutations
```

Expect PASS lines for the state inventory, instruction rules, settling,
one-slot transition and five negative tests. Omit `--mutations` for just the
positive checks. [Sample output](evidence.txt) includes the source hashes.
See `build/formal/pc_board/` for Yosys logs and counterexamples.

## State and local windows

The [shared extractor](../pc_only/windows.py) exposes the actual storage
feedback of [the controller](../../surfing/pc_board/core.sv). Only the
30 PC bits use the global clock. The other 1,458 bits retain their D and
enable logic as transparent latches. The list in [prove.py](prove.py)
defines the packed order starting at bit zero.

The [settling check](../pc_only/settle.sv) evaluates each window from arbitrary
storage, including idle, the rising edge and reset. It checks each RF row's
gate and that latch updates reach a fixed point. Reset suppresses transfers
and launches, clears the RF, tags' validity, occupancy, scoreboard and control
latches, and clears the PC on the rising edge. Payloads in invalid slots are
unconstrained. Both [schedules](../../surfing/pc_board/CONTRACT.md) include
overlapping writeback transmission and RF writes. In the longer schedule,
the next primary transmission also overlaps receipt of the previous result
and the retirement decision.

## Ordered transition

The [slot check](slot.sv) compares the physical ring with a logical queue
between successive `drop` windows. Its initial state can be empty, contain
one instruction, or contain two nonconflicting instructions in either
physical order. A slot awaiting a pulse must be the youngest. Its partner,
if present, has completed. A control or memory opcode can only appear at
the tail. The model reconstructs reservations from the queued instructions.
The fetch PC counts the ordinary instructions still ahead of the
architectural PC. A serial opcode keeps fetch at its own address.

The proof checks all of the following in one transition.

- Admission matches register identity comparisons. A dependent reader or
  second writer waits even if the older writer can retire later in this slot.
- Launch arguments match the pre-write PC, RF and instruction throughout
  transmission. A simultaneous older return updates its own reserved entry.
- The decision selects only the oldest result. A failed decision preserves
  all outstanding entries. A memory grant is binding through the edge.
- Return arguments, writeback data, all RF rows, retirement tag, redirects
  and memory transfers correspond to that decision.
- Release clears the original reservation even for a fault with zero
  architectural destination. All surviving tags and completed packets stay
  intact. The new head, PC, occupancy, pending receiver and busy vector
  satisfy the next slot's starting conditions.

Reset establishes the empty case. Reapplying the step covers back-to-back
launches, slot reuse and arbitrarily long waits. There is no progress claim
for an environment that keeps denying a request.

## Composition and limits

The slot proof treats results as arbitrary 134-bit packets, reconstructing
the retiring packet's enables from its destination. The independent
[instruction checks](rules.sv) prove that encoding for
[the step function](../../surfing/state_cut/step.sv). They also prove that
every nonzero write has a reservation, that an ordinary opcode always
advances by four without a redirect or memory request, and that changing
unused operands cannot affect the architectural result. A younger launch
cannot read or reserve an older destination. An older write after launch
therefore cannot change the younger instruction's relevant operands.

For architectural correctness, each pending and completed packet must equal
the step result for its launch inputs. The graph contract supplies that
primary reply in the next receive window and the selected response or ALU
result at the write window. The slot proof preserves retained packets bit for
bit and checks the inputs of every new launch. A separate
[pipeline comparison](../../surfing/state_cut/reference/README.md) covers the
instruction semantics.

Memory data stays valid during return transmission. Reset spans a rising
edge and restarts after `drop`. These settled, two-state checks do not
establish pulse propagation, clock widths, analog races or memory timing.

The mutation tests start with the first launch from reset awaiting its
return. They remove RAW and WAW interlocks separately, clear the new
writer instead of the retiring one, expose an ungranted store, and leak a
reservation after an illegal instruction faults.
