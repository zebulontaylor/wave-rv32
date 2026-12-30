"""Generate five-pulse schedules for the earlier dual-issue launch."""

from .generate import HERE, pulses, replace


def early(period=5500):
    """Advance the first root to +1000 ps, preserving both arithmetic phases."""
    if period not in (5200, 5300, 5500):
        raise ValueError("expected CPU period 5200, 5300 or 5500 ps")
    pair = (HERE / "pair.sv").read_text()
    pair = replace(pair, "PERIOD_PS = 6200", f"PERIOD_PS = {period}")
    for delay in (1550, 1930, 1570, 1295, 1296):
        pair = replace(pair, str(delay), str(delay - 550))
    # The 5200 ps generator clears select 137 ps sooner with short_tail().
    pair = replace(pair, "#5729", "#5042" if period == 5200 else "#5179")
    # Five pulses have four full intervals from first to last.
    graph = replace(pulses(), "phase == 0 ? 3160", f"phase == 0 ? {period - 4 * 760}")
    return pair, graph
