"""Replay the registered logic burst and compare it with the CPU launch log."""

from argparse import ArgumentParser
from bisect import bisect_left
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "physical"))

from report import canonical_hash, digest, interval_energy, read, require
from surfing.compile import emit
from surfing.compile_io import check, clocking
from surfing.readout import replay
from surfing.registered_pvt import limits
from surfing.tile import trace


def operands(run=None):
    cpu = read(HERE / "cpu.json")
    if run:
        source = read(run / "control.json")
        log = run / cpu["trace"]
        require(source["project"] == cpu["project"] and
                source["image_sha256"] == digest(run / "control.hex") == cpu["image_sha256"],
                "different processor or program image")
        require(digest(log) == cpu["sha256"] and
                log.read_text().splitlines()[4158:4161] == cpu["rows"], "different CPU trace")
        graph = read(run / "rv32_surf_logic_graph.json")
        require(canonical_hash(graph) == read(HERE.parent / "logic_stats.json")["graph_sha256"],
                "different graph in processor simulation")

    packed = []
    for cycle, row in enumerate(cpu["rows"], 4159):
        n, valid, code, left, right, result, pc = row.split()
        require(int(n) == cycle and valid == "1", "expected consecutive launches")
        op, a, b = (int(x, 16) for x in (code, left, right))
        require(0 <= a < 2**32 and 0 <= b < 2**32, "operand outside the launch bank")
        # Toggling the sign bit maps signed order to unsigned order.
        expected = {10: a & b, 3: (a << (b & 31)) & 0xffffffff,
                    18: int((a ^ 0x80000000) >= (b ^ 0x80000000))}[op]
        require(expected == int(result, 16), f"wrong answer at PC {pc}")
        word = (b << 37) | (a << 5) | op
        if run:
            require(emit.evaluate(graph, word)[1] == expected, f"wrong rails at PC {pc}")
        packed.append((word, expected))
    require(packed == emit.vectors(HERE / "cpu.hex"), "SPICE operands differ from CPU trace")
    return packed


def check_report(path, rows):
    r = read(path / "results.json")
    stats = read(HERE.parent / "logic_stats.json")
    src = r["source"]
    hardware = r["annotation"]
    require(r["graph_sha256"] == stats["graph_sha256"] and r["profile"] == "folded" and
            hardware["mode"] == "estimated" and hardware["output_load_ff"] == 6 and
            hardware["core_cell_area_um2"] == stats["cell_area_um2"] and
            hardware["cells"] == sum(r["cells"].values()),
            "different graph or wiring")
    require((r["corner"], r["supply_v"], r["temperature_c"], r["step_ps"]) == ("tt", 1.8, 25, 5)
            and (src["period_ps"], src["high_ps"], r["high_ps"], r["data_offset_ps"],
                 r["cycles"], r["read_delay_ps"], r["read_ps"]) == (4600, 380, 380, -255, 1, 1000, 5600),
            "different corner or schedule")
    count = len(rows) + 1
    require(r["useful"] == len(rows) and
            list(zip(src["words"], r["expected"], strict=True)) == rows + [rows[-1]],
            "wrong launch or drain")
    require(r["passed"] == (not r["errors"]) == (r["verdict"] == "pass"), "inconsistent verdict")
    require(r["quality"] == r["core"]["quality"] and r["coverage"] == r["core"]["coverage"],
            "different pulse reports")
    gates, tx = stats["data_cells"], stats["physical_pairs"]
    groups = dict(gates=gates, transmitters=tx, timing=gates + tx,
                  taps=stats["spines"] * (stats["depth"] + 1), receiver_inputs=stats["capture_bits"],
                  logic_inputs=sum(emit.ARITY[k] * n for k, n in stats["counts"].items()))
    require(r["coverage"]["driver_events"] == (tx + gates) * count and
            r["coverage"]["gate_input_pairs"] == groups["logic_inputs"], "incomplete coverage")
    for family, size in groups.items():
        p = r["quality"][family]
        require(p["groups"] == size and p["expected_rises"] == size * count, f"missing {family}")
        if r["passed"]:
            require(p["observed_rises"] == size * count and not p["incomplete_groups"]
                    and p["min_peak"]["volts"] >= 1.62 and p["max_reset"]["volts"] < 0.18,
                    f"weak or missing pulses at {family}")
    if "launch" in r:
        require(r["launch"] == limits.launch("tt", r["input"], 4600), "wrong launch constraints")
    if r["passed"]:
        changes = sum((a ^ b).bit_count() for a, b in zip(src["words"], src["words"][1:]))
        require(r["core"]["launch"]["changes"] == changes and not r["core"]["launch"]["failures"],
                "transmitter changes do not match issued operands")
        require(r["launch"]["passed"] and r["tail"]["quiet_ps"] > 0 and
                all(r["core"]["inputs_at_half_supply"][key]["ps"] > 0 for key in ("gap", "overlap")),
                "launch, separation or reset failed")
        drivers = r["drivers"]
        require(drivers["passed"] and not drivers["failures"] and
                set(drivers["groups"]) == set(clocking.STAGES) and
                drivers["groups"]["launch"]["sinks"]["pins"] == tx and
                drivers["groups"]["capture"]["sinks"]["pins"] == stats["capture_bits"],
                "clock coverage failed")
        require(digest(path / "pins.json") == r["events_sha256"], "changed pin events")
        bits = range(stats["capture_bits"])
        d = dict(r, capture_q=[f"out{i}" for i in bits],
                 capture_clocks=[f"pin_xout{i}_clk" for i in bits],
                 pins=dict(q=[f"pin_xout{i}_d" for i in bits],
                           outputs=[[f"pin_xrx{i}_one", f"pin_xrx{i}_zero"] for i in bits]))
        output = check.capture(d, read(path / "pins.json"))
        require(output == r["output"] and output["passed"], "wrong local capture")
    errors = 0
    for delta, samples in zip((-20, 0, 20), r["port_samples"], strict=True):
        for j, (sample, (_, answer)) in enumerate(zip(samples, rows, strict=True)):
            bad = ((answer ^ int(sample["high"], 16)) | int(sample["unknown"], 16)).bit_count()
            require(sample["time_ps"] == src["rise_ps"] + j * 4600 + 5600 + delta
                    and sample["bad_bits"] == bad and int(sample["expected"], 16) == answer,
                    "wrong read timing or error count")
            errors += bad
    require(bool(errors) == ("read" in r["errors"]), "inconsistent port failure")
    return r


def measure(path, r):
    """Split supply energy at the root edges and bound voltages around the guarded reads."""
    raw = path / "trace.raw"
    require(digest(path / "run.sp") == r["deck_sha256"] and
            trace.payload_sha256(raw) == r["samples_sha256"], "wrong deck or transient")
    for name, expected in r["includes_sha256"].items():
        require(digest(path / name) == expected, f"different {name}")
    time, volts = trace.read_raw(raw, r["source"]["stop_ps"])
    require(len(time) == r["samples"], "incomplete trace")
    extrema = {0: [], 1: []}
    for samples in r["port_samples"]:
        for sample in samples:
            j = bisect_left(time, sample["time_ps"])
            word = int(sample["expected"], 16)
            for bit in range(r["coverage"]["receivers"]):
                extrema[(word >> bit) & 1].extend(volts[f"out{bit}"][j-1:j+1])
    return dict(results_sha256=digest(path / "results.json"),
                interval_pj=interval_energy(r, time, volts["i(vdd)"]),
                read_low_max_v=round(max(extrema[0]), 6), read_high_min_v=round(min(extrema[1]), 6))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--vcs", type=Path, help="check the original CAE run directory")
    parser.add_argument("--inputs-only", action="store_true")
    parser.add_argument("--raw", type=Path, help="compare a new compile_io transient")
    parser.add_argument("--archive", action="store_true", help="save evidence from --raw")
    args = parser.parse_args()
    if args.archive and (not args.raw or args.inputs_only):
        parser.error("--archive requires a full --raw check")
    rows = operands(args.vcs)
    if args.inputs_only:
        print("PASS", len(rows), "CPU logic launches")
        return
    path = args.raw or HERE
    r = check_report(path, rows)
    if args.raw:
        timing = measure(path, r)
        if args.archive:
            for name in ("results.json", "pins.json"):
                if (path / name).exists():
                    (HERE / name).write_bytes((path / name).read_bytes())
            (HERE / "timing.json").write_text(json.dumps(timing, indent=2, allow_nan=False) + "\n")
        require(timing == read(HERE / "timing.json"), "transient differs from archive")
    timing = read(HERE / "timing.json")
    require(digest(path / "results.json") == timing["results_sha256"] and
            len(timing["interval_pj"]) == len(replay.roots(r)) + 1 and
            abs(sum(timing["interval_pj"]) - r["energy_pj"]) < 0.000005,
            "changed report or inconsistent energy")
    if r["passed"]:
        require(timing["read_low_max_v"] <= 0.18 and timing["read_high_min_v"] >= 1.62,
                "unsettled registered levels")
    print(r["verdict"].upper(), r["name"], r["errors"], r["energy_pj"], "pJ")
    return int(not r["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
