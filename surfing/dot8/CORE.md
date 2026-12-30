# Issue two DOT4 waves from one RV32 instruction

Use [rv32_surf_dot8](../../rtl/rv32_surf_dot8.sv) to run the unsigned
`DOT8` experiment. This optional top has the [retimed controller's](../README.md#retimed-operand-reads)
ports and fixes scalar arithmetic latency at one cycle. The scalar tops
still treat the custom encoding as illegal.

Each input register holds eight unsigned four-bit lanes. Lane 0 occupies
bits 3–0 and lane 7 occupies bits 31–28. Multiply corresponding lanes,
sum the eight products and zero-extend the result to 32 bits. Each
four-lane partial is at most 900. The full result is at most 1,800.
For example, `0x11111111` and `0x87654321` produce 10 and 26 in the
two halves and write 36.

| Bits | 31–25 | 24–20 | 19–15 | 14–12 | 11–7 | 6–0 |
| --- | --- | --- | --- | --- | --- | --- |
| DOT8 | `0000000` | rs2 | rs1 | `000` | rd | `0001011` |

Use `.insn r 0x0b, 0, 0, rd, rs1, rs2` or the [C intrinsic](../../tb/rv32_surf_dot8.h).
Any other function fields under custom-0 retire a fault. DOT8 never
requests memory. Writing x0 discards the result.

## Execution and retirement

A single [four-lane network](README.md) evaluates both halves. The
[cycle model](rv32_surf_dot_exec.sv) reuses the logic on opposite clock
phases. The [timed model](rv32_surf_dot_pulses.sv) sends two useful
words 640 ps apart inside a 6,200 ps processor period and checks that
the second wave reaches the first arithmetic level while the first
wave is still at level 6. Three subsequent local clocks drain the circuit.

| Rising edge | Action |
| --- | --- |
| n | `dot_launch` accepts both forwarded operands. The scalar launch stays low. |
| n + 1 | The two 10-bit results enter CPU registers. A new independent instruction can issue. |
| n + 2 | WB captures the 11-bit sum. A missing valid return produces a fault instead of a destination write. |
| n + 3 | The instruction retires. A dependent EX can issue with the WB bypass. |

The two bits of `dot_tag` advance alongside the in-order slots even when
EX stalls. They block consumers until the combined word reaches WB.
One independent instruction between DOT8 and its consumer leaves one
stall. A younger write can hide an older DOT8 and a faulting younger
load can reveal it again. A store that only needs the DOT8 result as
data can issue immediately and receive the value at its memory port.

A taken redirect cancels both younger instructions before either can
launch. Reset clears both tags, pending validity and the destination
records. A burst already launched may finish electrically. Its return
cannot write the restarted register file.

## Check the implementation

Run these commands from `wave-rv32/` with the [processor prerequisites](../README.md#run-the-checks).

```sh
python3 -B surfing/dot8/core.py
../wave-lab/scripts/cae.sh wave-rv32-dot
../wave-lab/scripts/cae.sh wave-rv32-dot-pulses
```

The first command checks the generated top against
[the scalar source](../../rtl/rv32_surf_retimed.sv) and [the extension](core.py).
After a deliberate change to either, regenerate with
`python3 -B surfing/dot8/core.py --write`. The [controller proof](../../formal/dot8/README.md) covers the in-order
tag and forwarding checks. The two VCS runs check
[the same programs](../../tb/rv32_surf_dot8.md) with the cycle and
timed DOT4 models.

The compiled C kernel uses 96 DOT8 instructions for 768 products.
It needs 1,167 clocks versus 22,286 for the scalar shifts and adds.
A [parallel conventional implementation](../../timing/dot8/README.md)
fits the same clock and schedule. The program comparison measures the
benefit of a packed instruction. The two-wave test demonstrates reuse
of one physical arithmetic path.
