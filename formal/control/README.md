# Prove target selection across stalls and redirects

[The controller](../../rtl/rv32_surf_control.sv) sends a speculative
PC-relative target to the target adder when it accepts a conditional
branch or JAL from ID. JALR waits for the forwarded base in EX. For a
taken, aligned transfer issued at edge `n`, the controller discards both
younger instructions at that edge. If reset stays low, the PC changes
at `n + 1` for branches and JAL or `n + 2` for JALR.

Run these commands from `wave-rv32/` with Python 3.10+ and Yosys.

```sh
yosys -s surfing/control/prove.ys
python3 -B formal/control/prove.py --mutations
```

The [adder checks](../../surfing/control/prove.ys) use the registered
dual-rail graph. The [controller driver](prove.py) checks ten SAT obligations
and requires five injected errors to produce counterexamples. Omit
`--mutations` to run only the positive checks. The [controller summary](evidence.txt)
includes the tool version and source hashes. Find the Yosys logs under
`build/formal/control/`.

## Controller invariant

The [monitor](monitor.sv) decodes the six branch conditions, JAL and JALR
from raw instructions. It checks the actual EX opcode, sources, destination,
immediate and link. For each source, the monitor starts at the register
file and scans from WB toward the newest pending producer. Each match
overwrites both the value and the wait flag. A misaligned load or a missing
scalar result in MEM stops shadowing an older write.

On an issued transfer the monitor computes the full destination, clearing
bit zero for JALR. A misaligned taken target faults without writing a link
or killing the next instruction. For an aligned taken target the monitor
saves the destination and counts down to the expected PC update. It checks
the following conditions on every cycle.

- A speculative candidate for a relative transfer in EX must equal that
  instruction's PC plus its displacement. It may be in flight, returning
  now or saved during an operand stall. A newer launch takes precedence.
- A taken JALR uses its forwarded base and prevents the younger instruction
  from claiming the adder. During a pending redirect the frontend remains
  empty. No younger instruction can launch or acquire a retirement tag.
- The PC changes on the expected edge. The issue tags, memory transactions,
  stores using simultaneous WB data, retirement records and register-file
  updates must still follow the older instructions.
- Synchronous reset blocks launches and memory requests, restarts the PC
  at zero and clears pending work.

The driver proves the invariant after reset from arbitrary state, then proves
that one further edge preserves it. It checks the current-cycle issue,
resolution and launch rules before using them in that step. Instruction
words, memory data, subsequent resets and scalar arithmetic returns are
unconstrained. The proof applies to streams of any length under the
one-cycle target contract.

The target adder must deliver the 32-bit modular sum and its valid bit
after the rising edge following launch. Reset cancels pending returns.
The monitor models that contract at the controller pins. A missing or
late target pulse falls outside this model. The proof checks the controller
in two-state logic and leaves physical timing and scalar arithmetic to
their separate checks.

## Negative controls

Each test changes a temporary RTL copy and starts with reset. Step 2
fetches the first instruction. A timeout or compilation failure cannot
satisfy the counterexample check.

| Log | Injected error | Expected observation |
| --- | --- | --- |
| `lost-hold.log` | Skip saving the valid flag for a stalled branch | BEQ waits for LW and misses its redirect at step 8 |
| `lost-second.log` | Drop the second consecutive target tag | The taken BEQ selects the preceding untaken BNE target and reaches the wrong PC at step 7 |
| `wrong-base.log` | Use the younger PC instead of forwarded x1 for JALR | The PC at step 8 differs from 12, the target after clearing bit zero of 13 |
| `bad-alignment.log` | Skip the low-bit fault check | JALR to address 2 kills its successor at step 4 |
| `escaped-store.log` | Defer the squash until the redirect is pending | A wrong-path SW actually asserts `dmem_write` at step 7 |
