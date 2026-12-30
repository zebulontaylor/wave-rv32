# Check the two-slot controller against both issue periods

Neither [two-slot schedule](../../surfing/pc_board/CONTRACT.md)
meets the mapped TT requirements. The PC feedback path has time
to spare, but the fetched instruction arrives too late for admission.
Use the [VCS cycle counts](../../surfing/pc_board/bench/) to compare
schedules. Multiplying them by either requested period would imply an
unsupported hardware throughput.

| TT constraint in ps | 5,000 slot | 6,350 slot |
| --- | ---: | ---: |
| PC feedback setup slack | 2,121 | 3,471 |
| Instruction arrival required by the schedule | 450 | 2,800 |
| PC clock-to-instruction address | 528 | 528 |
| Remaining external fetch time | −78 | 2,272 |
| Admission setup slack at the specified arrival | [−905](overlap-arm.rpt) | [−655](service-arm.rpt) |
| Minimum width slack for direct offer and drop gates | −182 | 148 |

The [gate report](screen.json) gives 997.774 ps from the instruction
bus through decoding and the scoreboard to the armed latch. Allowing
2,500 ps for instruction memory puts that latch's data at
528.261 + 2,500 + 997.774 = 4,026.035 ps. The longer slot closes the
offer at 3,300 ps. Adding setup and 20 ps uncertainty makes the miss
about 884 ps. The register-file and response windows cannot compensate
for that missed admission.

The 120 ps drop pulse in the short profile falls below the direct
head latch's 301.525 ps minimum high time. The longer profile also
has a distribution problem. The mapped tag-0 enable path takes 875 ps
to rise and 346 ps to fall. For a 450 ps source, the two independent
edge estimates reverse order. This flags a pulse that may disappear.
It cannot predict an analog pulse shape. A full electrical timing check
would need the pulse networks, local phase generator, control paths,
reset release, memory and wires together.

## Count the storage

The [mapped audit](../pc_only/audit.py) finds 30 global clock loads,
all on aligned PC `dfxtp_1` bits. Their combined TT input capacitance
is 53.82 fF. The 1,458 local latch bits comprise 992 writable RF bits,
124 tag bits, 268 primary result bits, 32 writeback bits and 42 control
and reservation bits. The shell occupies 31,238.7104 µm², excluding both
pulse regions, phase generation, external memories and wiring.

The [mapped binding](bind_board.py) uses the same RF and resettable
control cells as the [single-slot controller](../pc_only/README.md).
Here the RF input comes directly from the return rail. The
[transfer proof](../pc_only/transfer.py) compares all 1,488 stored
bits and external outputs against the source for arbitrary control
inputs, graph returns and prior state. The combinational proof checks
the equations of a transparent update. Pulse widths, hazards during
transitions and timing feasibility need the separate checks above.

## Reproduce

Run from `wave-rv32/` with the [common tool setup](../surf/README.md#reproduce).
The Python-only check includes both slot counts. The mapping writes
a new `build/timing/pc-board.XXXXXXXX/` containing the netlist,
SAT proof log, STA paths and `summary.json`. A successful measurement
retains both rejected schedules.

```sh
python3 -B timing/pc_only/check.py
export SKY130HD=/path/to/OpenROAD/test/sky130hd
python3 -B timing/pc_board/board.py
```
