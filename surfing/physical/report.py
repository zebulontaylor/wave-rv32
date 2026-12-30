"""Check the registered ADD/SUB transients and compare their capture times."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys

from burst import HERE, evaluate, targets, vectors

PHYSICAL = HERE.parents[2] / "wave-physical"
sys.path.insert(0, str(PHYSICAL))
from surfing.compile import emit
from surfing.compile_io import check, schedule
from surfing.compile_tx2 import banks
from surfing.readout import registered
from surfing.registered_pvt import limits
from surfing.tile import trace
import startup

GRAPH = HERE.parent / "exec" / "graph.json"
RUNS = HERE / "measurements"
PREDICTION = PHYSICAL.parent / "wave-eda" / "surfing" / "transfer" / "backannotate"
CHALLENGE = PREDICTION / "hold530.hex"
ROUTES = PHYSICAL / "surfing" / "compile_io" / "evidence" / "routes"
ROUTE = ROUTES / "rv32_exec.json"


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def canonical_hash(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def controls(row):
    return dict(mode=row["annotation"]["mode"], corner=row["corner"],
                period_ps=row["source"]["period_ps"], high_ps=row["high_ps"],
                data_offset_ps=row["data_offset_ps"], cycles=row["cycles"],
                read_delay_ps=row["read_delay_ps"])


def case_name(row, burst):
    c = controls(row)
    name = c["mode"]
    if name == "extracted" and row["annotation"]["route"] != ROUTE.stem:
        name = row["annotation"]["route"]
        require(name.isidentifier() and name.startswith("rv32_"), "invalid layout name")
    return f"{name}-{c['corner']}-{c['period_ps']}{c['data_offset_ps']:+d}-{burst}"


def route_check(path, plan):
    route = read(path)
    execution = read(path.with_stem(path.stem + "_execution"))
    require(execution["audit_sha256"] == digest(path) and execution["exit_code"] == 0
            and route["routed"] and not route["router_violations"], "route did not close")
    require(plan["sha256"]["source.spice"] == route["sha256"]["source.spice"] and
            plan["counts"] == route["counts"] and plan["sink_pins"] == route["sink_pins"],
            "route changed the compiled devices")
    rc = route["annotation"]
    require(rc["route"] == path.stem and rc["coupled"] and
            rc["spef_sha256"] == route["sha256"]["routed.spef"] and
            rc["nets"] == route["routed_nets"] + len(route["unloaded"]),
            "incomplete extracted network")
    return rc


def probe_inputs(name):
    if name.startswith("rv32_increment"):
        base = ROUTES.parent / "increment"
        return base / "rv32_surf_operation.json", base / "training.hex", base / "preflight.json"
    return GRAPH, HERE / "train.hex", HERE / "preflight.json"


def first_summary(row):
    """Check first half-supply crossings against the polarity of training word zero."""
    name = row["route"]
    require(name.isidentifier() and name.startswith("rv32_"), "invalid probe route")
    path = ROUTES / (name + ".json")
    lower, training, placement = probe_inputs(name)
    rc = route_check(path, read(placement))
    graph = read(lower)
    emit.levels(graph)
    require(rc["spef_sha256"] == row["spef_sha256"] and digest(path) == row["audit_sha256"]
            and digest(training) == row["train_sha256"], "different probe inputs")
    require(row["controls"] == dict(period=880, high_ps=380, phase_ps=-215, capture=3)
            and row["stop_ps"] == 3200, "unexpected pulse probe")
    word, expected = emit.vectors(training)[0]
    bits, result = emit.evaluate(graph, word)
    require(result == evaluate(word) == expected, "first probe answer differs")
    # Each double transmitter shares one fast pin between both pairs.
    shared = set()
    if "input_bits" in graph:
        shared = {group[1] for group in banks(graph)[0] if len(group) == 2}
    edges = row["first"]
    weak, missing = {}, []
    for i, value in enumerate(bits):
        one, zero = emit.pair(i)
        active, other = (one, zero) if value else (zero, one)
        for pin in ((active,) if i in shared else (active, f"f{i}")):
            if pin not in edges or None in edges[pin]:
                missing.append(pin)
                continue
            rise, fall, peak = edges[pin]
            require(0 < rise < fall < row["stop_ps"] and peak >= 0.9, "invalid pulse")
            if pin == active and other in edges and edges[other][0] <= rise:
                missing.append(pin)
            if peak < 1.62:
                weak[pin] = peak
    if lower != GRAPH:
        return dict(expected_pairs=len(bits), timing_pins=len(bits) - len(shared),
                    graph_sha256=canonical_hash(graph), weak=weak, missing=missing)
    return dict(expected_pairs=len(bits), weak=weak, missing=missing,
                examples={p: edges.get(p) for p in ("f841", "f29", "f422", "f689", "t940", "t974")})


def design(row, graph):
    d = dict(row, graph=graph, pins={}, capture_q=[f"out{i}" for i in range(32)],
             capture_clocks=[f"pin_xout{i}_clk" for i in range(32)])
    return check.receiver(d)


def interval_energy(row, time, current):
    """Split the supply integral at each root edge, interpolating I at the boundary."""
    src = row["source"]
    roots = [src["rise_ps"] + j * src["period_ps"] for j in range(len(src["words"]))]
    result = []
    t0, i0, area = time[0], current[0], 0
    for t1, i1 in zip(time[1:], current[1:], strict=True):
        if len(result) < len(roots) and t1 >= roots[len(result)]:
            edge = roots[len(result)]
            value = i0 + (i1 - i0) * ((edge - t0) / (t1 - t0))
            area += (edge - t0) * (value + i0) / 2
            result.append(round(-area * row["supply_v"], 6))
            t0, i0, area = edge, value, 0
        area += (t1 - t0) * (i1 + i0) / 2
        t0, i0 = t1, i1
    return result + [round(-area * row["supply_v"], 6)]


def archive(work, burst):
    """Keep the generator report, local capture events and transmitter timing."""
    report = read(work / "results.json")
    raw = work / "trace.raw"
    require(trace.payload_sha256(raw) == report["samples_sha256"], "sample hash differs")
    require(digest(work / "run.sp") == report["deck_sha256"], "deck differs")
    text = (work / "run.log").read_text().lower()
    require("no. of data rows" in text and not any(
        k in text for k in ("abort", "error", "warning")), "incomplete ngspice run")
    for name, expected in report["includes_sha256"].items():
        require(digest(work / name) == expected, f"changed {name}")
    source = report["source"]
    time, volts = trace.read_raw(raw, source["stop_ps"])
    require(len(time) == report["samples"], "sample count differs")
    vdd = report["supply_v"]
    current = volts["i(vdd)"]
    energy = -vdd * sum((t1 - t0) * (i0 + i1) / 2 for t0, t1, i0, i1
                        in zip(time, time[1:], current, current[1:]))
    require(round(energy, 6) == report["energy_pj"], "supply integral differs")
    fronts = {}
    for i in range(65):
        for pin in emit.pair(i):
            fronts[pin] = trace.edges(time, volts[pin], vdd / 2)["rise_ps"]
    data = dict(tx=fronts, interval_pj=interval_energy(report, time, current))
    if burst == "challenge":
        data["d2_fall_ps"] = [
            trace.edges(time, volts["pin_xout2_d"], vdd * fraction)["fall_ps"]
            for fraction in (0.9, 0.1)
        ]
    if report["annotation"]["mode"] == "extracted":
        # Preserve the shaper, loaded leaf and neighboring data pulses for
        # the weak peak on the first registered layout.
        watch = ("b2_clk10", "b2_neg12", "b2_10", "p2_10_b0", "p2_10_l2",
                 "f841", "f29", "f940", "t940", "f816", "n816", "f899", "n899",
                 "f974", "n974", "t514")
        data["tap"] = {p: trace.edges(time, volts[p], vdd / 2) for p in watch if p in volts}
    try:
        d = design(report, read(GRAPH))
        data["bounds"] = schedule.samples(d, time, volts)
        data["period_ranges"] = schedule.windows(d, data["bounds"])
    except ValueError as err:
        data["projection_error"] = str(err)
    dest = RUNS / case_name(report, burst)
    dest.mkdir(parents=True)
    if startup.initial_port(report["errors"]):
        initial = startup.observe(d, time, volts)
        (dest / "startup.json").write_text(json.dumps(
            initial, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n")
    for name in ["results.json", "pins.json"]:
        if (work / name).is_file():
            (dest / name).write_bytes((work / name).read_bytes())
    (dest / "timing.json").write_text(json.dumps(data, separators=(",", ":"),
                                                allow_nan=False) + "\n")
    print(dest)


def wave_overlap(tx, half, row):
    """Count useful words fully encoded before any bit of an older result arrives."""
    def span(pairs, values, edges):
        times = [[] for _ in values]
        for bit, (one, zero) in enumerate(pairs):
            both = sorted([(t, 1) for t in edges[one]] + [(t, 0) for t in edges[zero]])
            require([v for _, v in both] == [x >> bit & 1 for x in values],
                    f"wrong pulses on {one}/{zero}")
            for dst, (t, _) in zip(times, both, strict=True):
                dst.append(t)
        return [[min(t), max(t)] for t in times[:row["useful"]]]

    inputs = span([emit.pair(i) for i in range(65)], row["source"]["words"], tx)
    outputs = span([(f"pin_xrx{i}_one", f"pin_xrx{i}_zero") for i in range(32)],
                   row["expected"], {k: e["rise_ps"] for k, e in half.items()})
    waves = []
    for i, ((start, end), (first, last)) in enumerate(zip(inputs, outputs, strict=True)):
        require(start < end < first <= last, "incorrect TX/RX order")
        # Half-open intervals [last TX rise, first RX rise) exclude a completed word.
        whole = [j for j in range(i + 1) if outputs[j][0] > end]
        waves.append(dict(tx_ps=[start, end], rx_ps=[first, last], in_flight=whole))
    # A receiver pulse can still be high after a word has started to arrive.
    # At the last new TX rise, look for both an intermediate gate still high
    # from the previous word and a live receiver input from two words back.
    three = []
    width = row["quality"]["transmitters"]["width_ps"][0]
    handoffs = row["core"]["overlap"]
    for i in range(2, len(waves)):
        if not handoffs:
            break
        a, b = waves[i]["tx_ps"]
        prior = handoffs[i-1]
        require(prior["new_launch"] == i and prior["input_span_ps"] == [a, b],
                "different transmitter crossings")
        if not prior["old_gates_high"] or a + width <= b:
            continue
        live = prior["witness"]
        require(live["rise_ps"] < a and live["fall_ps"] > b, "inactive gate witness")
        ends = []
        for bit in range(32):
            value = row["expected"][i-2] >> bit & 1
            pin = f"pin_xrx{bit}_{'one' if value else 'zero'}"
            index = sum((w >> bit & 1) == value for w in row["expected"][:i-2])
            rise, fall = (half[pin][key][index] for key in ("rise_ps", "fall_ps"))
            if rise <= b < fall:
                ends.append((fall, pin))
        if ends:
            end, pin = max(ends)
            three.append(dict(launch=i, time_ps=b, prior_gates=prior["old_gates_high"],
                              gate=live["pin"], older_receiver_pins=len(ends),
                              last_pin=pin, last_fall_ps=end,
                              shared_ps=round(min(a + width, live["fall_ps"], end) - b, 3)))
    return dict(max_words=max(len(x["in_flight"]) for x in waves), launches=waves,
                simultaneous_three=three)


def hold_challenge(row, pins, timing):
    """Compare the forecast at the selected D pin with the same transition in SPICE."""
    context = read(PREDICTION / "hold530_context.json")
    forecast = read(PREDICTION / "hold530_forecast.json")
    require(context["forecast_sha256"] == canonical_hash(forecast) and
            context["hold_ps"] == forecast["d_capture"]["hold_ps"],
            "different forecast")
    bit, i = 2, context["burst_index"]
    pin = f"pin_xout{bit}_d"
    require(context["pin"] == pin and i == 3 and context["new_value"] == 0,
            "different challenge transition")
    j = i + row["cycles"] - 1
    old, new = pins["windows"][pin][j:j+2]
    require((old[0], new[0]) == (1, 0), "missing fall on D2")
    edge = pins["half"][f"pin_xout{bit}_clk"]["rise_ps"][j]
    launch = row["source"]["rise_ps"] + i * row["source"]["period_ps"]
    slack = old[2] - edge - row["output"]["budget_ps"]["hold"]
    (start,), (end,) = timing["d2_fall_ps"]
    require(old[2] <= start < end <= new[1], "D2 crossing outside the measured samples")
    return dict(pin=pin, stream_cycle=context["stream_cycle"],
                forecast_ps=context["hold_ps"], observed_ps=round(slack, 3),
                predicted_D_ps=context["predicted_D_ps"],
                observed_D_ps=[round(x - launch, 3) for x in (start, end)],
                sample_bounds_ps=[round(x - launch, 3) for x in (old[2], new[1])])


def inspect(folder, graph, digest_graph, preflight, rows):
    name = folder.name
    row = read(folder / "results.json")
    timing = read(folder / "timing.json")
    c, src, layout = controls(row), row["source"], row["annotation"]
    burst = name.split("-")[-1]
    count, useful = len(src["words"]), row["useful"]
    require(name == case_name(row, burst), "case name differs")
    require(row["graph_sha256"] == digest_graph and row["name"] == graph["name"], "different graph")
    if c["mode"] == "extracted":
        path = ROUTES / (layout["route"] + ".json")
        require(layout == dict(route_check(path, preflight), output_load_ff=6),
                "different coupled route or load")
    require(row["cells"] == preflight["counts"] and layout["cells"] == preflight["physical_cells"]
            and layout["cell_area_um2"] == preflight["cell_area_um2"], "different hardware")
    one_cycle = burst in ("pair", "control")
    require(useful == len(rows[burst]) and c["cycles"] in ((1,) if one_cycle else (2, 3))
            and count - useful == (1 if one_cycle else 4),
            "wrong number of useful words, capture cycles or drain edges")
    padded = rows[burst] + [rows[burst][-1]] * (count - useful)
    require(list(zip(src["words"], row["expected"], strict=True)) == padded,
            "different operands, answers or drain")
    require(row["passed"] == (not row["errors"]) == (row["verdict"] == "pass"), "wrong verdict")
    require(src["high_ps"] == c["high_ps"] and 0 < c["high_ps"] < c["period_ps"],
            "wrong clock duty")
    vdd, temp, _, step = emit.CORNERS[c["corner"]]
    require((vdd, temp, step) == (row["supply_v"], row["temperature_c"], row["step_ps"]),
            "wrong model conditions")
    require((not row["drivers"]["passed"]) == ("drivers" in row["errors"]), "clock verdict differs")
    require(row["quality"] == row["core"]["quality"] and
            row["coverage"] == row["core"]["coverage"], "inconsistent electrical summary")
    gates = len(graph["nodes"])
    groups = dict(gates=gates, transmitters=65, receiver_inputs=32, timing=gates + 65,
                  logic_inputs=sum(len(g["args"]) for g in graph["nodes"]),
                  taps=preflight["spines"] * (graph["depth"] + 1))
    require(row["coverage"]["driver_events"] == count * (gates + 65), "wrong coverage")
    for k, n in groups.items():
        p = row["quality"][k]
        require(n == p["groups"] and p["expected_rises"] == n * count, f"missing {k}")
        if row["passed"]:
            require(p["observed_rises"] == n * count and not p["incomplete_groups"]
                    and p["min_peak"]["volts"] >= round(0.9 * row["supply_v"], 5)
                    and p["max_reset"]["volts"] < round(0.1 * row["supply_v"], 5), f"bad {k}")

    if "launch" in row:
        require(limits.launch(c["corner"], row["input"], c["period_ps"]) == row["launch"],
                "launch constraints differ")
        require((not row["launch"]["passed"]) == ("input" in row["errors"]),
                "launch guard verdict differs")
    if "period_ranges" in timing:
        require(schedule.windows(row, timing["bounds"]) == timing["period_ranges"],
                "capture projections differ")
    if row["passed"]:
        require(row["launch"]["passed"] and row["drivers"]["passed"] and
                row["tail"]["quiet_ps"] > 0 and "output" in row, "unqualified pass")
        require(all(v["ps"] > 0 for v in row["core"]["inputs_at_half_supply"].values()),
                "nonpositive data separation")

    bad = []
    read_ps = c["cycles"] * c["period_ps"] + c["read_delay_ps"]
    require(read_ps == row["read_ps"], "wrong read offset")
    for shift, readings in zip((-20, 0, 20), row["port_samples"], strict=True):
        wrong = 0
        for i, (sample, (_, answer)) in enumerate(zip(readings, rows[burst], strict=True)):
            errors = ((int(sample["high"], 16) ^ answer) | int(sample["unknown"], 16)).bit_count()
            require(sample["time_ps"] == src["rise_ps"] + i*c["period_ps"] + read_ps + shift
                    and errors == sample["bad_bits"] and int(sample["expected"], 16) == answer,
                    "wrong sampling time or bit count")
            wrong += errors
        bad.append(wrong)
    require(any(bad) == ("read" in row["errors"]), "inconsistent read failure")
    info = dict(settings=c, burst=burst, useful=useful, clocks=count, electrical=row["verdict"],
                errors=row["errors"], port_errors=bad, driver_events=(65 + gates) * count,
                read_ps=read_ps, energy_pj=row["energy_pj"],
                pj_per_useful=round(row["energy_pj"] / useful, 3),
                samples_sha256=row["samples_sha256"], hashes={p.name: digest(p)
                    for p in sorted(folder.glob("*.json"))})
    intervals = timing["interval_pj"]
    require(len(intervals) == count + 1 and
            abs(sum(intervals) - row["energy_pj"]) < 1e-6 * len(intervals),
            "clock intervals do not sum to the supply integral")
    # A window starts at a root with both a useful launch and a useful capture.
    occupied = intervals[1 + c["cycles"]:1 + useful]
    if occupied:
        info["occupied"] = dict(first=c["cycles"], last=useful - 1,
                                mean_pj=round(sum(occupied) / len(occupied), 3))
    if "tap" in timing:
        tap = timing["tap"]
        if all(tap.get(pin, {}).get("peak_v") for pin in ("f841", "p2_10_l2", "b2_10")):
            a, b = tap["b2_clk10"], tap["b2_neg12"]
            info["tap_example"] = dict(
                gate="f841", first_rise_ps=a["rise_ps"][0],
                high_end_ps=a["fall_ps"][0], delayed_end_ps=b["fall_ps"][0],
                first_peak_v={p: tap[p]["peak_v"][0] for p in ("b2_10", "p2_10_l2", "f841")})
    if "launch" in row:
        info["launch_margin_ps"] = row["launch"]["slack_ps"]
        if burst == "train":
            phase, slack = schedule.shared_phase(row, c["period_ps"])
            info["phase_proposal_ps"] = dict(offset=phase, projected_margin=slack)
    if startup.initial_port(row["errors"]):
        init = read(folder / "startup.json")
        info["after_fill"] = startup.replay(design(row, graph), init)
        if info["after_fill"]["passed"]:
            info["overlap"] = wave_overlap(timing["tx"], init["pins"]["half"], row)
    if "events_sha256" in row:
        require(digest(folder / "pins.json") == row["events_sha256"], "pin events differ")
        pins = read(folder / "pins.json")
        if "receiver" not in row["errors"] and "launch" not in row["errors"]:
            info["overlap"] = wave_overlap(timing["tx"], pins["half"], row)
        if "output" in row:
            output = check.capture(design(row, graph), pins)
            require(output == row["output"], "capture events differ")
            require(registered.capture_failure(output) == row["errors"].get("capture"),
                    "inconsistent capture verdict")
            if burst == "challenge":
                info["hold_challenge"] = hold_challenge(row, pins, timing)
            info["capture_margin_ps"] = output["margin_ps"]
            lo, hi = output["common_ps"]
            at = (c["cycles"] + 1) * c["period_ps"]
            info["next_root_margin_ps"] = [round(at - lo, 3), round(hi - at, 3)]
            # The first change of the 80 ps ramp is 40 ps before its center.
            info["before_next_input_ramp_ps"] = round(at + c["data_offset_ps"] - 40 - lo, 3)
    return info


def summarize():
    graph = read(GRAPH)
    emit.levels(graph)
    dg = canonical_hash(graph)
    plan = read(HERE / "preflight.json")
    require(plan["depth"] == graph["depth"] and plan["ports"] == 99,
            "placement does not match the operation")
    require(sum(plan["counts"].values()) == plan["physical_cells"] and
            round(sum(plan["occupied_um2"].values()), 4) == plan["cell_area_um2"],
            "area or count mismatch")
    rc = route_check(ROUTE, plan)
    probes = {}
    for path in sorted((HERE / "probes").glob("*.json")):
        row = read(path)
        require(path.stem == row["route"], "incorrect probe name")
        pulse = first_summary(row)
        probes[path.stem] = dict(pulse, sha256=digest(path))
        print(row["route"], "first pulse", len(pulse["weak"]), "weak,",
              len(pulse["missing"]), "missing or incomplete")
    cpu = read(HERE / "cpu.json")
    require(vectors(cpu["rows"]) == (HERE / "cpu.hex").read_text(), "CPU burst differs")
    rows = {b: emit.vectors(HERE / (b + ".hex")) for b in ("train", "cpu", "control")}
    control = read(HERE / "control.json")
    require(targets(control["rows"]) == (HERE / "control.hex").read_text(),
            "control burst differs")
    require(not {w for w, _ in rows["control"]} &
            {w for w, _ in rows["train"] + rows["cpu"]}, "reused control operand")
    for burst in rows.values():
        for word, answer in burst:
            require(evaluate(word) == emit.evaluate(graph, word)[1] == answer,
                    "operand or result mapping differs")
    require(not {w for w, _ in rows["train"]} & {w for w, _ in rows["cpu"]},
            "CPU burst shares a training input")
    require(vectors(cpu["one_cycle"]["rows"]) == vectors(cpu["rows"][:2]),
            "different operands at latencies 1 and 3")
    require(vectors(cpu["two_cycles"]["rows"]) == vectors(cpu["rows"]),
            "different operands at latencies 2 and 3")
    rows["pair"] = rows["cpu"][:2]
    if any(RUNS.glob("*-challenge")):
        context = read(PREDICTION / "hold530_context.json")
        require(context["source_log_sha256"] == cpu["sha256"]
                and context["hex_sha256"] == digest(CHALLENGE)
                and vectors(context["clock_rows"]) == CHALLENGE.read_text(),
                "different challenge operands")
        rows["challenge"] = emit.vectors(CHALLENGE)
        require(not {w for w, _ in rows["challenge"]} &
                {w for w, _ in rows["train"] + rows["cpu"]}, "reused challenge operand")
    runs = {p.name: inspect(p, graph, dg, plan, rows)
            for p in sorted(RUNS.iterdir()) if p.is_dir()}
    require(runs, "no measured cases")
    for name, result in runs.items():
        if result["burst"] in ("cpu", "challenge", "control"):
            base = "pair" if result["burst"] == "control" else "train"
            ref = name.removesuffix(result["burst"]) + base
            require(runs[ref]["settings"] == result["settings"], "changed setting")
            one, two = (read(RUNS / case / "results.json") for case in (name, ref))
            for key in ("annotation", "cells", "includes_sha256", "step_ps", "supply_v",
                        "temperature_c", "graph_sha256"):
                require(one[key] == two[key], f"{key} differs between bursts")
    return dict(graph_sha256=dg, cpu_sha256=cpu["sha256"], probes=probes,
                pair_trace_sha256=cpu["one_cycle"]["sha256"],
                two_cycle_trace_sha256=cpu["two_cycles"]["sha256"],
                control_trace_sha256=control["sha256"],
                route_sha256=digest(ROUTE), spef_sha256=rc["spef_sha256"],
                placement_sha256=digest(HERE / "preflight.json"), runs=runs)


def write_summary(summary):
    path = HERE / "summary.json"
    path.write_text(json.dumps(summary, indent=2, sort_keys=True, allow_nan=False) + "\n")


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--archive", type=Path, help="save electrical results from a fresh run")
    mode.add_argument("--record", action="store_true", help="write the checked comparison")
    parser.add_argument("--burst", choices=("cpu", "train", "pair", "challenge", "control"))
    args = parser.parse_args()
    if bool(args.archive) != bool(args.burst):
        parser.error("--archive needs --burst")
    if args.archive:
        archive(args.archive, args.burst)
    summary = summarize()
    path = HERE / "summary.json"
    if args.record or args.archive:
        write_summary(summary)
    else:
        require(summary == read(path), "stale physical comparison")
    for name, run in summary["runs"].items():
        print(name, run["electrical"], run["errors"], "wrong bits at read", run["port_errors"][1])
    print("PASS checked physical evidence", path)


if __name__ == "__main__":
    main()
