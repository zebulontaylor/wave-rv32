# Capture a 32-bit surfing result on a clock edge

The [registered SKY130 circuit](../../../wave-physical/surfing/compile_io/)
implements the same [ADD/SUB graph](../exec/graph.json) used in the
[processor](../README.md). The [placement](preflight.json) fits 1,864
cells in 40,367.4656 µm² of occupied area. This includes 65 transparent-low
HD latches, 65 transmitters, three timing chains, 15 logic levels, 32
asynchronous receivers and 32 rising-edge HD flops. The timing network
drives 1,158 pulse pairs. Of the 1,093 logic cells, 925 are relays.

[Global routing](../../../wave-physical/surfing/compile_route/evidence/executions/rv32_exec.json)
ran out of track capacity at 55% target occupancy. The automatic retry
increased the site budget by 15% and used seed 38. The
[second layout](../../../wave-physical/surfing/compile_io/evidence/routes/rv32_exec.json)
occupies 85,439.4432 µm² of row area. OpenROAD routed 3,074 nets with
zero router violations. Extraction connected 4,908 sink pins with 6,340
resistors, 9,042 ground capacitors and 20,437 coupling capacitors.
The [mask inspection](../../../wave-physical/surfing/compile_io/ROUTING.md)
identified a met2 hole at a pin. The SPEF describes the original
router output, before any mask correction.
The `estimated` cases use nominal loads on the same cells.
The `extracted` cases use that coupled signal network.

One ideal source drives the clock trees. Clock and external data ramps
take 80 ps from rail to rail. Each output drives 6 fF. The external data
phase is the ramp center relative to the rising root edge. A negative
phase means the operands arrive before that edge. Capture at `n + k`
uses the clock at each flop, including its delay from the root.
The fixed read samples the registered ports with a 20 ps guard on both
sides. The processor's launch logic and paths back from those ports are
outside the transistor circuit. See the [controller timing](../../timing/surf/README.md).

## Read the measurements

The [training words](train.hex) alternate addition and subtraction.
The first two results switch every bit, from zero to all ones.
The [independent operands](cpu.hex) come from [six consecutive launches](cpu.json)
in the CAE `independent` program, cycles 19–24. They include
`0xffffffff + 1`, `0 - 1` and `0x80000000 - 1`. The first hex column
packs `{sub, b, a}`. The second is the 32-bit result. Every drain clock
repeats the last operand. The benches apply no invalid launches.

The [first TT trial](measurements/estimated-tt-760-152-train/results.json)
captured all four words at `n + 3`. At 760 ps with data centered 152 ps
early, input bit 20 was stable for 18.708 ps before the second
transmitter pulse. The 20 ps requirement rejects the setting despite
128 correct registered bits. The [shared phase calculation](../../../wave-physical/surfing/compile_io/schedule.py)
uses the worst lead and trail margins of all inputs to select one new
phase on a 5 ps grid. Moving the data 255 ps ahead of the clock
[cleared the launch check](measurements/estimated-tt-760-255-train/results.json)
by 64.401 ps. Setup and hold at the output flops cleared their guards
by 132.815 and 185.184 ps respectively.

Both settings below passed the nominal-wire transistor tests on the
six CPU launches. Each row uses the same period, high time, phase,
capture index and port read as its four-word training run. The launch
column gives the smallest margin across latch and transmitter checks.
The setup and hold columns use actual capture clocks and the
[corner-specific timing budgets](../../../wave-physical/surfing/registered_pvt/limits.py).
All times are in ps.

| CPU burst | Period / high | Input phase | Launch | Setup | Hold | Read from launch | pJ per useful word |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [TT, 1.80 V, 25 °C](measurements/estimated-tt-760-255-cpu/results.json) | 760 / 380 | −255 | 64.412 | 132.816 | 185.198 | 3,230 | 464.224 |
| [FF, 1.95 V, −40 °C](measurements/estimated-ff-530-106-cpu/results.json) | 530 / 265 | −106 | 8.353 | 225.320 | 6.186 | 2,252 | 525.373 |

The FF hold margin is close to twice the 3 ps maximum timestep.
Each burst includes four extra active drain clocks. The energy
integrates supply current through startup, all ten clocks and the
quiet tail, then divides by six. It excludes the ideal input sources.
To isolate active operation, `interval_pj` in each `timing.json`
splits the integral at every rising root edge. The first and last
entries cover the time before and after those edges. Intervals
starting at edges 3, 4 and 5 have both a useful launch and a useful
capture. The three intervals averaged 281.174 pJ at TT and
318.787 pJ at FF.

The [FF pulse model](../../../wave-eda/surfing/transfer/backannotate/hold530_context.json)
flagged a hold risk on bit 2 at cycle 78 of the CPU program. A separate
[replay of cycles 75–78](measurements/estimated-ff-530-106-challenge/results.json)
used the original 530 ps setting. The model predicted −5.790 ps of
hold margin. The last SPICE sample above 90% of the supply preceded
the falling transition at 3,032.5 ps. The local clock rose at
2,991.320 ps. Subtracting the 38 ps hold budget leaves 3.180 ps.
This passes the check by about one simulation step. The forecast
range of −31.593 to +20.013 ps includes both outcomes.

At [SS, 1.40 V and −40 °C](measurements/estimated-ss-2650-960-train/results.json)
the 2,650 ps trial used a 1,160 ps high phase and data 960 ps early.
All 128 training bits matched at the fixed read. The circuit failed
the electrical checks. Input 20 missed the transmitter lead
requirement by 153.413 ps. Receiver D3 was still changing at its
12,635.782 ps clock edge. The measured transitions project
2,329–2,618 ps for three-cycle capture and 3,490–5,244 ps for
two-cycle capture. Those ranges account for receiver setup and
hold. Launch and pulse checks can narrow them further.

### Check the first capture separately

The output flops have no reset. At SS, outputs 19, 22, 23 and 28
[started near 0.810 V](measurements/estimated-ss-2650-960-train/startup.json)
in the simulator's DC solution. Their first falls crossed 50% and
10% of the supply without crossing 90%. This fails the full-trace
test even when all subsequent outputs are correct.

The [startup check](startup.py) reports a second verdict under
`after_fill` for this condition. The first edge writes the cleared
receiver value before a result is valid. All 32 outputs must reach
zero at least 20 ps before the next root and stay low through 20 ps
after it. From that interval onward the outputs must cross 10%, 50%
and 90% in the same sequence. Every receiver and every D pin keeps
the full-trace checks. The regular capture test still uses every
clock, including the first, and all useful and drain words.
At 2,650 ps the bank cleared by 2,854 ps, ahead of the second root
at 3,975 ps. The separate test still failed at an unsettled D2 pin.

At [3,800 ps](measurements/estimated-ss-3800-1400-train/results.json)
the clock stayed high for 1,450 ps, inputs arrived 1,400 ps early
and the flops captured on `n + 2`. The same four outputs started
between rails, so the full-trace verdict remains a failure. All 32
outputs [cleared by 3,439 ps](measurements/estimated-ss-3800-1400-train/startup.json)
before the second root at 5,700 ps. Every subsequent check passed
on the four training words. Launch, setup and hold margins were
380.604, 626.776 and 1,434.224 ps. This setting has no independent
SS burst.

### Count in-flight words

In the [comparison](summary.json), `overlap` counts a useful word from
its last transmitter rise to its first receiver input rise at half
supply. At the original phase, launch 2 finished encoding at
2,229.609 ps. A receiver had already seen the first bit of launch 0
at 1,998.439 ps. At most two complete words overlapped, even though
the controller carried three outstanding tags.

Three words can still have active pulses at the same instant.
At the adjusted phase, launch 2 finished encoding at 2,229.411 ps.
All 65 of its transmitter pulses were high. At least 325 logic cells
still carried launch 1, and all 32 receiver inputs for launch 0
were high on their active rails. The last of those receiver inputs
fell at 2,428.601 ps. The `simultaneous_three` entries give a lower
bound on the time shared by all new transmitters, one middle gate
and one older receiver pulse. All pulse times here use half-supply
crossings.

The `timing.json` period ranges project capture setup and hold from measured transition
times. Changing the period can change those transitions.

## What changed after routing

The [coupled TT trial](measurements/extracted-tt-760-255-train/results.json)
replayed the passing 760 ps training schedule. It failed 11 of the
128 useful bits at the fixed read and both guard samples. The
registered words were `00000000`, `3717ffff`, `f2ec8973` and `ffffffff`.
The transmitter hold check missed by 80.067 ps. The measured D-pin
transitions project a three-cycle period range of 832–985 ps.

Changing only the capture edge would leave electrical failures.
All 9,264 timing pulses crossed half supply, yet the timing checker
flagged 44 pins. The [pulse records](measurements/extracted-tt-760-255-train/timing.json)
show how the first pulse weakens along a loaded timing branch.
The shaper output `b2_10` reached 1.865 V. Its buffered leaf
`p2_10_l2` reached 1.196 V and gate input `f841` reached 1.191 V,
below the 1.620 V requirement. The delayed stop input `b2_neg12`
fell at 1,783.541 ps, before `b2_clk10` fell at 1,928.467 ps.
A longer high phase at the root would leave this earlier stop in place.

Only 8,724 of 8,744 expected gate pulses crossed half supply.
The data rail `t940` peaked at 1.416 V on its first pulse. On
the relay chain from input bit 20, seven expected pulses merged
into one high interval on `n974`, from 2,559.024 to 7,801.936 ps.
The nominal-wire results therefore describe the circuit before
the routed signal loads are applied.

### Screen the first pulse on alternative routes

The [first-pulse test](first.py) changes only the transient stop time
of a complete TT training deck to 3,200 ps. The source period is
880 ps, high for 380 ps, with data 215 ps early. It checks the first
active data pulse of each pair and every timing input against the
1.620 V threshold. All first pulses crossed half supply and fell
before the cutoff, yet every layout had weak timing inputs.

| Coupled layout | Weak timing pins | Lowest timing peak | Weak data pins |
| --- | ---: | --- | --- |
| [Route guides](probes/rv32_guides.json) | 20 of 1,158 | `f689` 1.559 V | `t940` 1.424 V |
| [Wire feedback](probes/rv32_feedback.json) | 110 of 1,158 | `f754` 1.233 V | `t938` 1.577 V |
| [Increment graph](probes/rv32_increment.json) | 32 of 811 | `f427` 1.365 V | None |

Wire feedback restored `f841` to 1.642 V and `t940` to 1.824 V but
weakened other pins. The third layout uses a [different ADD/SUB
graph](../../../wave-physical/surfing/compile_io/evidence/increment/)
with 1,450 cells and 813 pulse pairs. Two pairs share timing inputs
with their neighbors. These tests cannot qualify later pulses,
reset between words or registered results.

## Match the controller clock

The estimated TT training circuit produced a stable word 542.5 ps
after root edge `n + 3`. A dependent input ramp centered 255 ps before
edge `n + 4` would already have started 77.5 ps earlier, even with no
bypass delay. [The mapped controller](../../timing/surf/README.md)
also misses the 760 ps period.

The [8,000 ps trial](measurements/estimated-tt-8000-255-pair/results.json)
keeps the high pulse at 380 ps and captures on `n + 1`. The first
two CPU launches use the same operands at both latencies. The first
produces zero and the second produces all ones. One repeated word
drains the circuit. The 64 registered bits passed at 9,000 ps after
each launch. The supply delivered 836.316 pJ for all three clocks.
This slower setting carries one word at a time.

The [retimed controller](../../timing/retimed/README.md) uses a
6,200 ps clock. The same arithmetic pair passed at both ends of
the input range below. Each transient uses a uniform phase for
all 65 input bits, 380 ps high, capture at `n + 1` and a 7,200 ps
read. Only the second launch changes the operands. The first is
present at startup. The two runs probe fixed arrival times, leaving
clock skew between blocks, input glitches and mixed per-bit arrival
times for integrated timing checks.

| Input transition | Smallest launch margin (ps) | Output setup / hold (ps) | Total pJ |
| --- | ---: | ---: | ---: |
| [500 ps after the prior root](measurements/estimated-tt-6200-5700-pair/results.json) | 101.780 | 255.290 / 1,741.193 | 836.286 |
| [255 ps before the current root](measurements/estimated-tt-6200-255-pair/results.json) | 99.491 | 255.290 / 1,741.192 | 836.309 |

The [Fast controller](../../timing/control/README.md) has a shorter
critical path. Its CAE run produced the same scalar launch stream
as the one-cycle core on the independent program. The [4,600 ps
trial](measurements/estimated-tt-4600-255-pair/results.json) captured
both words on `n + 1` with a 380 ps high phase and data 255 ps early.
The registered word was stable 542.5 ps after the capture root.
All 64 bits matched at 5,600 ps after launch and at both guards.
Setup and hold margins were 259.290 and 1,743.192 ps. The supply
delivered 836.302 pJ over the entire burst, including 283.230 pJ
between the second and third root edges. The circuit includes one
arithmetic instance with estimated wires.

The [target controller](../control/CORE.md) uses a second copy of this
graph. The [branch target inputs](control.json) use the first four
consecutive PC-relative additions of
[`control_adversarial`](../../tb/rv32_surf_control.py). Three
untaken branches still request their candidate targets. A fourth
branch redirects to `0x18`. The sequence includes `0 - 4096` and
`4 + 4094`, which carries into bit 12. The [packed words](control.hex)
use the same adder with `sub = 0` and signed offsets represented
in two's complement. The [nominal-wire transient](measurements/estimated-tt-6200-255-control/results.json)
tested one copy at 6,200 ps with a 380 ps high phase and inputs
255 ps early. All 128 target bits matched at the 7,200 ps read and
both guards. Launch, setup and hold margins were 101.780, 255.290
and 1,706.184 ps. The four launches and one drain cost 1,406.766 pJ
including startup and tail. The three intervals with both useful
launches and captures averaged 282.853 pJ each.

## Replay the checks

Start in `wave-rv32` with Python 3.10+ and the sibling checkouts.
The offline check recomputes ADD/SUB answers, pulse counts, overlap,
guarded reads and capture timing from the archived reports and pin
events. It verifies the recorded failures as well as passes. Raw
voltages and the supply integral require a fresh simulation.

```sh
python3 -B surfing/physical/report.py
```

To verify the CPU inputs, run the [CAE regressions](../README.md#run-the-checks).
Replace `run.SURF`, `run.FAST` and `run.CONTROL` with the directories
printed by their respective commands.

```sh
../wave-lab/scripts/cae.sh wave-rv32-surf
../wave-lab/scripts/cae.sh wave-rv32-fast
python3 -B surfing/physical/burst.py build/vcs/run.SURF/launch_3_independent.log \
  --fast build/vcs/run.FAST/launch_1_independent.log
../wave-lab/scripts/cae.sh wave-rv32-control
python3 -B surfing/physical/burst.py --control build/vcs/run.CONTROL/target_control_adversarial.log
```

To regenerate the placement, set [`SKY130HD`](../../../wave-physical/README.md)
and use a fresh work directory. This step requires a C++17 compiler.

```sh
work=$(mktemp -d)
(
  cd ../wave-physical
  base=../wave-rv32/surfing
  python3 -B -m surfing.compile_io.route "$base/exec/graph.json" \
    "$base/physical/train.hex" "$work/plan" --optimize --attempts 3 --seed 37 --inputs-only
)
cmp "$work/plan/preflight.json" surfing/physical/preflight.json
```

For a coupled simulation, unpack the archived route into the work
directory. Keep the directory name `rv32_exec`. To rerun both routing
attempts from scratch, use the [OpenROAD recipe](../../../wave-physical/surfing/compile_io/ROUTING.md)
in a separate directory.

```sh
routes=../wave-physical/surfing/compile_io/evidence/routes
tar xJf "$routes/rv32_exec.tar.xz" -C "$work"
```

Use ngspice with KLU and the [SKY130 models](../../../wave-physical/surfing/README.md)
to reproduce a transient. Choose a key under `runs` in [summary.json](summary.json).
Supply `--route "$work/rv32_exec"` for an extracted case.
With `--stage`, the [rebuild script](rebuild.py) checks the deck and
model hashes, including the wire network. A new SPEF header date alone
does not change the circuit. Omit `--stage` and choose a new directory to
simulate and compare the sample payload. Electrical failures return
status 1 even on an exact replay.

```sh
nice -n 15 python3 -B surfing/physical/rebuild.py \
  estimated-tt-760-152-train "$work/initial" --stage
nice -n 15 python3 -B surfing/physical/rebuild.py \
  extracted-tt-760-255-train "$work/coupled" --route "$work/rv32_exec" --stage
```

To check the three first-pulse decks, use the same work directory.
Omit `--stage` to repeat the 3,200 ps measurements in new directories.
Weak or missing pulses return status 1 after a matching replay.

```sh
for name in rv32_guides rv32_feedback rv32_increment; do
  tar xJf "$routes/$name.tar.xz" -C "$work"
  nice -n 15 python3 -B surfing/physical/first.py \
    "$work/$name" "$work/$name-start" --stage
done
```
