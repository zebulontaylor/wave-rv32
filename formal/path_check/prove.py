"""Check the TT timing paths in the mapped three-graph controller."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
MAP_SHA256 = "b152da6876331640982170af0d76cc8173a3174c9527732d2c7aca6644a06fab"
LIB_SHA256 = "92eb4e93a3d4c2563018ac81cdec2f02fdeaced9b39337ed5c141fa63e0ad8f8"


def check_hash(path, expected):
    if sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit(f"{path} changed. Check the cell names and pin functions in probes.svh.")


def prove(mapped, lib, work):
    # Verilog observers access the original mapped nets, including the
    # outputs of reconvergent gates which Yosys can otherwise optimize away.
    body, end, tail = mapped.read_text().rpartition("endmodule")
    if not end or tail.strip():
        raise SystemExit(f"Missing final endmodule in {mapped}")
    (work / "observed.sv").write_text(body + (HERE / "probes.svh").read_text() + end + "\n")
    script = f"""
read_liberty -ignore_miss_func "{lib.resolve()}"
read_verilog -noautowire -sv observed.sv
hierarchy -check -top rv32_surf_core
proc
expose w:invariant w:branch_blocked w:address_blocked w:store_open w:store_path \\
       w:tx_next w:bypass_nand w:load_path w:load_open
flatten
opt -fast
opt_clean -purge
check -assert
sat -seq 2 -set-at 1 reset 1 -prove-skip 1 -prove invariant 1 -verify
sat -seq 2 -set-at 1 invariant 1 -prove-skip 1 -prove invariant 1 -verify
sat -seq 1 -set invariant 1 -prove branch_blocked 1 -prove address_blocked 1 -verify

read_verilog -noautowire -sv "{HERE / 'programs.sv'}"
hierarchy -check -top programs
proc
flatten
opt -fast
opt_clean
check -assert
sat -seq 10 -set reset 0 -set-at 1 reset 1 -prove-skip 9 -prove checked 1 -verify \\
    -show cycle,store_test,fault,pair,load_open,load_path,pc,insn,addr,read,write \\
    -show wdata,store_path,store_open,stall,ok,tx_next,ctrl_tx,bypass_nand,commit_fault
"""
    (work / "paths.ys").write_text(script)
    result = subprocess.run(["yosys", "-s", "paths.ys"], cwd=work,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if result.returncode or result.stdout.count("no model found: SUCCESS!") != 4:
        print(result.stdout)
        raise SystemExit(result.returncode or 1)
    print("PASS tag invariant after reset and on every subsequent edge")
    print("PASS blocked branch and address arcs at settled logic values")
    print("PASS store path transitions and both LW/JALR launch schedules", flush=True)


def report(build, lib, work):
    # The normal STA script writes reports to its working directory.
    # Keep those reruns separate from the map under test.
    for name in ("mapped.v", "groups.tcl"):
        (work / name).symlink_to((build / name).resolve())
    sta = work / "sta"
    sta.mkdir()
    settings = json.loads((build / "summary.json").read_text())["settings"]
    env = dict(os.environ, TOP="rv32_surf_core", LIB=str(lib.resolve()),
               DRIVE="1", CONVENTIONAL="0", OPS="1")
    env.update({key.upper(): str(value) for key, value in settings.items()})
    paths = HERE.parents[1] / "timing/control/paths.tcl"
    (sta / "load.tcl").write_text(f"""
source "{paths}"
report_checks -from [get_pins _16266_/CLK] -rise_through [get_pins _16266_/Q] \\
    -through [get_pins _8657_/Y] -rise_to [get_pins _16396_/D] \\
    -path_delay max -format full_clock_expanded -digits 6
""")
    subprocess.run(["sta", "-threads", "1", "-no_init", "-exit", "load.tcl"],
                   cwd=sta, env=env, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path, help="output directory of timing/control/map.py --ops")
    parser.add_argument("--report", action="store_true",
                        help="also show the rising load-to-target path in OpenSTA")
    args = parser.parse_args()
    if not os.getenv("SKY130HD"):
        parser.error("Set SKY130HD to the directory containing the SKY130 HD Liberty files.")
    mapped = args.build / "mapped.v"
    lib = Path(os.environ["SKY130HD"]) / "sky130_fd_sc_hd__tt_025C_1v80.lib"
    check_hash(mapped, MAP_SHA256)
    check_hash(lib, LIB_SHA256)
    with tempfile.TemporaryDirectory() as tmp:
        prove(mapped, lib, Path(tmp))
        if args.report:
            report(args.build, lib, Path(tmp))
