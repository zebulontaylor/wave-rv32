# RV32 dual-rail execution

`rv32_surf_exec` accepts one request per rising edge. Set `launch` and present
`a`, `b` and `sub` at edge n. With `sub=0`, it returns the low 32 bits of
a + b. With `sub=1`, it returns a − b modulo 2³². The core supplies the
sign-extended immediate on `b` for ADDI. A request raises `valid` and updates
`result` after edge n + `LATENCY`. A bubble returns `valid=0` and zero data.
Synchronous active-high reset cancels every outstanding request. There is
no backpressure.

## One graph, two execution models

The [registered specification](operation.sv) and [port manifest](operation.json)
feed the [generic compiler](../../../wave-eda/surfing/README.md).
The [area ranking](mapping.json) selected a Brent–Kung prefix network and
the relay scheduler. The [graph](graph.json) has 65 launch bits ordered
from low to high as `a`, `b`, `sub`. Its 15 levels contain 925 buffers,
32 XORs, 28 ANDs, 76 majorities and 32 three-input XORs. Both models
instantiate the same per-node true and false equations, including every
rail swap, from [the compiler's cell library](../../../wave-eda/surfing/lower/prove.py).

- The [synthesizable wrapper](../../rtl/rv32_surf_exec.sv) launches one-hot
  data or all-zero spacers. The [cycle graph](rv32_surf_graph.sv) distributes
  `LATENCY` register stages over level boundaries. After level i, the
  cumulative stage count is floor(i × `LATENCY` / 15). A request is valid
  when every returned rail pair is one-hot. Use positive integer latencies.
- The [timed model](rv32_surf_pulses.sv) has no register cuts inside the
  graph. Continuous gate assignments intersect input pulses with the
  traveling assist window and apply inertial rise and fall delays. The
  launcher sends a complete zero word on every invalid clock. A sideband
  tracks validity while older pulses drain across reset. Receiver latches
  update from the final rails and a clocked register captures the return.
  Monitors sample each level for one-hot data and a return to zero. This
  model uses simulation delays and is excluded from synthesis.

The nominal [timing profile](timing.json) is an event-model example with
uniform 112 ps stage spacing. At a 760 ps period the first TX pulse spans
320–590 ps, the last level spans 2000–2270 ps and the receiver updates at
2100 ps. The next two TX pulses start at 1080 and 1840 ps while the first
wave is still in the arithmetic graph. Capture is at 2280 ps. These are
model inputs. Electrical timing requires an independent transistor test
with the launch and capture circuits and interconnect.

## Pulse overlap and electrical timing

The [estimated-wire TT measurements](../physical/summary.json) use a
760 ps period and a 380 ps high time. The
[initial run](../../../wave-eda/surfing/transfer/backannotate/pre760_profile.json)
at −152 ps input phase returned all four training words but missed the
transmitter input requirement by 1.292 ps. At −255 ps the run passed
with 64.401 ps transmitter margin, 132.815 ps capture setup margin and
185.184 ps capture hold margin. The [fitted event profile](../../../wave-eda/surfing/transfer/backannotate/phase760_profile.json)
uses those median pulses and effective assist windows.

The physical crossings in `estimated-tt-760-255-train` distinguish full
words from pulse tails. The last transmitter of word 1 crossed at 1469.404 ps,
529.056 ps before the first receiver input of word 0 at 1998.460 ps.
The last transmitter of word 2 crossed at 2229.411 ps, **230.951 ps after**
that first receiver input. Thus two complete launches preceded the first
result. When word 2 finished launching, 325 gates carrying word 1 and
all 32 receiver inputs for word 0 were still high. The three waves
shared at least 185.030 ps of activity. The registered result could still
settle 77.5 ps after the next input ramp had to start, excluding immediate
feedback at this spacing.

In the CPU event model the corresponding overlap monitor sampled levels
0, 8 and 15 at phase 596 ps. It checked one-hot data on all three levels
with three consecutive valid tags. Level 15 already drives the receiver.
The [monitor contract](TIMING.md) explains `words` and `pre_rx_words`.
Optional source gating reduced the root pulse count from 19,749 clock
slots to 13,500 enabled edges. This is an activity count. The event model
uses an ideal low-transparent enable latch and has no gate power model.

The [FF profile](../../../wave-eda/surfing/transfer/backannotate/pre530_profile.json)
uses a separate 530 ps period and 265 ps high time. The four-word
estimated-wire training run passed the electrical checks with 6.180 ps
of capture hold margin. Its second full TX preceded the first RX by
291.058 ps. The third full TX followed that RX by 238.934 ps. This
corner measures the arithmetic circuit alone. The controller has
separate [timing constraints](../../timing/surf/README.md).

The single-cycle model uses the [TT8000 fit](../../../wave-eda/surfing/transfer/backannotate/slow8000_profile.json)
from two estimated-wire operations with a 380 ps high time. It checks that the
request sampled 255 ps before the edge matches the launch. The local
receiver captures 215 ps after the next edge and Q becomes visible
550 ps after that edge. The setup comparison checks two instants.
It does not constrain the analog input slope or check for intervening
glitches. This slow mode carries one arithmetic wave at a time.

## Reproduce

Run from `wave-rv32` with Yosys, Python 3.10 or newer and the sibling
checkouts available.

```sh
python3 -B surfing/exec/generate.py --refresh --check
python3 -B surfing/exec/prove.py
python3 -B surfing/exec/pulses.py --check
python3 -B surfing/exec/test_profile.py
```

The first command regenerates the automatic candidate ranking and graph
in a temporary directory, checks RTL equivalence and compares the files
with the stored cycle model. To replace the snapshot after a compiler
change, omit `--check`. A changed graph requires a matching
[delay profile](TIMING.md). The timing generator rejects invalid windows
and a different graph digest.

The second command proves both settled graph rails against the registered
specification. It also runs the [independent execution miter](properties.sv)
for `LATENCY` values 1, 2, 3 and 5. The startup proof uses `LATENCY + 4`
SAT steps with reset asserted initially. A second proof starts from
arbitrary state and checks the return after the full request window.
Subsequent resets, launches, operands and operations are unconstrained.
The miter compares validity and data, including invalid returns. The last
two commands check source freshness, identical gate equations and timing
profile validation.

The [pulse generator](pulses.py) reads the
[calibrated](profiles/calibrated.json), [FF](profiles/ff.json) or
[slow](profiles/slow.json) recipe. It writes `rv32_surf_<variant>.sv`
and an exact copy of its input fit, `<variant>_profile.json`, under
`build/rv32_surf/`. The slow recipe adds the single-cycle boundary
timings when generating its HDL. Use `--check` to compare an existing
build or `--profile FILE` to replay a saved fit. CAE stages and checks
the files automatically.

```sh
python3 -B surfing/exec/pulses.py --variant calibrated
python3 -B surfing/exec/pulses.py --variant ff
python3 -B surfing/exec/pulses.py --variant slow
```

Run the CPU regressions through CAE with the [lab helper](../../../wave-lab/scripts/cae.sh).
Each target selects one implementation of `rv32_surf_exec`.

```sh
../wave-lab/scripts/cae.sh wave-rv32-surf
../wave-lab/scripts/cae.sh wave-rv32-pulses
../wave-lab/scripts/cae.sh wave-rv32-calibrated
../wave-lab/scripts/cae.sh wave-rv32-calibrated idle
../wave-lab/scripts/cae.sh wave-rv32-ff
../wave-lab/scripts/cae.sh wave-rv32-ff idle
../wave-lab/scripts/cae.sh wave-rv32-slow
```

## Run a graph selected by the compiler

From `wave-rv32`, create a separate exploration directory or use an
existing one. The example asks the lab compiler to compare placement
of two implementations of the same registered operation.

```sh
run=build/rv32_surf/exploration
python3 -B ../wave-lab/scripts/surf_block.py --explore --registered \
  --rtl surfing/exec/operation.sv --budget 2 --stop-after place --out "$run"
python3 -B surfing/exec/generate.py --execution "$run"
python3 -B surfing/exec/prove.py --execution "$run"
python3 -B surfing/exec/test_selection.py
../wave-lab/scripts/cae.sh wave-rv32-selected "$run"
```

The [importer](selection.py) resolves the trial named by `choice.json`.
It checks the ranking, trial metadata, port manifest and selected graph
and mapping digests. It also accepts a single trial directory with its
own `run.json`, `mapping.json` and `logic/`. The importer reads only data
files. Yosys independently proves both output rails against the local
[operation](operation.sv) before export. The execution miter then checks
the actual wrapper and generated cycle logic against ADD and SUB.

The output directory `build/rv32_surf/selected/` contains the generated
cycle module, graph, mapping and `selection.json` with the capture levels
and source digests. Add `--check` to the generation command to verify an
existing build. The CAE helper stages a fresh cycle module and the same
65-bit launch wrapper. It preserves the standard cycle graph and timed
models.

In the two-candidate example, the compiler chose a carry-increment graph
with 745 data cells in 13 levels. The `input_bits` map connects 68 physical
rail pairs to 65 logical inputs. Each operand bit has one pair and the
subtract control has four. Twelve outputs arrive at level 11, twelve at
level 12 and eight at level 13. The cycle abstraction holds earlier bits
until the common return edge. Those extra cycle delays only exist in
the wrapper model. This test checks function and CPU sequencing. Any
timed test would require a profile for the selected graph and support
for its launch copies and early receiver windows.

The [selected-run comparison](selected.json) records the digests of
the two cycle modules and the identical per-cycle traces at latencies
1, 2, 3 and 5 plus the reference core. To compare fresh runs, pass
the two CAE log directories printed by `wave-rv32-surf` and
`wave-rv32-selected`, in that order.

```sh
python3 -B surfing/exec/compare.py build/vcs/run.BASELINE build/vcs/run.SELECTED
```
