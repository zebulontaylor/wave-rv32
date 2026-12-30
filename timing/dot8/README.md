# Compare two implementations of the DOT8 instruction

The [custom-0 controller](../../surfing/dot8/CORE.md) sends two halves
of an operand pair through one four-lane pulse circuit. To isolate
that choice, the [comparison circuit](parallel.sv) computes two
four-lane reductions in parallel between the same operand registers
and partial-sum registers. Both designs then use the same 11-bit
adder and WB register.

**The conventional reductions fit the 6,200 ps target.** They take
4,074 ps at TT. The controller takes 6,112 ps with either implementation.
Thus the [kernel's cycle savings](../../tb/rv32_surf_dot8.md) also apply
to the conventional design at this clock. The two-wave experiment
demonstrates arithmetic reuse without establishing a CPU speedup.

## What the timing screen includes

The [serial map](serial.json) keeps 64 operand flops, 20 return flops,
the interlock, destination and validity tags, and the final sum.
It exposes both the scalar pulse circuit and the DOT4 circuit at the
boundary. Timing inside those circuits requires separate
[scalar](../../surfing/physical/README.md) and
[DOT4](../../../wave-physical/surfing/dot8/README.md) measurements.
In particular, setup slack on the rest of the CPU does not establish
that both useful outputs arrive on time.

The [parallel map](parallel.json) starts with that exact netlist.
`controller_sha256` matches the serial `mapped_sha256`.
The [insertion script](insert.py) adds the mapped reductions, reconnects
the partial inputs and replaces the external word loads with the actual
parallel gate loads. The scalar boundary remains unchanged. The
[Yosys proof](parallel.ys) checks both halves against unsigned lane
products for arbitrary 32-bit inputs.

| Register path cost (ps) | TT | FF | SS |
| --- | ---: | ---: | ---: |
| Whole controller, either version | 6,112 | 3,808 | 25,230 |
| Parallel reductions only | 4,074 | 2,418 | 18,647 |

The limiting TT path runs from the low bit of the scalar receiver
through load cancellation and forwarding to PC bit 31. Setup slack
is 88 ps and worst register hold slack is 417 ps. The 380 ps high
phase clears the TT pulse width requirement by 89 ps. Both maps
fail register setup and high width at SS.

The [external memory assumptions](../retimed/README.md#project-program-times-with-equal-memory-service)
are identical in both maps. At 6,200 ps TT the remaining timing
budgets are 5,416 ps for instruction reads, 4,366 ps for data reads
and 3,098 ps for stores. They cover the same example 2,500 ps
service interval.

## Connect one shared DOT4

Use the issue edge as time zero. All values below are TT estimates
with the [same ideal clocks and uncertainty](../surf/README.md#clock-and-interface-assumptions)
as the scalar controller screen.

- The 64 operand D inputs transition between +488 and +3,675 ps
  after the preceding edge, with 59–398 ps of 20–80% slew.
  The bank has at least 2,525 ps before issue and 488 ps before
  the next possible change. The complete register path costs 3,904 ps.
- The word bus packs `{b,a}`. Connect `{b[15:0],a[15:0]}` to the
  low serializer input and `{b[31:16],a[31:16]}` to the high input.
  The exposed operand Q outputs and the request each have a 6 fF load.
- Request costs 3,248 ps on the late path. Its early margin is
  485 ps. This covers the [burst generator](../../../wave-physical/surfing/burst_clock/generator.py)
  sampling interval from −350 to +100 ps. The external reset pin
  needs 1,901 ps of setup for the controller. A synchronous reset
  suppresses issue and clears the pending tags.
- Return both 10-bit values for the next CPU edge. With the
  modeled 100 ps transition, the partial-sum flops need 142 ps of
  setup. The zero-delay input assumption leaves 15 ps of hold
  margin. The following 11-bit fold into WB costs 2,926 ps.
- The scalar launch D pins change between +601 and +4,000 ps.
  Their maximum 20–80% slew is 45 ps. The screen assumes the
  scalar macro clock pin tracks the controller clock. A driven
  clock with extra insertion delay needs matched clock distribution
  or a new earliest-launch check.

The screen excludes the global clock tree, interconnect, memory
implementation and variation across the chip. The
[timed VCS model](../../surfing/dot8/README.md) uses a scheduled local
burst. The [transistor experiment](../../../wave-physical/surfing/dot8/README.md)
runs the generator, operand bank, serializer, routed arithmetic and
capture logic together. The CPU controller is outside that deck.

## Estimate occupied cell area

Both maps contain 1,860 flops, including 97 surrogate scalar interface
flops. The serial controller occupies 93,656.0736 µm² before the two
pulse regions. The conventional reductions add 4,640.7008 µm².

Apply the [scalar replacement](../surf/README.md#what-the-mapped-area-includes)
to both totals. Remove the 97 surrogate flops at 20.0192 µm² each
and add 40,367.4656 µm² for the scalar macro. This gives
136,722 µm² for the parallel implementation and 132,082 µm² before
adding the shared DOT4. The
[DOT4 assembly](../../../wave-physical/surfing/dot8/README.md) includes
the 64 operand flops, so subtract their 1,281.2288 µm² once when
adding its area. Keep the 20 CPU partial flops in both estimates.
With a 17,804.576 µm² assembly, the serial estimate is 148,605 µm².
These estimates count cells and exclude placement whitespace.

## Reproduce

From `wave-rv32/` with Python 3.10+, check generated RTL and both
archived maps. The checks include the expected rejection at SS.

```sh
python3 -B surfing/dot8/core.py
python3 -B timing/dot8/check.py
```

Use the [mapping prerequisites](../surf/README.md#reproduce) to
run the parallel arithmetic proof and regenerate both maps.

```sh
export SKY130HD=/path/to/OpenROAD/test/sky130hd
yosys -s timing/dot8/parallel.ys
python3 -B timing/dot8/map.py
python3 -B timing/dot8/map.py --parallel
```

Each mapping writes a fresh directory in `build/timing/`.
See `summary.json` for all corners, `operand.tsv` for individual
operand pins and the per-path reports for setup, hold and slew.
The shared timing scripts use the top alias `rv32_surf_core` after
elaborating `rv32_surf_dot8`.
