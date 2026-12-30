# Check dual issue, forwarding and retirement

Run from `wave-rv32/` with Python 3.10+ and Yosys.

```sh
python3 -B formal/dual/prove.py --mutations
```

Expect 16 SAT checks each for `DUAL=1` and `DUAL=0`, then ten detected
errors in temporary two-wide RTL copies. [The saved output](evidence.txt)
identifies the sources and Yosys version. See `build/formal/dual/D1-proof.log`
and `D0-proof.log` for the SAT runs. To check only one configuration, run
`python3 -B formal/dual/prove.py --dual 1` or substitute `0`.

## What the checks establish

The [driver](prove.py) exposes the actual [CPU](../../surfing/dual/rv32_surf_dual.sv)
slots, register file and [arithmetic pins](../../surfing/control_burst/pair.sv)
to the [monitor](monitor.sv). The first 15 checks establish these properties
for arbitrary instruction and load-response streams after a synchronous reset.

- The fetch queue preserves the second word after a single acceptance,
  holds both words on a head stall and drops younger work on a redirect.
  The [encoding table](isa.svh) checks both lanes against the
  [supported instructions](../../README.md#cpu-contract), including
  illegal encodings. The checks cover the reason for splitting a pair,
  both issue enables, target calculation, branch predicates and link values.
- The scheduler checks readiness in decode. Independently, the monitor
  reconstructs both operands at execution, starting with the register
  file and scanning WB, MEM and burst, older lane first in each pair.
  Each younger match replaces the word and its ready flag. A pending
  winner blocks issue even with an older word available. An in-flight
  load still blocks readers until MEM resolves its address. A fault
  then removes its destination. Writes to x0 never supply an operand.
- On an issue edge n, logical instructions supply the specified result
  and arithmetic instructions register the correct operands and
  subtraction bit. The two sums return to their own tags at n + 1.
  At n + 2 at most one instruction requests memory. The monitor derives
  store data at MEM from the register file, both WB updates and an
  eligible older partner. This checks the controller's earlier snapshot
  and bypass flags without assuming their values.
- Both tags retire at n + 3 in issue order, including a lane-1 branch
  that redirected fetch. Misaligned word accesses suppress the request
  and destination. A misaligned taken target faults and falls through.
  Faults leave the other lane intact. All 32 registers must reflect the
  two ordered writebacks. If both write one nonzero register, the younger
  value remains. Reset cancels pending instructions and memory requests.
  A retirement counts only on a non-reset edge.

The base case starts in arbitrary state and checks the first reset edge.
The induction step starts in any state satisfying the queue, encoding,
slot and operand invariants. The driver proves each combinational lemma
before using it as a hypothesis, then checks the next-state properties
and every invariant conjunct. A step can include another reset.

A separate seven-step check fetches four consecutive groups of independent
ADDI instructions. In two-wide mode the pair at PCs 0 and 4 retires while
the next two pairs occupy MEM and burst and the pair at PCs 24 and 28
launches. Six instructions await retirement between these edges. In
one-wide mode each stage holds one instruction.

## Assumptions and limits

Yosys uses two-state, rising-edge semantics. Instruction words and load
responses can change every cycle, even at an unchanged address. The
memory ports use the [CPU's no-wait-state contract](../../surfing/dual/README.md).
The proof uses the untimed `rv32_surf_pair` equations for two modular
32-bit sums or differences. It checks the CPU's launches and captures.
Pulse overlap, electrical settling and setup and hold margins require
separate timing checks.

## Negative controls

Each row starts with reset at SAT step 1 and fetches the first pair
at step 2. A test passes only if Yosys finds a counterexample at the
specified step. The corresponding logs are `build/formal/dual/D1-<name>.log`.

| Name | Injected error | Expected observation |
| --- | --- | --- |
| `priority` | Select all matches | An older pending ADDI blocks a reader of a newer XORI at step 4 |
| `pair-raw` | Ignore the partner's first source | A dependent XOR pairs with its producer at step 3 |
| `poison` | Forward a faulting second-lane LW | XOR reads the wrong x1 at step 7 |
| `capture` | Send the first sum to both lanes | The second MEM tag gets 5 instead of 8 at step 6 |
| `store-partner` | Ignore the older partner | SW misses the paired ADDI at step 6 |
| `store-wb` | Suppress the second WB bypass | SW uses the older x1 at step 7 |
| `waw` | Suppress a colliding second write | The register file retains 5 instead of 7 at step 8 |
| `escaped-store` | Ignore a second-lane redirect | A wrong-path SW asserts `dmem_write` at step 7 |
| `branch-fault` | Ignore second-lane target alignment | A taken BEQ to PC + 2 redirects at step 4 |
| `lost-retirement` | Clear the second retirement flag | The taken BEQ disappears at step 7 |

## Scoreboard policies

Run the same instruction, result and retirement checks against both
two-wide [scoreboard controllers](../../surfing/dual/scoreboard/rv32_surf_scoreboard.sv).

```sh
python3 -B surfing/dual/scoreboard/generate.py
python3 -B formal/dual/prove.py --scoreboard --mutations
```

The first command verifies that the checked RTL matches its generator.
The second checks both values of `SERIAL_WAW`. See the
[scoreboard output](scoreboard.txt) and `build/formal/dual/S0-proof.log`
or `S1-proof.log` for the corresponding SAT run.

The [reservation checks](owners.svh) compare all 32 rows against the
destination tags in both lanes of EX, burst and MEM. Each register has
six bits. The youngest possible writer is bit 0. On every edge, old
reservations advance, retired writers drop out and accepted instructions
reserve their destinations. A redirect cancels new allocations while
preserving older work. Row zero stays empty.

A misaligned jump can hold a raw reservation in EX. A misaligned load
can hold one in MEM. The active mask must remove each as soon as its
fault is known. The monitor checks every active row against direct tag
comparisons, then checks all four source lookups and their selected
writers. Extracting the lowest set bit of the independent mask selects
the youngest live writer.

- With `SERIAL_WAW=0`, the 20 checks allow multiple writers per register.
  An older writer can become visible again if the younger load faults.
- With `SERIAL_WAW=1`, a 21st check proves that each row has at most one
  reservation. A second write to the same nonzero destination splits
  the pair. A new writer waits on live EX and burst writers, but a MEM
  writer can release its name as the next writer takes its place. A
  write conflict on the second instruction gives `pair_reason=6` when
  no higher-priority split reason applies.

Seven temporary mutations check the reservation logic. The first four
use the multi-writer policy. They drop the younger allocation, lose a bit
during advancement, retain a faulting load or expose a cancelled jump
link. The last three permit a same-pair write conflict or release the
destination one edge too early or too late under serialization.

## Compact interlock and source comparisons

From `wave-rv32/`, run both alternative implementations with dual issue
enabled and write conflicts allowed.

```sh
python3 -B surfing/dual/scoreboard/alternatives.py
python3 -B formal/dual/prove.py --compact --mutations
```

The [compact interlock](../../surfing/dual/scoreboard/rv32_surf_busy.sv)
uses one busy bit per nonzero register. Its 17 checks include an extra
invariant over every `waiting` bit. For each register, the monitor scans
the burst pair then the EX pair. A matching burst writer blocks readers
only if it is a load. An EX arithmetic writer blocks readers and a
younger conventional writer releases them. A jump in EX leaves the old
bit intact. A cancelled link must preserve the older load's interlock,
and an aligned jump discards both decode slots. The monitor checks the
decode stall decision whenever the slots survive reset and redirect.

The [raw-source comparator](../../surfing/dual/scoreboard/rv32_surf_raw.sv)
has the same 16 checks as the original controller. It compares the
encoded register fields before source selection finishes. Unused fields
must never cause a stall or supply a forwarded value.

The [saved output](compact.txt) also covers five mutations. Three leave
an older pending result visible after a younger write, keep a hidden
load busy or let a misaligned jump clear a load's busy bit. Two alter the
source comparisons so an immediate looks like a register or the second
operand uses the first register number.
