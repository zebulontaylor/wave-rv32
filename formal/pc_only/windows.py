"""Expose the RTL state equations at each controller window and check them in Yosys."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STEP = ROOT / "surfing/state_cut/step.sv"


def yosys(logs, tmp, name, script, expected=None):
    commands = tmp / f"{name}.ys"
    commands.write_text(script)
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / f"{name}.log"
    with log.open("w") as out:
        result = subprocess.run(["yosys", "-s", commands], cwd=ROOT,
                                stdout=out, stderr=subprocess.STDOUT)
    text = log.read_text()
    if result.returncode or "Resizing cell port" in text or (expected and text.count(expected) != 1):
        raise SystemExit(f"{name} failed, see {log}")


def extract(logs, tmp, source, label, top):
    path = tmp / "cpu.json"
    yosys(logs, tmp, f"{label}-extract", f"""
read_verilog -sv -lib "{HERE/'graphs.sv'}"
read_verilog -sv -noautowire "{source}"
hierarchy -check -top {top}
proc
flatten
opt
memory -nordff
opt_clean
dffunmap
write_json "{path}"
""")
    data = json.loads(path.read_bytes())
    module = data["modules"][top]
    data["modules"] = {top: module}
    return data, module


def transition(logs, tmp, source, label, top, words, width):
    """Cut the latch feedback at Q and expose D and its enable separately."""
    data, module = extract(logs, tmp, source, label, top)
    ports, nets = module["ports"], module["netnames"]

    def bits(name):
        return nets[name]["bits"]

    def port(name, direction, signals):
        if name in ports or name in nets:
            raise ValueError(f"port collision for {name}")
        ports[name] = {"direction": direction, "bits": signals}

    trans, clocked, graphs = {}, set(), set()
    for name, cell in list(module["cells"].items()):
        pins = cell["connections"]
        kind = cell["type"]
        if kind == "$dff":
            if pins["CLK"] != bits("clk") or int(cell["parameters"]["CLK_POLARITY"], 2) != 1:
                raise ValueError(f"unexpected clock at {name}")
            clocked.update(pins["Q"])
            enable, polarity = "0", 1
        elif kind == "$dlatch":
            enable, = pins["EN"]
            polarity = int(cell["parameters"]["EN_POLARITY"], 2)
        elif kind in ("rv32_pc_primary", "rv32_pc_return"):
            if kind in graphs or any(bits("clk")[0] in p for p in pins.values()):
                raise ValueError(f"duplicate or globally clocked graph {kind}")
            graphs.add(kind)
            prefix = "primary" if kind == "rv32_pc_primary" else "wb"
            for pin, signals in pins.items():
                direction = "input" if pin in ("one", "zero") else "output"
                port(f"{prefix}_port_{pin}", direction, signals)
            del module["cells"][name]
            continue
        else:
            if not kind.startswith("$") or any(s in kind for s in ("ff", "latch", "mem", "sr")):
                raise ValueError(f"unexpected cell {kind} at {name}")
            if any(bits("clk")[0] in p for p in pins.values()):
                raise ValueError(f"global clock used as data at {name}")
            continue
        for q, d in zip(pins["Q"], pins["D"], strict=True):
            if not isinstance(q, int) or q in trans or bits("clk")[0] in (enable, d):
                raise ValueError(f"unexpected state or clock use at {name}")
            trans[q] = (d, enable, polarity)
        del module["cells"][name]

    if graphs != {"rv32_pc_primary", "rv32_pc_return"}:
        raise ValueError("expected both graphs")
    if clocked != set(bits("pc")) or len(clocked) != 30:
        raise ValueError("only the 30 PC bits may use the global clock")
    if len(bits("regs")) != 992:
        raise ValueError("expected 31 writable 32-bit registers")
    order = sum((bits(name) for name in words), [])
    if set(order) != set(trans) or len(order) != len(trans) or len(order) != width:
        raise ValueError("unexpected state layout")
    port("phase_q", "input", order)
    port("phase_d", "output", [trans[q][0] for q in order])

    # Group identical enables so the RF transition has one mux per latch word.
    enables, transitions = [], []
    i = 0
    while i < len(order):
        gate = trans[order[i]][1:]
        j = i + 1
        while j < len(order) and trans[order[j]][1:] == gate and j != 30:
            j += 1
        enable, polarity = gate
        if i == 0:
            test = "rising"
        else:
            test = ("" if polarity else "!") + f"phase_en[{len(enables)}]"
            enables.append(enable)
        group = f"[{i} +: {j-i}]"
        transitions.append(f"assign following{group} = {test} ? phase_d{group} : phase_q{group};")
        if i < 1022 and j > 30:
            if (i - 30) % 32 or j - i != 32:
                raise ValueError("expected one latch gate per register")
            transitions.append(f"assign rf_open[{(i-30)//32}] = {test};")
        i = j
    port("phase_en", "output", enables)
    (tmp / "phase.svh").write_text(f"wire [{len(enables)-1}:0] phase_en;\n" +
                                   "\n".join(transitions) + "\n")
    (tmp / "phase.json").write_text(json.dumps(data))
    print(f"PASS {label} 30 global PC flops and {len(order)-30} local latch bits", flush=True)


class Controller:
    """Run one controller against its own slot invariant and shared phase model."""

    def __init__(self, folder, words, width, signals):
        self.folder = folder
        self.core = ROOT / "surfing" / folder.name / "core.sv"
        self.logs = ROOT / "build/formal" / folder.name
        self.top = f"rv32_{folder.name}_core"
        self.words = words
        self.width = width
        self.signals = signals
        self.board = folder.name == "pc_board"

    def check(self, tmp, name, label, challenge=None):
        show = dict(settle="reset,window_id", rules="word", slot=self.signals)[name]
        args = challenge or "-verify -prove ok 1"
        defines = f"-DSTATE_WIDTH={self.width}" + (" -DPC_BOARD" if self.board else "")
        rules = f'"{self.folder/"rules.sv"}"' if self.board else ""
        expected = "model found: FAIL!" if challenge else "no model found: SUCCESS!"
        yosys(self.logs, tmp, f"{label}-{name}", f"""
read_json "{tmp/'phase.json'}"
check -assert
read_verilog -sv -noautowire -I{tmp} {defines} "{HERE/'phase.sv'}" "{HERE/'settle.sv'}" "{STEP}" {rules} "{self.folder/'slot.sv'}"
hierarchy -check -top {name}
proc
flatten
opt
check -assert
sat {args} -timeout 120 -show-outputs -show {show}
""", expected)
        result = f"detected {label}" if challenge else name
        print(f"PASS {result}", flush=True)

    def detect(self, tmp, label, old, new, goal, inputs):
        source = self.core.read_text()
        mutant = tmp / "faulty.sv"
        if source.count(old) != 1:
            raise ValueError(f"expected one mutation site for {label}")
        mutant.write_text(source.replace(old, new))
        transition(self.logs, tmp, mutant, label, self.top, self.words, self.width)
        self.check(tmp, "slot", label, f"-falsify -prove {goal} 1 {inputs}")

    def run(self, mutations):
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--mutations", action="store_true", help="also challenge faulty controllers")
        args = parser.parse_args()
        print(subprocess.check_output(["yosys", "-V"], text=True).strip())
        files = [self.core, STEP, HERE / "graphs.sv", HERE / "phase.sv", HERE / "settle.sv",
                 HERE / "windows.py", self.folder / "slot.sv", self.folder / "prove.py"]
        if self.board:
            files.append(self.folder / "rules.sv")
        hashes = {path: sha256(path.read_bytes()).hexdigest() for path in files}
        for path, digest in hashes.items():
            print(digest, path.relative_to(ROOT), flush=True)
        with tempfile.TemporaryDirectory() as scratch:
            tmp = Path(scratch)
            transition(self.logs, tmp, self.core, "core", self.top, self.words, self.width)
            if self.board:
                self.check(tmp, "rules", "core")
            self.check(tmp, "settle", "core")
            self.check(tmp, "slot", "core")
            if args.mutations:
                mutations(self, tmp)
        for path, digest in hashes.items():
            if digest != sha256(path.read_bytes()).hexdigest():
                raise SystemExit(f"{path} changed during proof")
