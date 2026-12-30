"""Check local pulse placement and combinational feedback in each reachable phase."""

from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TOP = "rv32_pc_board_core"
PINS = "ack drop offer send receive decide return_word write_window".split()


def parse(model, service):
    """Use the actual two-way parameter choices in the simulation wrapper."""
    periods = re.findall(r"PERIOD = SERVICE \? (\d+) : (\d+);", model)
    transitions = re.findall(r"(\w+) <= #\(SERVICE \? (\d+) : (\d+)\) ([01]);", model)
    if len(periods) != 1 or len(transitions) != 2*len(PINS):
        raise ValueError("unexpected phase generator")
    period = int(periods[0][not service])
    edges = {(pin, value): int(slow if service else fast)
             for pin, slow, fast, value in transitions}
    return period, {pin: (edges[pin, "1"], edges[pin, "0"]) for pin in PINS}


def check_windows(period, phases):
    """Report edge distances, excluding distribution and cell delays."""
    for pin, (start, stop) in phases.items():
        if not 0 < start < stop < period:
            raise ValueError(f"{pin} crosses PC edge")
    sequence = ["ack", "drop", "offer", "send", "return_word"]
    for a, b in zip(sequence, sequence[1:]):
        if phases[a][1] > phases[b][0]:
            raise ValueError(f"{a} still open during {b}")
    if not (phases["offer"][1] < phases["receive"][0] and
            phases["receive"][1] < phases["decide"][0] and
            phases["decide"][1] < phases["return_word"][0] and
            phases["send"][1] < phases["write_window"][0]):
        raise ValueError("invalid capture or RF order")
    if period >= 57*112:
        raise ValueError("first output already arrived at the next launch")
    print(f"{period} ps slot, {57*112 - period} ps leading-edge overlap")
    for tx, rx, delay in (("send", "receive", 57*112-period),
                          ("return_word", "write_window", 7*112)):
        start, end = phases[tx]
        before = phases[rx][0] - start - delay
        after = end + delay - phases[rx][1]
        if end-start != 1400 or min(before, after) <= 0:
            raise ValueError(f"{rx} outside data pulse or wrong launch width")
        print(f"  {rx} has {before} ps before opening and {after} ps after closing")
    return {tuple(pin for pin, (a, b) in phases.items() if a <= t < b)
            for t in {0, *(edge for pair in phases.values() for edge in pair)}}


def yosys(tmp, body):
    (tmp/"check.ys").write_text(body)
    subprocess.run(["yosys", "-q", "-s", "check.ys"], cwd=tmp, check=True)


def expose(tmp):
    """Replace each level-sensitive cell by its exact transparent mux.

    A closed latch reads an arbitrary held bit from an independent input.
    Keeping every Q observable prevents unused feedback from disappearing.
    """
    yosys(tmp, f"""
read_verilog -sv -lib "{ROOT/'formal/pc_only/graphs.sv'}"
read_verilog -sv -noautowire "{HERE/'core.sv'}"
hierarchy -check -top {TOP}
proc
flatten
opt
dffunmap
write_json core.json
""")
    data = json.loads((tmp/"core.json").read_bytes())
    core = data["modules"][TOP]
    nets = core["netnames"]
    first = 1 + max(b for net in nets.values() for b in net["bits"] if isinstance(b, int))
    held = {}
    counts = Counter()
    for cell in core["cells"].values():
        pins = cell["connections"]
        if cell["type"] == "$dff":
            if pins["CLK"] != nets["clk"]["bits"] or pins["Q"] != nets["pc"]["bits"]:
                raise ValueError("only PC may use clk")
            counts["pc"] += len(pins["Q"])
        if cell["type"] != "$dlatch":
            continue
        for q in pins["Q"]:
            held[q] = first + len(held)
        counts["local"] += len(pins["Q"])
        old = [held[q] for q in pins["Q"]]
        a, b = old, pins["D"]
        if not int(cell["parameters"].pop("EN_POLARITY"), 2):
            a, b = b, a
        cell["type"] = "$mux"
        cell["connections"] = {"A": a, "B": b, "S": pins["EN"], "Y": pins["Q"]}
        cell["port_directions"] = {"A": "input", "B": "input", "S": "input", "Y": "output"}
    if counts != {"pc": 30, "local": 1458} or len(held) != counts["local"]:
        raise ValueError(f"unexpected state {counts}")
    slots = [held[q] for q in nets["occupied"]["bits"] + nets["head"]["bits"]]
    core["ports"]["held_slots"] = {"direction": "input", "bits": slots}
    core["ports"]["held"] = {"direction": "input", "bits": [q for q in held.values() if q not in slots]}
    core["ports"]["observed"] = {"direction": "output", "bits": list(held)}
    (tmp/"transparent.json").write_text(json.dumps(data))


def check_phases(tmp, masks):
    expose(tmp)
    body = ["read_json transparent.json", f"hierarchy -top {TOP}", "design -save shell"]
    cases = 0
    for mask in sorted(masks):
        for reset in (0, 1):
            # During offer, occupancy and head are held. Split all eight values so
            # serial decode of a free slot cannot feed back into its tag.
            choices = range(8) if "offer" in mask and not reset else (None,)
            for state in choices:
                cases += 1
                body.extend(["design -load shell", f"cd {TOP}", "delete -input w:reset " +
                             " ".join(f"w:{p}" for p in PINS), f"connect -set reset {reset}"])
                body.extend(f"connect -set {p} {int(p in mask)}" for p in PINS)
                if state is not None:
                    body.extend(["delete -input w:held_slots", f"connect -set held_slots {state}"])
                body.extend(["opt_expr", "opt_clean", "check -assert -force-detailed-loop-check"])
    yosys(tmp, "\n".join(body))
    print(f"PASS {cases} transparent-mux checks, 30 PC flops and 1458 latch bits")


if __name__ == "__main__":
    model = (HERE/"model.sv").read_text()
    masks = set()
    for service in (False, True):
        masks.update(check_windows(*parse(model, service)))
    with tempfile.TemporaryDirectory() as scratch:
        check_phases(Path(scratch), masks)
