# Launch a control-transfer target

[rv32_surf_target](rv32_surf_target.sv) uses a separate instance of the
[scalar graph](../exec/README.md). It adds the full 32-bit `base` and
sign-extended `offset` with subtraction disabled. The
[controller](../../rtl/rv32_surf_control.sv) chooses PC for branch and
JAL candidates or forwarded rs1 for JALR. It clears bit 0 of the final
address and checks alignment using the low two bits in parallel.
The target unit itself returns the unmasked sum, modulo 2³².

A launch at rising edge n produces `valid` and `result` after the
next edge. A bubble produces zero and synchronous reset clears both
requests and responses. The controller can discard speculative
candidates or save a return while the requesting instruction stalls.

## Verify the target

Run from `wave-rv32` with the sibling checkouts. The [miter](target_properties.sv)
checks the generated circuit's valid, full sum, low two bits, bubbles
and reset against independent arithmetic. Yosys proves a five-step
reset sequence and a three-step window starting in arbitrary state.

```sh
yosys -q surfing/control/prove.ys
python3 -B surfing/exec/pulses.py --variant target_clock
../wave-lab/scripts/cae.sh wave-rv32-control
../wave-lab/scripts/cae.sh wave-rv32-control-pulses
```

The timed run uses the [target clock recipe](../exec/profiles/target_clock.json)
for both graph instances. Each has its own 65 transmitters, 1,093
unregistered data gates and 32 receivers. The recipe fixes the CPU
period, high time, launch setup probe, capture offset and result visibility
in picoseconds. `RV32_TIMED_CONTROL` compares the target TX rails with
the requested operands. `SURF_TARGET` logs the issued operands and the
sum observed on the last arithmetic level before capture.

This profile represents the [measured arithmetic block](../physical/README.md).
The two copies and their controller share a clock in the event model.
Their combined distribution network, power and timing require a
separate physical analysis.
