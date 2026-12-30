# Check forwarding and retirement on RV32 programs

Run the [reference core](../README.md#cpu-contract) and the
[surfing core](../surfing/README.md) against the same eight programs.
From `wave-rv32/` use Python 3.10+, Clang and LLD with RV32I support,
and the [CAE launcher prerequisites](../../wave-lab/README.md#run-vcs-on-cae).

```sh
../wave-lab/scripts/cae.sh wave-rv32-surf
```

The [generator](rv32_surf_programs.py) assembles the test words locally
and compiles two versions of a [C checksum loop](rv32_surf_checksum.c).
The [testbench](rv32_surf_tb.sv) runs the original five-stage core
and the dual-rail graph with one, two, three and five cycles from launch
to registered capture. The [checker](rv32_surf.py) runs each image
sequentially in Python and predicts dependencies separately. It checks
the PC, instruction, fault, destination and value on every retirement,
plus each memory request and its data one cycle earlier. An extra
wrong-path store fails even if the core discards its retirement.

Look for `PASS wave-rv32-surf` and exit code 0 for both log transfer and
validation in the printed `build/vcs/run.*/summary.log`. A simulator
message saying the traces are complete precedes the independent checks.
The directory includes `programs.hex`, source snapshots, input hashes,
VCS logs and per-program counters in `rv32_surf.json`.

To test a [graph selected by the compiler](../surfing/exec/README.md#run-a-graph-selected-by-the-compiler),
set `run` to the local exploration or trial directory and run
`../wave-lab/scripts/cae.sh wave-rv32-selected "$run"`. The launcher checks
both rails before staging the new graph and repeats the same five CPU
runs. The output directory includes `selection.json` with the graph hash
and receiver levels.

The [DOT8 comparison](rv32_surf_dot8.md) adds the optional custom-0
instruction, two packed C kernels and a test for the two captured halves.
It runs all eight common programs before any extension-specific tests.

To compare branch timing, the two-wave adder and the wider logic
executor, run the [controller regression](rv32_surf_control.md).
For a core with only the PC on the global clock, check the
[local RF pulses and held memory requests](../surfing/pc_only/bench/README.md).

## Cycles and stalls

Each entry gives **cycles / stalls** from the first fetch to the final
WB, including redirects and pipeline fill. The reference uses
`PIPELINED_SLL=0`. L is the surfing receiver latency in clocks.
The compiled images below use Clang 22.1.8 with `-O2 -fno-unroll-loops`.
Different compiler versions can change the instruction schedule.

| Program | Commits | Requests | Reference | L = 1 | L = 2 | L = 3 | L = 5 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `original` | 58 | 8 | 85 / 3 | 96 / 13 | 108 / 24 | 120 / 35 | 144 / 57 |
| `shifts` | 18 | 3 | 28 / 2 | 33 / 6 | 38 / 10 | 43 / 14 | 53 / 22 |
| `independent` | 10,256 | 0 | 10,260 / 0 | 10,261 / 0 | 10,262 / 0 | 10,263 / 0 | 10,265 / 0 |
| `directed` | 67 | 12 | 98 / 7 | 117 / 25 | 139 / 46 | 162 / 68 | 208 / 112 |
| `dependency` | 256 | 0 | 260 / 0 | 516 / 255 | 772 / 510 | 1,028 / 765 | 1,540 / 1,275 |
| `mixed` | 4,347 | 893 | 4,680 / 55 | 4,892 / 266 | 5,219 / 592 | 5,623 / 995 | 6,554 / 1,924 |
| `sum` | 775 | 193 | 1,165 / 0 | 1,358 / 192 | 1,552 / 385 | 1,746 / 578 | 2,134 / 964 |
| `sum4` | 493 | 193 | 595 / 0 | 597 / 1 | 648 / 51 | 747 / 149 | 945 / 345 |

After 16 setup instructions, `independent` launches 10,240 ADD, SUB
and ADDI operations on consecutive clocks. In `dependency`, each ADDI
after the first reads the previous result and waits L clocks. With L = 3
this reduces throughput from nearly one retirement per cycle in the
independent program to 0.249 in the chain.

The C loops read 192 words starting at byte address 64 and store
`0x9b3da560` at byte address 4. The checker computes that sum directly
from the initial RAM values and requires all 192 reads in order.
Four accumulators give the compiler more independent work and reduce
loop branches. With L = 3, `sum4` processes 0.257 words per cycle versus
0.110 for `sum`. The reference reaches 0.323 words per cycle on `sum4`.

## Check an operand or a stalled instruction

The `directed` program opens with `ori x1,x0,3`, `addi x1,x0,-7` and
`add x2,x1,x1`. With L = 3, the ADD waits for both operands on cycles 5–7.
On cycle 8 the ADD reads −7 from the receiver on both ports, even
though WB holds 3 for the same register. The program also reverses the
order of ready and pending writers. It exercises writes to x0, negative
offsets, misalignment, unsupported encodings, a backward loop and
two wrong-path stores after JALR. Before running the images, the bench
asserts reset just before the first of several pending stores would take
effect. Any leftover request or return in the next program fails the check.

`original` and `shifts` use the [existing bench's instruction words](rv32_tb.sv).
The `mixed` generator uses seed `0x513a2027` and a small register set
to create repeated writes and short dependencies. With L = 3 its
4,347 instructions use 958 bypasses on A, 492 on B and 29 stores that
consume a simultaneous WB. The checker verifies each EX source selector
at issue and the waiting ports on every stall.

Each `rv32_surf_L.log` starts a section with `program NAME`. Here, L = 0
labels the reference. Rows start with the decimal rising-edge number
and one event code. All remaining fields are hexadecimal.

| Code | Fields |
| --- | --- |
| `E` | Issued PC and two one-hot bypass masks. Bit 0 selects the previous cycle, bit L selects MEM, bit L + 1 selects WB. Zero means no bypass. |
| `S` | Stalled EX PC and two wait bits. The reference records an ID stall with no fields. |
| `R`, `T` | Redirect, then the fetch address on the following edge |
| `L`, `V` | Launch PC, subtract bit, A and B. The V row gives the returned word sampled on edge n + L + 1. |
| `M` | Request PC, write bit, byte address and transferred word |
| `W` | WB PC, instruction, fault, destination and value. Destination zero suppresses the logged value. |

For pulse replay, `launch_3_independent.log` and its counterparts contain
one row per cycle. The columns are `cycle sub a b result launch pc src_a src_b`.
Cycle is decimal. Operands, result and PC are eight-digit hex words.
`rf` means the EX port used no bypass, including immediates and x0.
A bubble has `launch=0` and dashes for both sources.

## Compare the retimed operand reads

From `wave-rv32/`, run

```sh
../wave-lab/scripts/cae.sh wave-rv32-retimed
```

This target adds the [retimed controller](../rtl/rv32_surf_retimed.sv)
at L = 1 and L = 3. The existing cores run alongside it. The checker
requires the `rv32_retimed_1.log` and `rv32_retimed_3.log` event streams
to match their corresponding `rv32_surf_L.log` files cycle for cycle,
including every issue, waiting port and forwarding selector.

The separate `extended.hex` image appends `shadow` to the eight programs.
In each of 864 cases, an older instruction writes x1 and a younger
misaligned load temporarily hides it. The older producer can be ORI,
ADDI or LW. The test places zero to five independent instructions on
each side of the faulting load and tries eight consumer sequences.
One sequence keeps the second operand blocked until a different load
reaches WB. The first operand must retain the older write even after
that value has left every bypass slot. Other sequences repeat the
misaligned load, overwrite x1 again, or use x1 for a branch or store.
The full image retires 7,560 instructions, including 972 faulting loads,
and issues 828 memory requests. It takes 8,465 cycles at L = 1 and
9,511 at L = 3 with either controller.

## Run the pulse models

Run each model separately from `wave-rv32/`. The
[delay profiles](../surfing/exec/TIMING.md) drive simulation events
inside the arithmetic unit. Their periods do not establish a clock
rate for the [mapped processor](../timing/surf/README.md).

```sh
../wave-lab/scripts/cae.sh wave-rv32-pulses
../wave-lab/scripts/cae.sh wave-rv32-calibrated
../wave-lab/scripts/cae.sh wave-rv32-calibrated idle
../wave-lab/scripts/cae.sh wave-rv32-ff
../wave-lab/scripts/cae.sh wave-rv32-ff idle
../wave-lab/scripts/cae.sh wave-rv32-slow
```

The nominal and fitted TT targets use 760 ps and L = 3. The FF target
uses 530 ps and L = 3. The slow target uses an 8,000 ps period with
380 ps high time and L = 1. The launcher generates each fitted model in
`build/rv32_surf/` and saves its HDL, delay profile and source hashes
alongside the logs. Check the [electrical results](../surfing/physical/README.md)
before interpreting a fitted profile as a working circuit.

The models sample different levels for simultaneous active pulses.
A pulse can persist after its word first reaches the receiver.
`SURF_OVERLAP` therefore counts active pulses, while `SURF_PRE_RX`
counts words before the fitted first receiver arrival. The fitted TT
and FF runs both report three active pulses and two words before RX.
The `idle` option qualifies the assist clock at the transmitter.
It sends 13,500 pulses in 19,749 clock slots, including four stores
interrupted by reset.

## Replay the saved programs

The [RV32 timeline](../../wave-lab/traceview/rv32/README.md)
replays the archived instructions without a compiler or CAE access.
Select **Newest writer** to inspect the two forwarded operands at cycle 8.
To regenerate the images as well, use the Clang version in the table
and the [archive replay commands](../../wave-lab/traceview/rv32/README.md#rebuild-the-evidence).
The checker rejects a different binary before comparing events.

Run `python3 -B tb/rv32_surf_test.py` to test the checker locally.
The tests change the archived cycle 8 selector from MEM to the older
WB slot and replace −7 with 3 in a separate copy. Both must fail.
Other tests inject an extra store, a missing valid, a return on a
bubble, wrong store data, an unknown PC and a truncated trace.
