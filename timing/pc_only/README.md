# Check the PC-only clock and register-file writes

The [single-instruction core](../../surfing/pc_only/README.md)
has **30 direct global clock loads**. They are the 30 word-address PC
flip-flops. The other **1,193 bits** use local transparent latches.
The clock still needs a separate [phase generator](../../../wave-physical/surfing/pc_clock/README.md)
to drive the eight control windows. The two-slot extension has
[a separate timing screen](../pc_board/README.md).

## What is physically mapped

The [pin audit](audit.py) traces every mapped storage element and every
sink on `clk`. The [screen](screen.json) records 53.82 fF for the PC's
30 `dfxtp_1` inputs at TT before wiring. The gate signals in every RF
row depend on the accepted write window and a one-hot enable. The
register-file Q pins feed the primary graph directly.

| Local storage | Bits | SKY130 HD cells |
| --- | ---: | --- |
| Writable x1–x31 | 992 | `dlrtp_1` |
| Armed, done and accepted | 3 | `dlrtp_1` |
| Held instruction | 32 | `dlxtp_1` |
| Primary output | 134 | `dlxtp_1` |
| Writeback word | 32 | `dlxtp_1` |

The mapped shell occupies 22,370.2048 µm². It excludes both pulse
networks, the phase generator, memory, clock distribution and routing.
The [explicit RF rows](cells.sv) put 56.064 fF of latch gate load on
each row driver and 55.521 fF of D-pin load on each column at TT.
[Control binding](bind.py) uses dedicated clear pins for priority
resets. Inferring a gate and data mux for the same reset can let data
change before the gate closes on release. The wide capture banks use
buffered enables.

The [SAT check](transfer.py) cuts all 1,223 Q bits in the original and
mapped designs and gives both the same arbitrary state. It compares
the PC D value, each latch's transparent update, every CPU output and
all exposed graph ports. Pulse returns are unrestricted. This proves
the Boolean transfer functions for one update. Use the [phase and graph
proof](../../surfing/pc_only/prove.py) for legal activation combinations
and the absence of transparent feedback in the digital model.

## Check latch timing

At 40 ns per instruction slot the long global period leaves ample PC
setup time. The locally generated pulses are the tighter constraint.
In the nominal profile the instruction may change 333 ps too soon,
the response can disappear 53 ps before the transmitter closes and
the RF write misses setup by 9 ps.

The [trial](../../surfing/pc_only/trial.py) uses receive at
11,500–12,200 ps and write at 31,800–32,650 ps. The instruction is
stable from 3,000 through 4,800 ps, with offer controls stable by
2,900 ps. Decision inputs are stable from 29,000 through 31,200 ps,
and load data from 30,500 through 32,800 ps. Run
`../wave-lab/scripts/cae.sh wave-rv32-pc-only-tt-pulses` from
`wave-rv32/` to check this schedule in VCS. The measured column
replays [transistor-derived phase edges](../../../wave-physical/surfing/pc_clock/windows.json)
and 20–80% slews into OpenSTA. The global clock slew is 60 ps for that
case and 100 ps for the ideal phase sources.

| TT margin in ps | Nominal | Trial | Measured phase source |
| --- | ---: | ---: | ---: |
| Instruction hold | −333 | 267 | 294 |
| Primary return hold | 119 | 319 | 323 |
| Writeback return hold | 90 | 240 | 264 |
| Writeback Q to RF D setup at close | −9 | 141 | 123 |
| Response remaining when the writeback transmitter closes | −53 | 347 | 373 |
| Minimum local high pulse | 118 | 118 | 97 |
| External instruction service budget | 2,569 | 2,569 | 2,584 |

For the [nominal RF path](nominal-row.rpt) the selected row opens
before writeback has arrived. The latch can borrow time until its
falling edge less library setup. The [measured-window report](measured-row.rpt)
shows zero open-edge slack after borrowing. Subtract actual borrowing
from maximum borrowing to get the remaining 123 ps. These checks
include 20 ps clock uncertainty and 6 fF per exposed output. In the
measured case the PC feedback setup and hold margins are 39,070 and
668 ps. Acceptance to PC setup has 8,843 ps.

The trial fails at SS (−40 °C, 1.40 V) by 1,598 ps on local high
pulse width and 2,369 ps on RF setup. TT checks selected paths using
the model's 112 ps per level and at most 1,400 ps of payload. Measured
phase crossings supply the local stimulus only. The full primary
and writeback pulse propagation, reset recovery, phase overlap,
load variation, routing and analog races still require separate
checks. This is a controller screen, not a chip frequency claim.

## Reproduce

From `wave-rv32/`, Python 3.10+ checks the stored evidence. The second
command uses the [Yosys, OpenSTA and Liberty setup](../surf/README.md#reproduce)
and writes a new `build/timing/pc-only.XXXXXXXX/` with the mapped design,
SAT logs, per-path reports and `summary.json`. It preserves timing failures.

```sh
python3 -B timing/pc_only/check.py
export SKY130HD=/path/to/OpenROAD/test/sky130hd
python3 -B timing/pc_only/map.py
```
