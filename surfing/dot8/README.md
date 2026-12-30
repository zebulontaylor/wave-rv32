# Run eight products on one four-lane network

The [optional RV32 instruction](CORE.md) sends the lower four lanes
and then the upper four lanes of each operand through a single DOT4.
A launch sampled at CPU edge n supplies two registered 10-bit sums
after edge n + 1. An independent request can start on that same edge.
Synchronous reset clears pending requests and validity. The CPU handles
the final 11-bit addition and retirement.

The [cycle model](rv32_surf_dot_exec.sv) reuses one combinational
instance. It holds the first result on the falling edge and the second
on the next rising edge. This phase split defines functional order only.
Use the [event model](rv32_surf_dot_pulses.sv) to observe overlapping
pulses. Its arithmetic path has no intermediate registers.

## Follow one instruction

The CAE [trace record](witness.json) links the following events to
`dot_burst` cycle 23 at PC `0x50`. The instruction reads `0xaf26032d`
and `0xcd6e8ae6`. Each local word packs operand B above operand A.

| Event | Time from CPU issue (ps) | Data |
| --- | ---: | --- |
| First local root edge | 1200 | Lower lanes, `0x8ae6032d` |
| Second local root edge | 1840 | Upper lanes, `0xcd6eaf26` |
| Both useful waves active | 2811 | Level 6 reads `0x00a5`, level 1 reads `0xc0c0dddd00600ee0` |
| Read shared registered output | 4131 | Lower sum 136 |
| Read it again | 4771 | Upper sum 411 |
| Next CPU edge | 6200 | Both partials enter the CPU registers |

At the overlap probe, all 14 earlier level-6 signals and all 64 later
partial products have exactly one active rail. The first fitted RX
pulse begins 89 ps later. The two reads come from different times on
the same ten pins. The CPU writes 547 to x4. The checker matched both
captures for 4,307 program requests, including 4,096 consecutive
instructions, plus three bursts in the reset test. Cycle and pulse
runs have identical CPU event logs.

## Timing and physical scope

The [registered DOT4 route](../../../wave-physical/surfing/registered_route/dot4_reg.json)
supplies 32 dual-output transmitters, 242 data gates including 58
alignment relays, and ten receivers. [extract.py](extract.py) follows
the launch latches, inverters, TX pins, gate polarities and receiver
connections into [dot4.json](dot4.json). The final outputs use levels
9–11. The graph belongs to this specific route.

The [timing fit](timing.json) uses the [TT driven-dot measurement](../../../wave-physical/surfing/root_drive/README.md)
with coupled route parasitics. It reduces observed half-supply crossings
to integer medians per level and shifts the effective assist window
where necessary to model inertial rise and reset. Receiver, capture
clock and clock-to-Q delays use per-bit medians. The 640 ps generator
period, 329 ps high time, 76 ps operand offset and 2931 ps read are
fixed. The original six-word transistor burst had at least 24.58 ps
between the last new product rise and the first old RX rise. Its
tightest guarded capture hold margin was 6.146 ps.

The CPU model starts an ideal burst 1200 ps after an accepted request.
After the two useful words, three more local edges repeat the high
half to drain the registered bank. Idle slots issue no burst.
Each modeled pulse must be one-hot and return to zero before reuse.
The 89 ps probe interval applies to the median event model. It gives
no guarantee on skew, setup, hold, supply noise or pulse width for
the synthesized controller or arbitrary operands. The physical
measurement covered a different stimulus with six useful clocks.
The CPU timing experiment uses a cycle-level scalar ALU.

## Reproduce

From `wave-rv32`, use Python 3.10+, Yosys and the sibling checkouts.

```sh
python3 -B surfing/dot8/emit.py --check
python3 -B surfing/dot8/prove.py
python3 -B surfing/dot8/test_executor.py
```

The [proof](prove.py) reduces each sum/carry group using
`parity + 2 × carry = sum(inputs)` and checks the resulting 64 weighted
terms against [dot4_wave](../../../wave-array/rtl/dot4.sv).
Yosys checks both emitted rails against single-bit equations.
The [wrapper proof](properties.sv) exposes the certified instance's
ports and supplies unconstrained replies at every edge. It checks
the full operand order, result order, validity and reset over nine
alternating half-cycles, starting both from reset and from arbitrary
state. These checks cover logic and protocol. Timing comes from the
separate measurements and event run.

To rebuild the inputs, follow the [routed clock example](../../../wave-physical/surfing/root_drive/README.md#reproduce)
for `dot4_reg` with `--full`, then check the matching raw payload.
Omit `--check` on extraction and emission to regenerate the files.

```sh
python3 -B surfing/dot8/extract.py /path/to/dot/trace.raw --check
```

Run both CAE variants and use their retrieved directories for the
[trace checker](witness.py). The `trace` option prints both samples
of every request. Without it the default log includes the first eight.

```sh
../wave-lab/scripts/cae.sh wave-rv32-dot
../wave-lab/scripts/cae.sh wave-rv32-dot-pulses trace
python3 -B surfing/dot8/witness.py build/vcs/run.CYCLE build/vcs/run.TIMED
```

The checker verifies every chronological read, the overlap values,
the CPU partials and the final writes. It reports the first eight
pairs and the matched overlap instruction in the format of
[witness.json](witness.json).
