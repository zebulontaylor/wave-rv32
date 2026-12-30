# Conventional RV32 addition and subtraction

The [conventional CPU](../control/tuned.json) takes 4,152 ps at TT from
`bypass[1].slot[9]` to `ctrl_saved[1]`. Both adders finish earlier.
The [same controller with the original adders](../control/standard.json)
takes 5,622 ps from the subtract selector to result bit 27. Replacing
both adders adds 968 µm² to the mapped CPU and leaves its 1,918 flops
unchanged. See the [complete limiting path](../control/tuned.rpt).

## What each bank computes

[ordinary_add](../control/ordinary_add.sv) takes `tx = {sub, b, a}` and
returns the low 32 bits of `a + b` or `a - b`. It splits each operand
into 7, 7, 9 and 9 bits, starting at bit 0. Each upper slice computes
both possible carry inputs while the lower bits settle. Separate chains
compute `a + b` and `a + ~b + 1`, so `sub` selects the result after
carry propagation. The scalar cells occupy 2,566 µm².

[conventional_target](target.sv) ties the operation to addition before
mapping. Synthesis removes the subtract chain. Its slices use 4, 6, 6,
8 and 8 bits and occupy 1,321 µm². The CPU drops target bit 0 because
JALR clears it. The proof still checks the entire 32-bit sum.

[The sweep](summary.json) compares 16 slice partitions for each of two
RTL forms. `invert` uses a single chain with a conditional complement of
`b`. `parallel` computes both results. Both forms also run with the
operation tied low for the target. They can yield different ABC mappings
even after constant propagation. The original four-slice
[carry_select](../retimed/carry_select.sv) is a separate RTL input.
The selected maps minimize TT setup time among the tested partitions.

## Registered paths

Each entry is in ps. Setup includes clock-to-Q, combinational delay,
capture setup and 20 ps uncertainty. Hold is the minimum slack over
the captured bits. Peak slew is the largest cell output transition in
the corresponding register fixture.

| Cell corner | Scalar setup | Scalar hold | Scalar peak slew | Target setup | Target hold | Target peak slew |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| TT | 4,063 | 459 | 385 | 3,620 | 509 | 439 |
| FF | 2,442 | 291 | 278 | 2,195 | 332 | 312 |
| SS | 17,709 | 1,546 | 1,583 | 14,852 | 1,735 | 1,785 |

[OpenSTA](banks.tcl) uses the CPU's `dfxtp_1` launch and capture loads,
a 4,600 ps ideal reference clock with 100 ps transition, and no route
parasitics or timing exceptions. The same TT maps run at all three
corners. Both banks pass the slew and capacitance checks. At SS, the
380 ps high phase misses minimum clock width by 570 ps, and neither
bank meets setup at the reference period. The setup figures alone do
not establish an operating clock.

## Reproduce

From `wave-rv32/`, run the [RTL proof](proof.sv) with Yosys and check
the archived sweep against the complete CPU with Python 3.10 or newer.

```sh
yosys -s timing/ordinary/check.ys
python3 -B timing/ordinary/verify.py
```

Expect `SUCCESS!` for the shared 65-bit input and one timing match for
each unit. To regenerate the sweep with Yosys, ABC, OpenSTA and the
[SKY130 HD libraries](../../../wave-physical/README.md), run

```sh
export SKY130HD=/path/to/OpenROAD/test/sky130hd
python3 -B timing/ordinary/explore.py --sweep
```

The first line gives the temporary output directory. It contains
`summary.json`, a SAT check of both selected mapped netlists against
the same arithmetic expressions in `proof.log`, and per-corner
`critical.rpt` and `margins.rpt` under each unit. Omit `--sweep` to
rebuild just the selected pair. Pass the directory to `verify.py --run`
to compare with the archive. Use `--cpu` with the output directory of
the [tuned CPU map](../control/standard.py) to compare both mapped
Verilog files by SHA-256.
