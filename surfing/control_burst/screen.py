"""Map the shared burst controller and measure its slow and phased TT paths."""

import argparse
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

# Load the shared screen helpers even when this file is itself imported as screen.
spec = importlib.util.spec_from_file_location("rv32_map", ROOT / "timing/surf/screen.py")
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)
CHECKS, digest, run = helpers.CHECKS, helpers.digest, helpers.run

TOP = "rv32_surf_burst"
RTL = HERE / (TOP + ".sv")
BOUNDARY = HERE / "boundary.sv"


def build(path, lib):
    (path / "abc.constr").write_text("set_driving_cell sky130_fd_sc_hd__buf_2\nset_load 0\n")
    (path / "map.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{lib}"
read_verilog -sv "{BOUNDARY}" "{RTL}"
hierarchy -check -top {TOP}
proc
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
synth -top {TOP} -flatten -noabc
dfflibmap -dont_use sky130_fd_sc_hd__edf* -liberty "{lib}"
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{lib}" -constr abc.constr
clean -purge
rename -enumerate
write_verilog -noattr -noexpr mapped.v
check -assert
tee -o stats.json stat -json -liberty "{lib}"
write_json mapped.json
""")
    run(["yosys", "-s", "map.ys"], path, "yosys.log")


def groups(path):
    design = json.loads((path / "mapped.json").read_bytes())["modules"][TOP]
    cells = design["cells"]
    flops = {c["connections"]["Q"][0]: n for n, c in cells.items()
             if c["type"] == "sky130_fd_sc_hd__dfxtp_1"}
    fast = [n for n in flops.values() if n.startswith("arithmetic.receive[")]
    slow = [n for n in flops.values() if n not in fast]

    def driver(name, pin):
        return flops[cells[name]["connections"][pin][0]]

    second = [driver(f"arithmetic.drive[{i}].b", "A") for i in range(65)]
    pc = [flops[b] for b in design["ports"]["imem_addr"]["bits"]]
    mem = [flops[b] for b in design["ports"]["dmem_addr"]["bits"]]
    with (path / "groups.tcl").open("w") as f:
        for group, members in dict(slow=slow, fast=fast, second=second, pc=pc, mem=mem).items():
            for pin in ("CLK", "D"):
                pins = " ".join(f"{name}/{pin}" for name in members)
                print(f"set {group}_{pin.lower()} [get_pins {{{pins}}}]", file=f)

    def named(*prefixes):
        return [flops[b] for name, net in design["netnames"].items()
                if name.startswith(prefixes) for b in net["bits"] if b in flops]

    roles = dict(array=named("regs["), pc=pc, tags=named("bypass["),
                 snapshot=named("src_a.snapshot", "src_b.snapshot"),
                 second_operands=second, saved_first=fast, decode=named("decoded"),
                 execute=named("ex"), commit=named("commit_"),
                 source_matches=named("src_a.match_q", "src_b.match_q"),
                 redirect_pending=named("ctrl_valid"))
    assigned = [c for role in roles.values() for c in role]
    storage = {k: len(v) for k, v in roles.items()}
    if (len(assigned) != len(set(assigned)) or set(assigned) != set(flops.values())
            or list(storage.values()) != [1024, 32, 212, 64, 65, 32, 65, 107, 103, 6, 1]):
        raise ValueError(f"missing or duplicated register groups {storage}")
    return storage


REPORT = HERE / "tt.json"
GATE = ROOT.parent / "wave-physical/surfing/burst_clock/direct.json"
PLAN = HERE.parent / "physical/preflight.json"
CASES = HERE.parent / "physical/measurements"
INPUTS = [RTL, BOUNDARY, HERE / "paths.tcl", Path(__file__), ROOT / "timing/surf/screen.py"]


def read(path):
    return json.loads(path.read_bytes())


def measure(path, lib):
    storage = groups(path)
    log = run(["sta", "-threads", "1", "-no_init", "-exit", str(HERE / "paths.tcl")],
              path, "sta.log", LIB=str(lib))
    if re.search(r"^(Error|Warning):", log, re.M):
        raise ValueError(f"OpenSTA diagnostics in {path / 'sta.log'}")
    paths = {}
    for line in log.splitlines():
        if line.startswith("PATH "):
            _, name, setup, hold, start, end = line.split()
            paths[name] = dict(setup_ps=int(setup), hold_ps=int(hold), start=start, end=end)
    if len(paths) != 17:
        raise ValueError("incomplete STA path coverage")
    # Check both polarities at the converging NAND, and include the
    # final buffers when checking the transition time at the macro.
    branches = {}
    for kind, letter in [("old", "a"), ("new", "b")]:
        body = (path / f"{kind}.rpt").read_text().splitlines()
        pins = [row.split() for row in body if f"].{letter}/Y " in row]
        outputs = [row.split() for row in body if "].driver/X " in row]
        if len(pins) != 2 or len(outputs) != 2:
            raise ValueError(f"missing {kind} branch paths")
        branches[kind] = dict(merge_ps=[1000 * float(p[4]) for p in pins],
                              port_ps=[1000 * float(p[4]) for p in outputs],
                              port_slew_ps=[1000 * float(p[2]) for p in outputs])
    stats = read(path / "stats.json")
    core = stats["design"]
    if sum(storage.values()) != core["num_cells_by_type"]["sky130_fd_sc_hd__dfxtp_1"]:
        raise ValueError("storage differs from map")
    width = re.search(r"\((?:high|low)\)\s+\S+\s+\S+\s+([-\d.]+)",
                      (path / "widths.rpt").read_text())
    return dict(yosys=stats["creator"], sta=run(["sta", "-version"], path, "sta.version").strip(),
                source_sha256={str(k.relative_to(ROOT)): digest(k) for k in INPUTS},
                liberty_sha256=digest(lib), mapped_sha256=digest(path / "mapped.v"),
                cell_area_um2=core["area"], storage=storage, paths=paths,
                violations={k: (path / f"{k}.rpt").read_text().count("(VIOLATED)") for k in CHECKS},
                selector=branches, pulse_margin_ps=math.floor(1000 * float(width.group(1))))


def projected(report):
    """Combine local TT path costs with separate unloaded-wire transient measurements."""
    gate, macro = read(GATE), read(PLAN)
    if [gate[k] for k in ("macro_load_ff", "capture_load_ff", "mux_load_ff")] != [82.12, 121.408, 12]:
        raise ValueError("burst clock loads changed")
    bounds = []
    for burst in ("cpu", "train"):
        sample = read(CASES / f"estimated-tt-760-255-{burst}/results.json")
        if not sample["passed"] or (sample["cycles"], sample["source"]["period_ps"],
                                    sample["high_ps"], sample["data_offset_ps"]) != (3, 760, 380, -255):
            raise ValueError("missing nominal registered adder measurements")
        bounds.append((sample["output"]["common_ps"], sample["launch"]["slack_ps"]))
    begin = max(interval[0] for interval, _ in bounds)
    end = min(interval[1] for interval, _ in bounds)
    # Data ramps must start after clock fall and end before TX setup.
    # The transmitter measurements account for the previous word too.
    early = max(420, 505 - min(min(s["ext_post"], s["tx_post"]) for _, s in bounds))
    late = min(720, 505 + min(min(s["ext_pre"], s["tx_pre"]) for _, s in bounds))
    paths, sel = report["paths"], report["selector"]

    def cost(key):
        return paths[key]["setup_ps"]

    # For selector ports the reported max already includes 20 ps of
    # uncertainty. The min is reduced by 20 ps in the hold path.
    slacks = dict(slow=6200-cost("registers"), inputs=1295-cost("first_input"),
                  first_return=6200-4590-max(cost("first_to_pc"), cost("first_to_mem")),
                  second_return=6200-5140-max(cost("second_to_pc"), cost("second_to_mem")),
                  transfer_setup=3040-begin-cost("handoff"),
                  transfer_hold=end-3040-max(0, -paths["handoff"]["hold_ps"]),
                  enable_overlap=sel["old"]["merge_ps"][0]-sel["new"]["merge_ps"][1],
                  select_early=20+paths["select"]["hold_ps"]-early,
                  select_late=late-20-cost("select"), rearm=6200+1295-5729-cost("recover"),
                  imem=6200-cost("fetch")-cost("instruction"),
                  load=6200-cost("request")-cost("response"), store=6200-cost("store"))
    if sum(report["violations"].values()) or min(slacks.values()) <= 0 or report["pulse_margin_ps"] <= 0:
        raise ValueError(f"TT screen rejected {slacks}")
    return dict(first_stable_ps=[begin, end], selector_window_ps=[early, late],
                selector_guarded_ps=[20+paths["select"]["hold_ps"], 20+cost("select")],
                margins_ps={k: round(v, 3) for k, v in slacks.items()},
                total_cell_area_um2=round(report["cell_area_um2"] + macro["cell_area_um2"]
                                          + gate["hardware"]["cell_um2"], 4))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remap", action="store_true", help="rebuild the Yosys and OpenSTA screens")
    parser.add_argument("--record", action="store_true", help="save a new mapping and projection")
    args = parser.parse_args()
    if args.record and not args.remap:
        parser.error("--record requires --remap")
    if args.remap:
        lib = Path(os.environ["SKY130HD"]).resolve() / "sky130_fd_sc_hd__tt_025C_1v80.lib"
        build_root = ROOT / "build/timing"
        build_root.mkdir(parents=True, exist_ok=True)
        path = Path(tempfile.mkdtemp(prefix="control-burst.", dir=build_root))
        print(path, flush=True)
        build(path, lib)
        report = measure(path, lib)
        report["projection"] = projected(report)
        body = json.dumps(report, indent=2) + "\n"
        (path / "summary.json").write_text(body)
        if args.record:
            REPORT.write_text(body)
    else:
        report = read(REPORT)
    if report["source_sha256"] != {str(p.relative_to(ROOT)): digest(p) for p in INPUTS}:
        raise ValueError("stale burst map")
    if report["projection"] != projected(report) or read(REPORT) != report:
        raise ValueError("stale burst timing projection")
    print("PASS projected TT margins (ps)", report["projection"]["margins_ps"])


if __name__ == "__main__":
    main()
