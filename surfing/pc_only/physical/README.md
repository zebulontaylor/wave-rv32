# Write one RF row with a local strobe

The [PC-only write path](../core.sv) stores the returning true rail
in a transparent commit latch. Its output drives a column buffer.
The selected RF row must stay open long enough for that new data
to arrive, then close before the value can change again.

**The original 100 ps strobe disappears.** The 700 ps
[controller window](../CONTRACT.md) writes the correct word at TT,
but leaves just 4.8 ps of commit hold slack before uncertainty.
Moving the window to 31,800–32,650 ps gives room at both latches.
The alternative works on the tested TT waveform. The same schedule
still fails at SS.

## Timing at the latch pins

The [PC timer](../../../../wave-physical/surfing/pc_clock/) drives the
TT replay. The [sampled voltages](tt.tsv) include both `write_window`
and `return_word`. The selected true rail copies the latter with a
784 ps delay. The seven writeback logic levels and their drive strength
are assumptions here. The latch gates, column drivers and storage use
SKY130 HD transistors. The TT replay writes `0x55555555` and then
`0xaaaaaaaa`. These times are in ps.

| TT pin | First high width | Liberty minimum | Worst setup slack | Worst hold slack |
| --- | ---: | ---: | ---: | ---: |
| Commit GATE | 743.9 | 278.6 | 1,066.6 | 159.8 |
| Selected RF GATE | 825.0 | 265.5 | 163.5 | 5,537.7 |

The [checker](measure.py) interpolates signed Liberty constraints at
measured 20–80% slews and times crossings at 50%. It requires 20 ps
slack on each check and the intended data in the 10/90% bands for
20 ps on either side of closing. The table gives slack before this
guard. RF hold depends on the 6 ns test spacing. The fixture compresses
idle time between writes and leaves the local offsets unchanged.
A transparent row can show old column data before it settles. Keep
the primary transmitter closed during writeback.

The separate `generated` case uses a 1,400 ps return pulse and
seven `clkdlybuf4s25_1` cells. An AND of tap 3 and inverted tap 7
generates the strobe. The first three taps have 5.2 fF each, the rest
1 fF. At TT the strobe reaches 31,803–32,652 ps and the RF gate
stays high 824 ps. The FF gate reaches 533 ps. At SS neither latch
receives a complete gate pulse. These runs hold the ideal true rail
at 31,784–33,184 ps with 70 ps linear ramps. No SS retuning or
complete processor timing claim follows from these tests.

## Data, reset and isolation

The [bench](bench.py) includes all 32 selected `dlrtp_1` cells,
one inactive neighbor and two driven columns. Each column has 31
latch loads, using Liberty capacitance for omitted rows. The other
30 selected D pins copy the two column voltages. Commit Q has 6 fF
plus a `buf_8` input. Local wires use lumped loads. The shared HD
models use ordinary 360 nm pass devices in place of the special
pass models and estimated diffusion geometry.

In the TT feedback test, a separate stimulus latch samples the old
low bit before a write and returns its complement through HD gates.
The words read back as `55555555`, `aaaaaaaa`, `aaaaaaaa`, `55555555`
in hex. The third slot withholds acceptance while the data changes.
The inactive neighbor stays below 0.5 mV throughout the trials.

The [stress cases](cases.py) keep two RF cells and replace the other
30 gate and reset loads with capacitance. With the generated strobe,
data shifts of −80, 0, +200, +400, +500 and +600 ps pass the sampled
tests. At −100 ps the commit data leaves its stability band. At −200 ps
the commit value is wrong even though the RF reads correctly.
At +700 ps RF setup misses by 15.7 ps before the guard. At +800 ps
the RF reads zero. Opposing ±25 mV threshold magnitude shifts on
the data and gate paths leave at least 113 ps RF setup slack.
These directed tests give no statistical yield estimate.

Reset asserted 500 ps after the rail rises leaves only 127 ps at
commit GATE against a 277 ps requirement. At 1,200 ps the RF low
bit rises briefly before clearing. All three reset trials clear the
row, with grant withdrawn 100 ps after reset. A final zero alone
does not rule out a truncated pulse or a visible transient.

## Reproduce

From `wave-rv32/`, check the [archived cases](results.json) with
Python 3.10 or newer. To regenerate, use ngspice with KLU,
[SKY130 HD Liberty files](../../../../wave-physical/README.md)
and access to the pinned SKY130 transistor models.

```sh
python3 -B surfing/pc_only/physical/check.py
export SKY130HD=/path/to/OpenROAD/test/sky130hd
nice -n 15 python3 -B surfing/pc_only/physical/check.py --run
```

The second check prints the temporary directory containing the decks,
raw waveforms and a fresh `results.json`. Use `--reuse DIRECTORY` to
reanalyze an existing run. Both checks expect the short and SS failures.
To regenerate the TT input segment, run `replay.py PATH/TO/write.tsv tt 1`
with Python on the PC timer output. It prints the retained samples.
