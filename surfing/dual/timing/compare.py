"""Measure one- and two-issue controllers with a shared pulse unit or ordinary adders."""

import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "timing/surf"))
from screen import CORNERS, CHECKS, digest, run

TOP = "rv32_surf_dual"
BURST = ROOT / "surfing/control_burst"
RTL = HERE.parent / f"{TOP}.sv"
ADDER = ROOT / "timing/control/ordinary_add.sv"
GATE = ROOT.parent / "wave-physical/surfing/burst_clock/direct.json"
PLAN = ROOT / "surfing/physical/preflight.json"
SAMPLES = [PLAN.parent / f"measurements/estimated-tt-760-255-{name}/results.json"
           for name in ("train", "cpu")]
REFERENCE = ROOT / "timing/surf/l1.json"
EARLY = GATE.parent / "dual/results.json"
SCOREBOARD = HERE.parent / "scoreboard/rv32_surf_scoreboard.sv"
DEFAULTS = {"single": (RTL, 0, None), "dual": (RTL, 1, None)}
SCORES = {"owner": (SCOREBOARD, 1, 0), "serial": (SCOREBOARD, 1, 1),
          "raw": (SCOREBOARD.with_name("rv32_surf_raw.sv"), 1, None),
          "busy": (SCOREBOARD.with_name("rv32_surf_busy.sv"), 1, None)}
MEMORY = 2500
CLOCK = 6200


def read(path):
    return json.loads(path.read_bytes())


def map_core(path, tt, source, dual, serial):
    """Keep all mapped non-arithmetic cells unchanged across the two trials."""
    waw = "" if serial is None else f" -set SERIAL_WAW {serial}"
    parameters = (f"chparam -set DUAL {dual}{waw} {source.stem}\n"
                  f"synth -top {source.stem} -flatten -noabc")
    if source.stem != TOP:
        parameters += f"\nrename -top {TOP}"
    path.mkdir()
    (path / "abc.constr").write_text("set_driving_cell sky130_fd_sc_hd__buf_2\nset_load 0\n")
    abc = f'abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{tt}" -constr abc.constr'
    (path / "map.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{tt}"
read_verilog -lib -sv "{BURST / 'pair.sv'}"
read_verilog -sv "{source}"
{parameters}
dfflibmap -dont_use sky130_fd_sc_hd__edf* -liberty "{tt}"
{abc}
clean -purge
rename -enumerate
check -assert
select -assert-count 1 t:rv32_surf_pair
write_verilog -noattr -noexpr controller.v
write_json controller.json
design -save core
read_verilog -overwrite -sv "{BURST / 'boundary.sv'}"
flatten
select -assert-count 1 t:rv32_pair_pins
expose -evert t:rv32_pair_pins
rename -top {TOP}
cd {TOP}
rename arithmetic.region.tx macro_tx
rename arithmetic.region.q macro_q
rename arithmetic.region.select_second select_second
rename arithmetic.region.fast fast
cd ..
clean -purge
write_verilog -noattr -noexpr pulse.v
check -assert
tee -o pulse.json stat -json -liberty "{tt}"
design -reset
read_verilog -sv "{ADDER}"
synth -top ordinary_add -flatten -noabc
{abc}
clean -purge
write_verilog -noattr -noexpr adder.v
read_liberty -lib -ignore_miss_func "{tt}"
check -assert
tee -o adder.json stat -json -liberty "{tt}"
design -load core
read_verilog -overwrite -sv {'-D SECOND' if dual else ''} "{HERE / 'fixed.sv'}" adder.v
flatten
clean -purge
check -assert
write_verilog -noattr -noexpr fixed.v
tee -o fixed.json stat -json -liberty "{tt}"
""")
    run(["yosys", "-s", "map.ys"], path, "yosys.log")


def groups(path, dual):
    d = read(path / "controller.json")["modules"][TOP]
    cells = d["cells"]
    pins = cells["arithmetic"]["connections"]
    q = {c["connections"]["Q"][0]: n for n, c in cells.items()
         if c["type"] == "sky130_fd_sc_hd__dfxtp_1"}
    names = {}
    for n, net in d["netnames"].items():
        if n.startswith("_"):
            continue
        for i, b in enumerate(net["bits"]):
            if b in q:
                names[q[b]] = n if len(net["bits"]) == 1 else f"{n}[{i}]"

    def bank(name):
        return [q[b] for b in d["netnames"][name]["bits"] if b in q]

    with (path / "groups.tcl").open("w") as f:
        def group(name, members):
            if not members or len(members) != len(set(members)):
                raise ValueError(f"missing or repeated members in {name}")
            for pin in ("CLK", "D"):
                pins = " ".join(f"{n}/{pin}" for n in members)
                print(f"set {name.replace('#', pin.lower())} [get_pins {{{pins}}}]", file=f)

        group("slow_#", q.values())
        group("pc_#", bank("imem_addr"))
        group("target_#", bank("direct_target"))
        if dual:
            for key, token in (("matches", ".select_q["), ("snapshot", ".snapshot["),
                               ("scores", "scoreboard["), ("scores", "waiting[")):
                members = [n for n, net in names.items() if token in net]
                if members:
                    group(key + "_#", members)
        print("set lanes {first second}" if dual else "set lanes {first}", file=f)
        for lane in ("first", "second"):
            tx = []
            for suffix in ("a", "b", "sub"):
                label = f"{lane}_{suffix}"
                for i, b in enumerate(pins[label]):
                    if b in q:
                        names[q[b]] = label if suffix == "sub" else f"{label}[{i}]"
                    tx.append(b)
            if not dual and lane == "second":
                if tx != ["0"] * 65:
                    raise ValueError("disabled second operand must be zero")
            else:
                group(f"tx_#({lane})", [q[b] for b in tx])
    for i in range(32):
        names[f"arithmetic.receive[{i}].save"] = f"first_q[{i}]"
    return len(q), names


def measure(path, unit, corner, lib, dual, names):
    out = path / f"{unit}-{corner}"
    out.mkdir()
    log = run(["sta", "-threads", "1", "-no_init", "-exit", str(HERE / "paths.tcl")],
              out, "sta.log", LIB=str(lib), UNIT=unit, DUAL=str(dual), CORNER=corner)
    if re.search(r"^(Error|Warning):", log, re.M):
        raise ValueError(f"OpenSTA diagnostics in {out / 'sta.log'}")
    paths = {}
    for line in log.splitlines():
        if line.startswith("PATH "):
            _, name, setup, hold, start, end = line.split()
            paths[name] = dict(setup_ps=int(setup), hold_ps=int(hold),
                               start=names.get(start.split("/")[0], start),
                               end=names.get(end.split("/")[0], end))
    width = re.search(r"\((?:high|low)\)\s+\S+\s+\S+\s+([-\d.]+)",
                      (out / "widths.rpt").read_text())
    result = dict(paths=paths, pulse_margin_ps=math.floor(1000 * float(width[1])),
                  violations={k: (out / f"{k}.rpt").read_text().count("(VIOLATED)") for k in CHECKS})
    if dual and unit == "pulse":
        for kind, letter in [("old", "a"), ("new", "b")]:
            lines = (out / f"{kind}.rpt").read_text().splitlines()
            arrivals = [float(line.split()[4]) * 1000 for line in lines if f"].{letter}/Y " in line]
            if len(arrivals) != 130:
                raise ValueError(f"missing selector leg {kind}")
            result[kind + "_ps"] = [round(value, 3) for value in (min(arrivals), max(arrivals))]
    print(out.name, paths["registers"], flush=True)
    return result


def system_paths(paths, memory=MEMORY):
    """One parallel instruction fetch, a data read or a store in a CPU cycle."""
    def cost(key):
        return paths[key]["setup_ps"]

    instruction = max(cost(k) for k in paths if k.startswith("instruction"))
    return dict(registers=cost("registers"), reset=cost("reset"),
                fetch=cost("fetch") + memory + instruction,
                load=cost("request") + memory + cost("response"),
                store=cost("store") + memory)


def interface():
    """Intersect stable intervals and relative input margins across both TT traces."""
    bounds = []
    for path in SAMPLES:
        sample = read(path)
        if not sample["passed"] or (sample["cycles"], sample["source"]["period_ps"],
                                    sample["high_ps"], sample["data_offset_ps"]) != (3, 760, 380, -255):
            raise ValueError(f"unexpected launch profile in {path}")
        bounds.append((sample["output"]["common_ps"], sample["launch"]["slack_ps"]))
    stable = [max(a[0] for a, _ in bounds), min(a[1] for a, _ in bounds)]
    # The 80 ps ramp center must follow clock fall by at least 40 ps.
    # At a nominal 505 ps center, the external and transmitter checks
    # bound how far either direction can move with other delays fixed.
    early = max(420, 505 - min(min(s["ext_post"], s["tx_post"]) for _, s in bounds))
    late = min(720, 505 + min(min(s["ext_pre"], s["tx_pre"]) for _, s in bounds))
    return dict(first_stable_ps=stable, select_window_ps=[early, late])


def burst_limits(report, generator, clock, select_shift=0):
    """Project one burst schedule using conservative measured clock extrema."""
    paths = report["paths"]
    dual = "second_return" in paths
    first_min, first_max = generator["first_ps"]
    gap_min, gap_max = generator["period_ps"]
    clear_min, clear_max = generator["select_end_ps"]
    sel_min, sel_max = generator["select_from_first_ps"]
    bounds = interface()
    begin, end = bounds["first_stable_ps"]
    early, late = bounds["select_window_ps"]
    # A longer high phase postpones the start of a safe ramp. An
    # earlier second clock shortens the available transmitter lead.
    early = max(early, max(generator["high_ps"]) + 40)
    late += min(0, gap_min - 760)

    def cost(key):
        return paths[key]["setup_ps"]

    # OpenSTA costs already include ±20 ps of uncertainty. The input
    # constraint applies to both operand banks before the first pulse.
    tx = [v for k, v in paths.items() if k.startswith("input_")]
    earliest = max(row["setup_ps"] for row in tx) + 255
    last = first_max + 4 * gap_max
    limits = system_paths(paths)
    limits.update(first_return=math.ceil(last + cost("first_return")),
                  rearm=math.ceil(clear_max + cost("recover") - first_min + 255),
                  clear_before_cpu=math.ceil(clear_max),
                  drain=math.ceil(last + 420 - min(row["hold_ps"] for row in tx)))
    if "select_low_ps" in generator:
        limits["clear_before_cpu"] = generator["select_low_ps"][1] + 20
    if dual:
        # Reserve 550 ps after edge 5 for macro Q. Measured Q settled
        # no later than 542.5 ps after the corresponding capture edge.
        limits["second_return"] = math.ceil(last + 550 + cost("second_return"))
    guarded = [sel_min + paths["select"]["hold_ps"] + select_shift,
               sel_max + cost("select") + select_shift]
    margins = dict(inputs=first_min - earliest, transfer_setup=4 * gap_min - begin - cost("handoff"),
                   transfer_hold=end - 4 * gap_max + min(0, paths["handoff"]["hold_ps"]),
                   select_early=guarded[0] - early, select_late=late - guarded[1],
                   drain_hold=clear_min + paths["recover"]["hold_ps"] - last - 420,
                   pulse_width=report["pulse_margin_ps"])
    if dual:
        margins["enable_overlap"] = report["old_ps"][0] - report["new_ps"][1]
    margins.update({k: clock - v for k, v in limits.items()})
    passed = (generator["passed"] and max(generator["select_rise_slew_ps"]) <= 53
              and min(margins.values()) >= 0 and not sum(report["violations"].values())
              and paths["registers"]["hold_ps"] >= 0)
    return dict(clock_ps=clock, earliest_first_ps=earliest, first_ps=generator["first_ps"],
                limits_ps=limits, select_window_ps=[round(early, 3), round(late, 3)],
                select_guarded_ps=[round(x, 3) for x in guarded],
                margins_ps={k: round(v, 3) for k, v in margins.items()}, passed=passed)


def evaluate(row, unit, corner):
    paths = row["paths"]
    costs = system_paths(paths)
    floor = max(costs.values())
    eligible = paths["registers"]["hold_ps"] >= 0 and not sum(row["violations"].values())
    if unit == "pulse":
        period = None
        eligible = eligible and corner == "tt"
        if corner == "tt":
            gate = read(GATE)["cases"]["aa"]
            nominal = burst_limits(row, gate, CLOCK)
            row["burst"] = nominal
            eligible = eligible and nominal["passed"]
            period = CLOCK
    else:
        period = floor
        if unit == "fixed":
            # The fixed run uses a 50% duty cycle at 6200 ps.
            row["projected_pulse_margin_ps"] = math.floor(row["pulse_margin_ps"]
                                                          + (floor - CLOCK) / 2)
            eligible = eligible and row["projected_pulse_margin_ps"] >= 0
    row.update(system_ps=costs, limit=max(costs, key=costs.get),
               period_ps=period, eligible=eligible)


def area(path, flops, dual, unit):
    stats = read(path / f"{unit}.json")["design"]
    saved = 32 if unit == "pulse" else 0
    if stats["num_cells_by_type"]["sky130_fd_sc_hd__dfxtp_1"] != flops + saved:
        raise ValueError("added or removed controller flops")
    overhead = 0
    if saved:
        overhead = read(PLAN)["cell_area_um2"] + read(GATE)["hardware"]["cell_um2"]
    adder = read(path / "adder.json")["design"]
    if adder.get("sequential_area", 0):
        raise ValueError("unexpected state in ordinary adder")
    return dict(mapped_sha256=digest(path / f"{unit}.v"), mapped_flops=flops + saved,
                mapped_sequential_um2=stats["sequential_area"], mapped_um2=stats["area"],
                ordinary_adders_um2=0 if saved else round(adder["area"] * (dual + 1), 4),
                area_um2=round(stats["area"] + overhead, 4))


def prove(path, tt, dual):
    (path / "proof.ys").write_text(f"""read_liberty -ignore_miss_func "{tt}"
read_verilog -sv {'-D SECOND' if dual else ''} adder.v "{HERE / 'fixed.sv'}" "{HERE / 'proof.sv'}"
prep -top pair_proof -flatten
check -assert
sat -verify -prove matches 1
""")
    run(["yosys", "-s", "proof.ys"], path, "proof.log")


def gather(out, libs, variants):
    result = dict(yosys=run(["yosys", "-V"], out, "yosys.version").strip(),
                  sta=run(["sta", "-version"], out, "sta.version").strip(),
                  libraries={lib.name: digest(lib) for lib in libs})
    for label, (source, dual, serial) in variants.items():
        path = out / label
        map_core(path, libs[0], source, dual, serial)
        prove(path, libs[0], dual)
        flops, names = groups(path, dual)
        core = result[label] = dict(controller_sha256=digest(path / "controller.v"),
                                    adder_sha256=digest(path / "adder.v"), slow_flops=flops)
        for unit in ("pulse", "fixed"):
            entry = core[unit] = area(path, flops, dual, unit)
            for corner, lib in zip(CORNERS, libs):
                entry[corner[:2]] = measure(path, unit, corner[:2], lib, dual, names)
    return result


def inputs(variants):
    files = [ADDER, BURST / "pair.sv", BURST / "boundary.sv",
             HERE / "fixed.sv", HERE / "proof.sv", HERE / "paths.tcl", Path(__file__),
             ROOT / "timing/surf/screen.py", REFERENCE, PLAN, GATE, EARLY, *SAMPLES]
    files.extend(source for source, _, _ in variants.values())
    return {os.path.relpath(f, ROOT): digest(f) for f in files}


def add_estimates(result, variants):
    reference = read(REFERENCE)
    if result["libraries"] != reference["libraries"]:
        raise ValueError("expected the same Liberty inputs as the reference")
    for name, source in reference["rv32_core"]["inputs"].items():
        if name != "mapped.v" and source != digest(ROOT / name):
            raise ValueError(f"stale reference for {name}")
    result["reference"] = {}
    for key, measured in reference["rv32_core"]["corners"].items():
        entry = {k: measured[k] for k in ("paths", "violations", "pulse_margin_ps")}
        evaluate(entry, "reference", key[:2])
        result["reference"][key[:2]] = entry

    direct, early = read(GATE), read(EARLY)
    for generator in (direct, early):
        if [generator[k] for k in ("macro_load_ff", "capture_load_ff", "mux_load_ff")] != [82.12, 121.408, 12]:
            raise ValueError("burst clock loads differ from mapped boundary")
    result.update(memory_ps=MEMORY, inputs=inputs(variants), interface=interface())
    for variant in variants:
        core = result[variant]
        for unit in ("pulse", "fixed"):
            for corner in CORNERS:
                evaluate(core[unit][corner[:2]], unit, corner[:2])
        tt = core["pulse"]["tt"]
        for label, case, period in (("early", "cpu5500", 5500), ("short", "short5200", 5200)):
            block = "short_hardware" if label == "short" else "hardware"
            area_delta = early[block]["cell_um2"] - direct["hardware"]["cell_um2"]
            projected = burst_limits(tt, early["cases"][case], period)
            core[label] = dict(area_um2=round(core["pulse"]["area_um2"] + area_delta, 4),
                               tt=dict(period_ps=period, eligible=projected["passed"], burst=projected))
        core["other_clocks"] = {case: burst_limits(tt, early["cases"][case], period)
                                for case, period in (("cpu5300", 5300), ("cpu5200", 5200))}
    if len({result[k]["adder_sha256"] for k in variants}) != 1:
        raise ValueError("different adder maps")


def validate(data, variants):
    if inputs(variants) != data["inputs"]:
        raise ValueError("sources changed, rerun --remap")
    updated = json.loads(json.dumps(data))
    add_estimates(updated, variants)
    if updated != data:
        raise ValueError("timing arithmetic differs from the archive")
    for name in variants:
        core = data[name]
        for unit in ("fixed", "pulse", "early", "short"):
            tt = core[unit]["tt"]
            status = "eligible" if tt["eligible"] else "excluded"
            print(f"{name} {unit} TT {tt['period_ps']} ps, {core[unit]['area_um2']:.1f} um² {status}")
            if not tt["eligible"] and variants == DEFAULTS:
                raise ValueError(f"{name} {unit} misses TT timing")
        for corner in ("tt", "ff", "ss"):
            pulse, fixed = core["pulse"][corner], core["fixed"][corner]
            if (corner != "tt" and pulse["eligible"]) or not fixed["eligible"]:
                raise ValueError(f"unexpected eligibility for {name} {corner}")
            common = pulse["paths"].keys() & fixed["paths"].keys()
            for key in common - {"registers"}:
                if pulse["paths"][key] != fixed["paths"][key]:
                    raise ValueError(f"controller mismatch at {name} {corner} {key}")
    if variants == SCORES:
        for k in variants:
            bits = {"owner": 186, "serial": 186, "busy": 31, "raw": 0}[k]
            if data[k]["slow_flops"] != 2415 + bits:
                raise ValueError(f"unexpected storage in {k}")
            paths = data[k]["fixed"]["tt"]["paths"]
            needed = {"matches", "snapshot"}
            if bits:
                needed.update(("score_read", "score_write"))
            if not needed <= paths.keys():
                raise ValueError("missing scoreboard timing groups")
        print("PASS matched scoreboard paths and clock estimates")
        return
    # Move one edge while keeping all arithmetic measurements fixed.
    # An early select can disturb the first launch, a late one the next.
    tt = data["dual"]["pulse"]["tt"]
    rejected = data["dual"]["other_clocks"]["cpu5200"]
    if rejected["passed"] or rejected["margins_ps"]["clear_before_cpu"] >= 0:
        raise ValueError("unmodified selector should miss the 5200 ps rearm guard")
    gate = read(GATE)["cases"]["aa"]
    for shift, check in ((-25, "select_early"), (25, "select_late")):
        trial = burst_limits(tt, gate, CLOCK, select_shift=shift)
        if trial["passed"] or trial["margins_ps"][check] >= 0:
            raise ValueError(f"failed to reject selector shift {shift}")
    if burst_limits(tt, gate, 5500)["margins_ps"]["second_return"] >= 0:
        raise ValueError("original first edge should miss the faster return deadline")
    if system_paths(tt["paths"], memory=4500)["load"] <= CLOCK:
        raise ValueError("slower data service should exceed the period")
    print("PASS matched controller paths, corner checks and negative trials")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scoreboards", action="store_true", help="compare scoreboard and raw field variants")
    parser.add_argument("--remap", action="store_true", help="run Yosys and OpenSTA, compare with archive")
    parser.add_argument("--record", action="store_true", help="replace the archive with a new map")
    args = parser.parse_args()
    variants = SCORES if args.scoreboards else DEFAULTS
    archive = HERE / ("scoreboards.json" if args.scoreboards else "results.json")
    if args.record and not args.remap:
        parser.error("--record requires --remap")
    if not args.remap:
        validate(read(archive), variants)
        return
    work = Path(tempfile.mkdtemp(prefix="dual-timing."))
    print(work, flush=True)
    libs = [Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{c}.lib" for c in CORNERS]
    before = inputs(variants)
    data = gather(work, libs, variants)
    add_estimates(data, variants)
    if before != data["inputs"]:
        raise ValueError("inputs changed during run")
    text = json.dumps(data, indent=2) + "\n"
    (work / "results.json").write_text(text)
    validate(data, variants)
    if args.record:
        archive.write_text(text)
    elif data != read(archive):
        raise ValueError("map differs from archive")


if __name__ == "__main__":
    main()
