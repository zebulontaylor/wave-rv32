"""Compare one rv32_cut_step instruction with five edges of rv32_core."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STEP = HERE.parent / "step.sv"
LOGS = ROOT / "build/formal/state_cut/reference"


def yosys(tmp, name, script, expected=None):
    commands = tmp / f"{name}.ys"
    commands.write_text(script)
    LOGS.mkdir(parents=True, exist_ok=True)
    log = LOGS / f"{name}.log"
    with log.open("w") as out:
        result = subprocess.run(["yosys", "-s", commands], cwd=ROOT,
                                stdout=out, stderr=subprocess.STDOUT)
    text = log.read_text()
    if result.returncode or "Resizing cell port" in text or (expected and text.count(expected) != 1):
        raise SystemExit(f"{name} failed, see {log}")


def transition(tmp):
    """Expose Q and D in the same order, including synchronous reset and enables."""
    path = tmp / "cpu.json"
    yosys(tmp, "extract", f"""
read_verilog -sv -noautowire rtl/sll.sv rtl/rv32_core.sv
hierarchy -check -top rv32_core
proc
flatten
opt
memory -nordff
opt_clean
dffunmap
check -assert
select -assert-none rv32_core/t:$*ff* rv32_core/t:$dff %d
write_json "{path}"
""")
    data = json.loads(path.read_bytes())
    module = data["modules"]["rv32_core"]
    ports, nets = module["ports"], module["netnames"]

    def bits(name):
        return nets[name]["bits"]

    def port(name, direction, signals):
        if name in ports or name in nets:
            raise ValueError(f"port collision for {name}")
        ports[name] = {"direction": direction, "bits": signals}

    trans = {}
    for name, cell in list(module["cells"].items()):
        pins = cell["connections"]
        if cell["type"] != "$dff":
            if not cell["type"].startswith("$") or any(bits("clk")[0] in p for p in pins.values()):
                raise ValueError(f"unexpected cell or clock use at {name}")
            continue
        if pins["CLK"] != bits("clk") or int(cell["parameters"]["CLK_POLARITY"], 2) != 1:
            raise ValueError(f"{name} is not a rising-edge clk flop")
        for q, d in zip(pins["Q"], pins["D"], strict=True):
            if not isinstance(q, int) or q in trans or d == bits("clk")[0]:
                raise ValueError(f"unexpected state bit at {name}")
            trans[q] = d
        del module["cells"][name]

    prefix = bits("pc") + sum((bits(f"regs[{i}]") for i in range(32)), [])
    order = prefix + sorted(trans.keys() - set(prefix))
    if len(prefix) != 1056 or set(order) != set(trans) or len(order) != len(trans):
        raise ValueError("state must include the complete PC and register file exactly once")
    port("before_state", "input", order)
    port("after_state", "output", [trans[q] for q in order])
    port("id_valid", "output", bits("id")[-1:])
    port("ex_valid", "output", bits("ex")[-1:])
    port("operand_a", "output", bits("a"))
    port("operand_b", "output", bits("b"))
    (tmp / "transition.json").write_text(json.dumps(data))
    print(f"PASS extracted {len(order)} rising-edge state bits", flush=True)
    return len(order)


def check(tmp, width, mutant=False):
    source = STEP
    name = "equivalence"
    args = "-verify -prove ok 1"
    answer = "no model found: SUCCESS!"
    if mutant:
        source = tmp / "wrong_jalr.sv"
        original = STEP.read_text()
        old = "(!jalr && sum[0])"
        if original.count(old) != 1:
            raise ValueError("expected one JALR target mask")
        source.write_text(original.replace(old, "sum[0]"))
        name = "wrong-jalr"
        args = "-falsify -prove wb_ok 1 -set pc 0 -set regs 0 -set instruction 32'h001000e7"
        answer = "model found: FAIL!"
    yosys(tmp, name, f"""
read_json "{tmp/'transition.json'}"
check -assert
read_verilog -DSTATE_BITS={width} -sv -noautowire "{source}" "{HERE/'monitor.sv'}"
hierarchy -check -top monitor
proc
flatten
opt
check -assert
sat {args} -timeout 120 -show-outputs -show instruction -show pc -show responses
""", answer)
    print("PASS detected missing JALR bit-zero mask" if mutant else
          "PASS reset, operands, fetch, redirect, memory, commit and full register file", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutations", action="store_true", help="also check a faulty JALR decoder")
    options = parser.parse_args()
    print(subprocess.check_output(["yosys", "-V"], text=True).strip())
    files = [ROOT / "rtl/sll.sv", ROOT / "rtl/rv32_core.sv", STEP, HERE / "monitor.sv", Path(__file__).resolve()]
    hashes = {path: sha256(path.read_bytes()).hexdigest() for path in files}
    for path, digest in hashes.items():
        print(digest, path.relative_to(ROOT), flush=True)
    with tempfile.TemporaryDirectory() as scratch:
        tmp = Path(scratch)
        width = transition(tmp)
        check(tmp, width)
        if options.mutations:
            check(tmp, width, mutant=True)
    for path, digest in hashes.items():
        if digest != sha256(path.read_bytes()).hexdigest():
            raise SystemExit(f"{path} changed during proof")
