# Replay two consecutive instruction pairs in one adder

[bench.py](bench.py) connects the [five-pulse generator](../../../../wave-physical/surfing/burst_clock/control.py)
to the actual selector gates, [registered 32-bit ADD/SUB circuit](../../physical/README.md)
and 32 saved-answer flops. All devices share a 1.80 V supply at 25 °C.
The test uses the 6,200 ps CPU period and nominal interconnect estimates.
It covers two active CPU cycles and the start of an idle cycle.

## Replay the instructions

The [selected records](inputs.json) come from the `independent` program
in the [dual-issue core](../../dual/rv32_surf_dual.sv). The cycle and
timed CAE runs agree on the issue, arithmetic and retirement records.
[operands.py](operands.py) decodes each destination and checks the
requested operation and retired value against the first four rows of
[cpu.hex](../../physical/cpu.hex). The operand column packs `{sub,b,a}`.
All values below except cycles and register numbers are hexadecimal.

| Issue | PC | Instruction | A | B | Retire | Write |
| ---: | ---: | --- | ---: | ---: | ---: | --- |
| 11 | 40 | ADD | ffffffff | 00000001 | 14 | x1 = 00000000 |
| 11 | 44 | SUB | 00000000 | 00000001 | 14 | x2 = ffffffff |
| 12 | 48 | ADDI | 80000000 | ffffffff | 15 | x3 = 7fffffff |
| 12 | 4c | SUB | 00000001 | ffffffff | 15 | x4 = 00000002 |

Input sources drive 130 launch D pins 400 ps before the CPU edge.
The source clock has a 100 ps ramp and 380 ps high time. The clear
signal releases 600 ps before the first rising edge. The request is
high across both active edges and drops 400 ps before the third.
Each burst drives the adder five times. The last three pulses repeat
the second word. They carry no additional instructions.

The [pilot](pilot.json) replaces only the arithmetic circuit with a
lumped 82.12 fF clock load, 19.7 fF per input and static output pins.
It tests the selector with its 130 input flops and the local clock
with its 32 saved-answer flops. Its first rising edge arrived 1,542.176 ps
after the CPU edge. The next edge followed 760.142 ps later. Select
rose 19.740 ps after the first clock. The 33 switching inputs crossed
half supply 431.458–460.167 ps after that first clock.

## Follow both words through the adder

In the [connected trial](results.json), every changing input crossed
half supply 431.341–459.226 ps after its burst's first clock. The clock
spacing was 760.108–760.194 ps. The table gives the first rising edge
from the corresponding CPU edge and the overlap between complete
transmitter and level-8 buses. Times are in ps.

| PCs | First clock | Simultaneous bus activity | Last TX of word 1 before first RX of word 0 |
| --- | ---: | ---: | ---: |
| 40, 44 | 1,541.272 | 183.593 | 529.002 |
| 48, 4c | 1,540.509 | 181.789 | 522.550 |

![Measured second burst with both full-bus overlap and result timing](waveform.svg)

The [plot](waveform.py) shows the second command because its saved
value changes from the previous command. The first command's zero
answer already matched the initial register state. On the second
command all bits of the saved answer were stable by +4,812.5 ps and
the direct answer by +5,137.5 ps. The first command's direct answer
settled at +5,192.5 ps. The slowest unbuffered macro Q settled at
+5,117.5 ps. The [controller timing screen](../tt.json) uses +5,140 ps
at that pin and charges the isolation buffer to the remaining path.
All four reads matched the retired values.
The plot keeps samples to within 5 mV of the original trace's linear
interpolation. The measurements use the full binary trace.

The adder accepts a pair of independent words each 6.2 ns, or
**0.323 useful additions or subtractions per ns** when both slots
are full. The 760 ps spacing applies within a burst. The three
repeated words and the gap between bursts count toward elapsed time.

All ten launches passed at every measured driver and receiver pair.
The tightest guarded transmitter lead and trail were 76.978 and
116.332 ps. Capture setup and hold cleared by 135.900 and 183.057 ps.
The saved-answer bank cleared setup by 129.602 ps and hold by
358.398 ps. The 14.65 ns trace used 2,878.265 pJ, or 719.566 pJ
per useful operation with four useful words.

## Check a connected transient

[measure.py](measure.py) measures the individual latch and output-flop
clock pins, data slew and 10–90% stable intervals. It checks every
transmitter D throughout the local 10% strobe interval and applies
the [guarded TT budgets](../../../../wave-physical/surfing/dot8/measure.py).
It checks the polarity, pulse count, minimum peak and joint reset of
65 transmitter pairs, 1,093 arithmetic outputs and 32 receiver inputs.
The overlap interval is the intersection of the half-supply high times
on the 65 active rails of the second transmitter word and the 89 active
level-8 rails of the first word. It also records how far the last
transmitter of word 1 precedes the first receiver of word 0.

The adder captures the first answer on the fourth local edge and
the second on the fifth. The saved bank sees the previous adder Q
on that fifth edge. Its output and the isolated second answer each
drive 6 fF per bit. Both buses must carry the expected value through
the next CPU edge with at least 20 ps on either side. Supply energy
integrates the full transient including startup, repeated pulses and
the idle tail. It excludes the ideal slow clock, request, reset and
operand sources.

The CPU controller, memories, global clock tree and routing are outside
this transistor test. The [controller screen](../README.md#read-the-timing-and-storage-estimates)
budgets the remaining slow paths separately. The [first extracted
adder](../../physical/README.md) failed its standalone timing and pulse
checks. Its routed capacitance changes the clock load and each launch
and capture path. The nominal bench cannot establish extracted operation.

## Reproduce

Run from `wave-rv32` with the sibling [physical checkout](../../../../wave-physical/surfing/README.md).
The saved operands, generated decks, timing budgets and plot can be
checked without running ngspice.

```sh
unit=surfing/control_burst/physical
python3 -B "$unit/operands.py"
python3 -B "$unit/measure.py" --pilot
python3 -B "$unit/measure.py"
python3 -B "$unit/waveform.py"
```

Use the [CAE helper](../../../../wave-lab/README.md) to retrieve
`wave-rv32-dual` and `wave-rv32-dual-pulses` runs for another trace
comparison. Replace the two placeholders with their run directories.

```sh
python3 -B "$unit/operands.py" --runs build/vcs/run.CYCLE build/vcs/run.PULSES
```

For a fresh transient, use ngspice with KLU and the pinned SKY130 models.
The first run fetches and verifies five additional HD cell definitions
in the temporary directory. Each output directory must be new. Leave
off `--simulate` to inspect the generated `run.sp` without starting
the solver.

```sh
work=$(mktemp -d)
nice -n 15 python3 -B "$unit/bench.py" "$work/pilot" --pilot --simulate
python3 -B "$unit/measure.py" "$work/pilot" --pilot
nice -n 15 python3 -B "$unit/bench.py" "$work/pair" --simulate
python3 -B "$unit/measure.py" "$work/pair"
python3 -B "$unit/waveform.py" "$work/pair"
```

The last command compares the exact trace payload to the saved hash.
The measured deck used ngspice 45.2 with one thread and a 5 ps maximum
step. If a solver change alters the waveform, inspect the new
`$work/pair/results.json` and its pin margins before updating the
recorded measurement and plot with `--record`.
