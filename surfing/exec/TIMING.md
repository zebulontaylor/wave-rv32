# Delay profile for the uncut execution model

`pulses.py` reads a JSON object. All times are integers in ps measured from
the external launch edge. Use effective windows for the event model. Keep
the extraction method, raw observations and fit limitations with the profile.

| Key | Value |
| --- | --- |
| `graph_sha256` | Canonical digest in `mapping.json` |
| `source` | Short description of the timing source and fit |
| `period_ps` | Launch period, initially 760 |
| `latency` | Number of periods before registered capture, initially 3 |
| `input_ps` | Delay until the local launch register presents the new input |
| `tx_ps` | Two-element array of transmitter data rise and return to zero |
| `levels` | One object per data level in increasing order, excluding TX |
| `levels[i].assist_ps` | Two-element array giving the effective assist window |
| `levels[i].pulse_ps` | Two-element array giving data rise and return to zero |
| `receiver_ps` | Time by which the internal receiver latch updates, before clocked capture |

For a level, intersect its assist window with the preceding pulse. Call
that interval [a,b] and the new data pulse [r,f]. The logic uses inertial
rise delay r−a and fall delay f−b. Require 0 < r−a < b−a and
0 < f−b < period−(b−a). The window may only intersect its own wave.
The launch register must settle before TX and the previous TX pulse must
end first. The receiver update occurs after the last data rise and before
the capture edge. The next update must occur after that edge.

A level has one pair of delays for all rails. Fitting an effective
window can absorb differences between assists and data paths. Preserve
the observed spread separately. A CPU run with this model checks
logical pulse propagation under those timings. The transistor test
remains necessary to establish electrical margins.

## Concurrent waves

`SURF_OVERLAP` requires consecutive valid tags, a nonzero current launch
and one-hot rail pairs on TX and every selected arithmetic level at the same
instant. The generator searches integer phases inside the TX window. It
first maximizes the number of consecutive tags still carrying active
pulses. It breaks ties by maximizing the distance to the nearest selected
pulse edge. The sampled rails include all gates on each selected level.
The monitor fires once, independent of the per-level checks on every clock.

The reported `words` count includes a pulse tail after that word first
reaches RX. The calibrated model also reports `pre_rx_words`, using
the fitted TX rise and first fitted final-level rise. For physical
waveforms, compare the **last** transmitter crossing for each new input
word with the **first** receiver crossing of the older word. A positive
difference between the old RX time and that new TX time means the entire
new word launched first. Bits on a physical bus cross at different times.

## Invalid launch suppression

Generate with `--idle-option` to include `RV32_SUPPRESS_IDLE` as an
optional VCS compile flag. With the flag enabled, a latch follows
`launch && !reset` while the root clock is low. On a qualified rising edge
the model schedules all TX and assist events for that wave. Older transport
events stay scheduled across bubbles and reset. The data bank and valid
tags still advance on every processor clock. Invalid data is set to zero.

The per-level checks use separate delayed copies of the requested launch
state. Active slots require a one-hot pulse and idle slots require both
rails low. Every slot must return to zero. The `SURF_ROOT` counts give
clock slots and actual qualified root edges. They measure activity in
this ideal gating model. Clock-gate setup, skew, extra load and energy
need independent transistor measurements.
