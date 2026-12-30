"""Compare gate pulses and both data edges against the matching latch Liberty."""

from bisect import bisect_left, bisect_right
import re

from bench import CORNERS, trace

GUARD = 20


def lookup(body, kind, direction, gate_ps, data_ps=None):
    """Interpolate the Liberty related-pin and constrained-pin slew axes in ps."""
    arc = next(part for part in body.split("timing () {")[1:] if f'timing_type : "{kind}"' in part)
    table = arc.split(direction + "_constraint (")[1].split("}")[0]

    def numbers(field):
        text = table.split(field + "(")[1].split(");")[0]
        return [1000 * float(v) for v in re.findall(r"-?\d+\.\d+", text)]

    def blend(x, axis, values):
        if x < axis[0] or x > axis[-1] or len(axis) != len(values):
            raise ValueError(f"slew {x} outside {axis}")
        j = max(1, bisect_left(axis, x))
        fraction = (x - axis[j-1]) / (axis[j] - axis[j-1])
        return values[j-1] + (values[j] - values[j-1]) * fraction

    values = numbers("values")
    if data_ps is not None:
        axis = numbers("index_2")
        n = len(axis)
        values = [blend(data_ps, axis, values[j:j+n]) for j in range(0, len(values), n)]
    return blend(gate_ps, numbers("index_1"), values)


def analyze(corner, cells, settings, t, waves):
    supply = CORNERS[corner][1]
    slots = settings.get("slots", "1")
    period = settings.get("period", 6000)
    roots = [3500 + period*i for i in range(len(slots))]
    n = 32 if settings.get("full", True) else 2
    faults = set()
    edges = {}

    def check(value, reason):
        if not value:
            faults.add(reason)

    def crossings(net, direction, pct=50):
        key = net, pct
        if key not in edges:
            edges[key] = trace.edges(t, waves[net], supply*pct/100)
        return edges[key][direction+"_ps"]

    def slew(net, direction, edge):
        times = [min(crossings(net, direction, pct), key=lambda a: abs(a-edge)) for pct in (20, 80)]
        return abs(times[1] - times[0])

    def stable(net, level, start, end):
        def at(point):
            j = max(1, bisect_left(t, point))
            x, y = waves[net][j-1:j+1]
            return x + (y-x) * (point-t[j-1]) / (t[j]-t[j-1])

        samples = list(waves[net][bisect_left(t, start):bisect_right(t, end)])
        samples.extend([at(start), at(end)])
        return min(samples) >= .9*supply if level else max(samples) <= .1*supply

    def times(net, direction, root, pct=50):
        return [a for a in crossings(net, direction, pct) if root-1000 <= a < root+3800]

    timing = {}
    pulses = {}
    clipped = settings.get("clip")
    checks = {}

    def margin(key, value):
        checks[key] = round(min(value, checks.get(key, float("inf"))), 3)

    for name in ("window", "cg", "g"):
        pulses[name] = []
        for i, (slot, root) in enumerate(zip(slots, roots)):
            active = slot != "-" or name == "window"
            for pct in (10, 50, 90):
                for direction in ("rise", "fall"):
                    count = len(times(name, direction, root, pct))
                    check(count == int(active), f"{name} pulse count")
            rises = times(name, "rise", root)
            falls = times(name, "fall", root)
            if len(rises) != 1 or len(falls) != 1:
                continue
            start, end = rises[0], falls[0]
            row = dict(start_ps=round(start-root+31784, 3), end_ps=round(end-root+31784, 3),
                       width_ps=round(end-start, 3))
            pulses[name].append(row)
            if name == "window" or slot == "-":
                continue
            if any(not times(name, d, root, p) for d in ("rise", "fall") for p in (20, 80)):
                continue
            cell = cells["dlxtp_1" if name == "cg" else "dlrtp_1"]
            rise = slew(name, "rise", start)
            fall = slew(name, "fall", end)
            width = lookup(cell, "min_pulse_width", "rise", rise)
            margin(name+"_pulse", end-start-width)
            row.update(rise_ps=round(rise, 3), fall_ps=round(fall, 3), min_ps=round(width, 3))
            if name == "g" and i == 0:
                release = crossings("clear_n", "rise")[0]
                clear_slew = slew("clear_n", "rise", release)
                margin("recovery", end-release-lookup(cell, "recovery_falling", "rise", fall, clear_slew))

            for bit in ("a", "b"):
                net = bit if name == "cg" else "d"+bit
                high = (bit == "a") == (slot == "1")
                expected, opposite = ("rise", "fall") if high else ("fall", "rise")
                # Keep an early return-to-zero as a negative hold interval.
                # A late arriving result must likewise fail setup.
                arrivals = [a for a in crossings(net, expected) if a < root+3600]
                ready = arrivals[-1] if arrivals else 0
                departures = [a for a in crossings(net, opposite) if a > max(ready, root-1000)]
                leave = departures[0] if departures else t[-1]
                if ready:
                    slope = slew(net, expected, ready)
                    setup = lookup(cell, "setup_falling", expected, fall, slope)
                    margin(name+"_setup", end-ready-setup)
                    timing.setdefault(name+"_setup", []).append([round(end-ready, 3), round(setup, 3)])
                if departures:
                    slope = slew(net, opposite, leave)
                    hold = lookup(cell, "hold_falling", opposite, fall, slope)
                    margin(name+"_hold", leave-end-hold)
                    timing.setdefault(name+"_hold", []).append([round(leave-end, 3), round(hold, 3)])
                check(stable(net, high, end-GUARD, end+GUARD), f"{name} data band")

    clear_edges = crossings("clear_n", "fall")
    if clear_edges:
        clear = clear_edges[-1]
        body = cells["dlrtp_1"].split('pin ("RESET_B")')[1]
        width = lookup(body, "min_pulse_width", "fall", slew("clear_n", "fall", clear))
        margin("clear_width", t[-1]-clear-width)
    else:
        faults.add("missing async clear")
    check(stable("idle", False, 0, t[-1]), "inactive gate")
    check(stable("inactive", False, 0, t[-1]), "inactive output")
    reads, word = [], 0
    for slot, root in zip(slots, roots):
        if slot != "-":
            word = sum(1 << b for b in range(n) if (b % 2 == 0) == (slot == "1"))
        if clipped is not None:
            word = 0
        read = root+3400
        value = sum(1 << b for b in range(n) if waves[f"r{b}"][bisect_left(t, read)] >= supply/2)
        reads.append(hex(value))
        for b in range(n):
            check(stable(f"r{b}", bool(word & (1 << b)), root-600 if slot == "-" else read, root+3700),
                  "held word" if slot == "-" else "selected word")
        if slot != "-" and clipped is None:
            for bit in ("a", "b"):
                check(stable("q"+bit, (bit == "a") == (slot == "1"), read, root+3700), "commit value")
    cleared = all(stable(f"r{i}", False, t[-1]-200, t[-1]) for i in range(n))
    check(cleared, "reset value")
    for key, slack in checks.items():
        check(slack >= GUARD, key)
    transitions = {k: trace.edges(t, waves[k], supply/2) for k in ("r0", "r1", "clear_n")}
    return dict(pulses=pulses, checks_ps=checks, data_ps=timing, reads=reads,
                transitions=transitions, inactive_peak_v=round(max(waves["inactive"]), 6),
                clear_ok=cleared, faults=sorted(faults))
