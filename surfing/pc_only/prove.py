"""Check PC-only state, legal latch phases and both rails of the emitted graphs."""

import argparse
from collections import Counter
from functools import cache
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
TOP = "rv32_pc_only_core"
WINDOWS = ("ack", "drop", "offer", "send", "receive", "decide", "return_word", "write_window")
LATCHES = dict(regs=992, insn=32, effects=134, commit_data=32, armed=1, done=1, accepted=1)


def audit(module):
    """Treat closed Q as arbitrary, including after a canceled instruction."""
    cells, ports = module["cells"], module["ports"]
    nets = module["netnames"]
    drivers = {}
    stored = set()
    ff = set()
    for name, c in cells.items():
        kind, pins = c["type"], c["connections"]
        if kind == "$sdffe":
            if pins["CLK"] != ports["clk"]["bits"] or int(c["parameters"]["CLK_POLARITY"], 2) != 1:
                raise ValueError("PC is on the wrong clock")
            ff.update(pins["Q"])
        elif kind == "$dlatch":
            stored.update(pins["Q"])
        elif kind == "$scopeinfo":
            continue
        elif kind not in {"$and", "$logic_and", "$or", "$logic_or", "$mux", "$not", "$logic_not"}:
            raise ValueError(f"unexpected cell {kind}")
        for bit in pins.get("Q", pins.get("Y", [])):
            if bit in drivers:
                raise ValueError("duplicate driver")
            drivers[bit] = name
    expected = {b for label in LATCHES for b in nets[label]["bits"]}
    if ff != set(nets["pc"]["bits"]) or len(ff) != 30:
        raise ValueError("edge state other than the aligned PC")
    if stored != expected or any(len(nets[k]["bits"]) != n for k, n in LATCHES.items()):
        raise ValueError("unexpected local storage")

    def check(active, reset):
        fixed = {ports[p]["bits"][0]: int(p in active) for p in WINDOWS}
        fixed[ports["reset"]["bits"][0]] = reset

        @cache
        def constant(wire):
            if wire in ("0", "1"):
                return int(wire)
            if wire not in drivers:
                return fixed.get(wire)
            c = cells[drivers[wire]]
            pins, kind = c["connections"], c["type"]
            if len(pins.get("Y", [])) != 1 or any(len(bits) != 1 for bits in pins.values()):
                return None
            a = constant(pins["A"][0])
            if kind in ("$not", "$logic_not"):
                return None if a is None else 1-a
            b = constant(pins["B"][0])
            if kind == "$mux":
                s = constant(pins["S"][0])
                return a if s == 0 else b if s == 1 else None
            if kind in ("$and", "$logic_and"):
                return 0 if 0 in (a, b) else 1 if a == b == 1 else None
            if kind in ("$or", "$logic_or"):
                return 1 if 1 in (a, b) else 0 if a == b == 0 else None
            raise ValueError(kind)

        edges = {}
        for name, c in cells.items():
            pins, kind = c["connections"], c["type"]
            if kind in ("$sdffe", "$scopeinfo"):
                continue
            if kind == "$dlatch":
                enable = constant(pins["EN"][0])
                if enable is not None and enable != int(c["parameters"]["EN_POLARITY"], 2):
                    continue
                fields = ["D", "EN"] if enable is None else ["D"]
            elif kind == "$mux":
                select = constant(pins["S"][0])
                fields = ["A", "B", "S"] if select is None else ["AB"[select]]
            else:
                if len(pins["Y"]) == 1 and constant(pins["Y"][0]) is not None:
                    continue
                fields = [key for key in ("A", "B") if key in pins]
            # Include every possible combinational input of every open latch.
            # Grouping vector cells can add dependencies but cannot remove any.
            edges[name] = {drivers[i] for field in fields for i in pins[field] if i in drivers}
        try:
            TopologicalSorter(edges).prepare()
        except CycleError as e:
            raise ValueError(f"transparent feedback at {active}, reset={reset}: {e}") from e

    phases = [(), *((p,) for p in WINDOWS), ("write_window", "return_word")]
    for phase in phases:
        for reset in (0, 1):
            check(phase, reset)
    # Simultaneously transparent issue-result and writeback latches
    # would feed a changing RF straight back into the same operation.
    try:
        check(("receive", "write_window"), 0)
    except ValueError as error:
        if not isinstance(error.__cause__, CycleError):
            raise
    else:
        raise ValueError("missed deliberately overlapping capture and RF write")
    print("PASS rejected simultaneous receive and write_window")
    print(f"PASS {len(ff)} PC flops, {len(stored)} latch bits, no transparent loops "
          f"in {2*len(phases)} phase/reset combinations", flush=True)


def run(out):
    subprocess.run([sys.executable, "-B", HERE/"compile.py", "--out", out], check=True)
    model = out/"pc_only_graph.sv"

    def yosys(script, *files):
        subprocess.run(["yosys", "-q", "-f", "verilog -sv -noautowire -D SYNTHESIS",
                        "-p", script, *files], check=True)

    with tempfile.TemporaryDirectory() as temp:
        shell, design = Path(temp)/"shell.json", Path(temp)/"core.json"
        yosys(f"hierarchy -check -top {TOP}; design -save rtl; "
              f'proc; flatten; opt; write_json "{design}"; design -load rtl; '
              "blackbox rv32_pc_primary rv32_pc_return; proc; flatten -noscopeinfo; "
              f'opt_dff -keepdc; techmap; opt_expr -keepdc; opt_clean; write_json "{shell}"',
              HERE/"core.sv", model)
        audit(json.loads(design.read_bytes())["modules"][TOP])
        cells = json.loads(shell.read_bytes())["modules"][TOP]["cells"]
        counts = Counter(c["type"] for c in cells.values())
        print("Boundary cells", dict(sorted(counts.items())), flush=True)

    yosys("hierarchy -check -top rv32_pc_rails; proc; flatten; techmap; opt; "
          "abc -g simple; opt; check -assert; sat -prove ok 1 -verify -timeout 90",
          HERE.parent/"state_cut/step.sv", model, HERE/"rails.sv")
    print("PASS both settled rails for 134 issue outputs and 32 writeback outputs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        run(args.out)
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
