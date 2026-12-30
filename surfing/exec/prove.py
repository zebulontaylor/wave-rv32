"""Prove the generated executor against independent modular arithmetic with Yosys."""

import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def prove(latency, directory):
    if latency < 1:
        raise ValueError("LATENCY must be positive")
    # Check reset startup, then a whole request window from arbitrary
    # state. Even unrelated initial states of the two models must agree
    # once every position in this feed-forward pipeline has been filled.
    steps = latency + 4
    script = (f"chparam -set LATENCY {latency} rv32_surf_exec_miter; "
              "hierarchy -check -top rv32_surf_exec_miter; proc; flatten; "
              "techmap; opt; abc -g simple; opt; check -assert; "
              f"sat -seq {steps} -set-at 1 reset 1 -prove-skip 1 -prove ok 1 -verify -timeout 60; "
              f"sat -seq {latency+2} -prove-skip {latency+1} -prove ok 1 -verify -timeout 60")
    subprocess.run(["yosys", "-q", "-f", "verilog -sv -noautowire", "-p", script,
                    directory / "rv32_surf_graph.sv", HERE.parents[1] / "rtl/rv32_surf_exec.sv",
                    HERE / "properties.sv"], check=True)
    print(f"PASS rv32_surf_exec LATENCY={latency}, reset and arbitrary-state windows", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execution", type=Path, help="prove a separately selected graph")
    parser.add_argument("latency", type=int, nargs="*", default=[1, 2, 3, 5])
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as scratch:
        directory = Path(scratch) if args.execution else HERE
        flags = (["--execution", args.execution, "--out", directory] if args.execution
                 else ["--check", "--prove"])
        subprocess.run([sys.executable, "-B", HERE / "generate.py", *flags], check=True)
        for latency in args.latency:
            prove(latency, directory)
