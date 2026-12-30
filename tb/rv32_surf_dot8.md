# Run an unsigned dot product on RV32

Use the [DOT8 core](../surfing/dot8/CORE.md) to multiply eight pairs
of unsigned four-bit lanes and sum them into a 32-bit register. The
largest result is 1,800. The [header](rv32_surf_dot8.h) defines
`rv32_dot8u(a, b)` for already packed words. With eight word-sized
inputs per array, pack their low nibbles first.

```c
#include "rv32_surf_dot8.h"

unsigned dot(const unsigned a[8], const unsigned b[8]) {
    return rv32_dot8u(rv32_pack_u4(a), rv32_pack_u4(b));
}
```

Lane 0 occupies bits 3–0, lane 7 bits 31–28. Word-sized inputs let the
compiler use LW. The core lacks byte loads. The intrinsic emits an
R-format custom-0 instruction with opcode `0x0b`, funct3 and funct7 both
zero. The standard core faults on this encoding.

## Compare the same 768 products

From `wave-rv32/`, run `python3 -B tb/rv32_surf_dot8.py` to check the
[saved machine words and source hashes](rv32_surf_dot8.json) with
Python 3.10+. The checker predicts events from sequential execution
and register readiness. It compares a digest of the complete event list
for each kernel with the digest from the CAE runs.

The [C kernel](rv32_surf_dot8.c) reads 96 pairs of packed words from
byte addresses 64 and 512. The default build uses the intrinsic.
With `-DSCALAR`, the same loop computes each product with four shifted
partials selected by masks. The [scheduled version](rv32_surf_programs.py)
uses four accumulators to separate DOT8 instructions from their readers.
All three versions read the same 192 words in order and store **45,805**
at byte address 4. Python computes the expected total directly from
the memory bytes.

| Program on the DOT8 core | Commits | DOT8s | Stalls | Cycles |
| --- | ---: | ---: | ---: | ---: |
| `dot_scalar_c` | 19,207 | 0 | 1,536 | 22,286 |
| `dot_c` | 680 | 96 | 288 | 1,167 |
| `dot_kernel` | 438 | 96 | 25 | 514 |

The C builds use Clang 22.1.8 and LLD targeting RV32I with
`-O2 -fno-unroll-loops`. Counts include fetch, drain and the C call and
return. They compare these programs at the same processor latency.
The original five-stage core takes 20,749 cycles for `dot_scalar_c`.
It faults 96 times in each custom kernel, so its cycle counts for those
kernels are excluded from the comparison.

## Collect fresh evidence

Use the [CAE prerequisites](rv32_surf.md). Run both commands from
`wave-rv32/` and save the printed result directories as `cycle` and `pulse`.

```sh
../wave-lab/scripts/cae.sh wave-rv32-dot
../wave-lab/scripts/cae.sh wave-rv32-dot-pulses trace
python3 -B tb/rv32_surf_dot8.py --record "$cycle" "$pulse"
```

The last command replaces the saved comparison after checking both
simulations against the same binary images and requiring identical
CPU traces. Omit `trace` to record just the first eight capture pairs in
`simulation.log`. With `trace`, the launcher checks every pair against
the CPU returns and requires 640 ps between the two samples. The timed
model uses a 6,200 ps CPU period, a 380 ps high phase and the registered
scalar arithmetic model. Only DOT8 uses the two traveling half-word
pulses in this test.

The baseline and the extension run 13 programs. On the DOT8 core,
`D` records the PC and both packed operands. Two edges later, `P`
records the low and high four-lane sums in that order. A dependent ALU
reader waits two cycles for the combined result in WB. An immediately
following store can issue without waiting for its data and take it from
WB when the store reaches memory.

`dot_burst` issues 4,096 independent DOT8s on consecutive clocks.
`dot_directed` exercises competing scalar and DOT8 writers, a bad load
hiding a pending result, store forwarding, x0, branch squashes and
134 reserved function encodings. Before the programs, the bench resets
with three accepted DOT8s in the pipeline. The full pulse log thus
contains 4,310 pairs for 4,307 program launches.
