# Exercise held instructions

The [cycle schedules](phases.py) make each dynamic instruction wait for
one to seventeen failed decisions. They use the [PC-only timing
contract](../CONTRACT.md). The [CAE bench](../bench/rv32_pc_only_tb.sv)
changes the instruction after offer, poisons the load response outside
its return window and reverses stall and readiness after the binding
decision. Its [checker](../bench/run.py) compares each local pulse,
held request and retirement with the sequential RV32 model.

From `wave-rv32/`, check the schedules and run the timed regression.

```sh
python3 -B surfing/pc_only/stress/test_phases.py
../wave-lab/scripts/cae.sh wave-rv32-pc-only-pulses
```

The first command checks that the schedules end at the final retirement
and that both reads and writes encounter all three ways to defer a grant.
The CAE command runs these four programs alongside the reset and ordinary
workloads. Look for `program stress_` in the returned `pc.log`.

| Program suffix | Slots | Retirements | What to check |
| --- | ---: | ---: | --- |
| `self_write` | 78 | 12 | Repeated updates of x1 and x31 produce 16 at address 16 |
| `same_address` | 310 | 42 | Five loop trips alternate stores and loads at address 128, followed by an aliased base and a discarded load into x0 |
| `redirects` | 73 | 11 | Three taken transfers skip stores. JALR reads x4 = 37 and writes the link 32 into x4 |
| `faults` | 78 | 12 | Seven faults leave x1 intact until the increment and the final store of 38 |

The 539 slots include 52 empty offers and 410 failed decisions. Repeated
valid offers while a result is held must produce no additional launch.
A held store can appear on many `H` lines but must have exactly one `M`
transfer. The final decision releases the held instruction without a
usable new offer.
