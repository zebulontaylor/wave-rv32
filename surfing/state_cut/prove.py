"""Check every persistent bit and prove an arbitrary CPU transition in Yosys."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def state(path):
    top = json.loads(path.read_bytes())["modules"]["rv32_state_cut"]
    ports = top["ports"]
    expected = {kind: set(ports[name]["bits"]) for kind, name in
                (("$sdff", "pc"), ("$sdffe", "regs"))}
    found = {"$sdff": set(), "$sdffe": set()}
    for cell in top["cells"].values():
        kind = cell["type"]
        if kind in {"$and", "$or", "$not", "$mux", "$logic_not", "$logic_and", "$shiftx", "$scopeinfo"}:
            continue
        if kind not in found:
            raise ValueError(f"unexpected cell {kind} inside feedback loop")
        pins = cell["connections"]
        if pins["CLK"] != ports["clk"]["bits"] or pins["SRST"] != ports["reset"]["bits"]:
            raise ValueError("wrong architectural clock or reset")
        if found[kind].intersection(pins["Q"]):
            raise ValueError("multiply driven state bit")
        found[kind].update(pins["Q"])
    if found != expected or len(found["$sdff"]) != 30 or len(found["$sdffe"]) != 992:
        raise ValueError("expected only the aligned PC and x1..x31")
    print("PASS 30 PC and 992 RF bits on one clock, no other persistent state")


def prove(out, ports):
    command = [sys.executable, "-B", HERE/"compile.py", "--out", out]
    if ports:
        command.append("--ports")
    subprocess.run(command, check=True)
    with tempfile.TemporaryDirectory() as temp:
        netlist = Path(temp)/"state.json"
        step = HERE/"step.sv"
        # The optional binary read ports share rv32_cut_read with the source.
        inputs = [HERE/"core.sv", out/"state_cut_graph.sv"]
        if ports:
            inputs.append(step)
        script = f"""hierarchy -check -top rv32_state_cut
proc
flatten
opt
check -assert
expose rv32_state_cut/w:pc rv32_state_cut/w:regs
write_json "{netlist}"
read_verilog -sv -noautowire "{HERE/'proof.sv'}" "{step}"
hierarchy -check -top rv32_cut_proof
proc
flatten
opt
techmap
opt
abc -g simple
opt
check -assert
sat -seq 2 -prove-skip 1 -prove ok 1 -verify -timeout 120
"""
        path = Path(temp)/"check.ys"
        path.write_text(script)
        subprocess.run(["yosys", "-q", "-f", "verilog -sv -noautowire", "-s", path,
                        *inputs], check=True)
        state(netlist)
        print("PASS arbitrary reset, fetch, memory, commit and complete next-state transition")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--ports", action="store_true")
    args = parser.parse_args()
    try:
        prove(args.out, args.ports)
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode)
    except (OSError, KeyError, ValueError) as error:
        parser.error(str(error))
