"""Separate unreset output initialization from transitions after the first clock."""

from array import array
import re

from surfing.compile_io import check
from surfing.readout import connected, registered
from surfing.reference.measure import band
from surfing.sync.check import transitions
from surfing.tile import trace


def initial_port(errors):
    match = re.fullmatch(r"(out\d+) has extra or incomplete transitions at 0\.9 VDD",
                         errors.get("capture", ""))
    return match[1] if match else None


def observe(d, time, volts):
    """Keep every original clock and event. Mark a deadline for the first output zero."""
    pins = d["pins"]["q"] + d["capture_q"] + [f"q{i}" for i in range(len(d["capture_q"]))]
    vdd = d["supply_v"]
    src = d["source"]
    deadline = src["rise_ps"] + src["period_ps"]
    thresholds = {}
    for pin in pins:
        rows = {}
        for percent in (10, 50, 90):
            edge = trace.edges(time, volts[pin], vdd * (percent / 100))
            rows[str(percent)] = [list(pair) for pair in transitions(edge)]
        thresholds[pin] = rows
    windows = {}
    for pin in d["capture_q"]:
        value, a, b = band(time, volts[pin], deadline, vdd)
        windows[pin] = [value, round(a, 3), round(b, 3)]
    # connected.observations uses the nominal 1.8 V scale for all corners.
    names = set(["clear", "clk", *pins, *d["capture_clocks"]])
    names.update(p for pair in d["pins"]["outputs"] for p in pair)
    scale = registered.VDD / vdd
    signals = {pin: array("d", (v * scale for v in volts[pin])) for pin in names}
    events = connected.observations(d, time, signals)
    return dict(initial_v={q: round(volts[q][0], 6) for q in d["capture_q"]},
                windows=windows, thresholds=thresholds, pins=events)


def replay(d, startup):
    """Qualify the output reset by the next root. Check every local D edge and Q read."""
    src = d["source"]
    deadline = src["rise_ps"] + src["period_ps"]
    q = set(d["capture_q"])
    data = set(d["pins"]["q"]) | {f"q{i}" for i in range(len(q))}
    if set(startup["thresholds"]) != data | q or set(startup["windows"]) != q:
        raise ValueError("incomplete startup evidence")
    ambiguous = sorted(pin for pin, value in startup["initial_v"].items()
                       if 0.1 * d["supply_v"] < value < 0.9 * d["supply_v"])
    if initial_port(d["errors"]) not in ambiguous:
        raise ValueError("capture failure outside the uninitialized output group")
    result = dict(initial_between_rails=ambiguous, deadline_ps=deadline, passed=False)
    latest = 0
    for pin in sorted(q):
        value, start, end = startup["windows"][pin]
        if value != 0 or not start + 20 <= deadline <= end - 20:
            return dict(result, failure=f"{pin} missed guarded zero after first capture")
        latest = max(latest, start)
    result["all_zero_by_ps"] = latest
    for pin, levels in startup["thresholds"].items():
        cutoff = deadline - 20 if pin in q else 0
        changes = []
        for percent in ("10", "50", "90"):
            changes.append([v for stamp, v in levels[percent] if stamp >= cutoff])
        if not changes[0] == changes[1] == changes[2]:
            return dict(result, failure=f"incomplete post-fill transitions on {pin}")
        if pin in q and changes[0] and changes[0][0] != 1:
            return dict(result, failure=f"missing post-fill rise on {pin}")
    # The ordinary capture checker retains all startup, useful and drain clocks.
    try:
        output = check.capture(d, startup["pins"])
    except ValueError as err:
        return dict(result, failure=str(err))
    failure = registered.capture_failure(output)
    result["margin_ps"] = output["margin_ps"]
    result["common_ps"] = output["common_ps"]
    if failure:
        return dict(result, failure=failure)
    if set(d["errors"]) != {"capture"}:
        return dict(result, failure="other electrical checks failed")
    result["passed"] = True
    return result
