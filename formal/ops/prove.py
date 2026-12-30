"""Check the three-graph execution, forwarding and control paths with one-step induction."""

import argparse
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
CORES = ("ops", "fast")
SAT = "sat -verify -timeout 90 -show-inputs -show-outputs"
STEP = (f"{SAT} -seq 2 -set-at 1 invariant 1 -set-at 1 resolve 1 "
        "-set-at 1 request 1 -set-at 1 dispatch 1 -prove-skip 1")
CHECKS = (
    f"{SAT} -seq 1 -set reset 1 -prove quiet 1",
    f"{SAT} -seq 2 -set-at 1 reset 1 -prove-skip 1 -prove invariant 1 -prove advance 1",
    f"{SAT} -seq 1 -set invariant 1 -prove dispatch 1",
    f"{SAT} -seq 1 -set invariant 1 -prove resolve 1",
    f"{SAT} -seq 1 -set invariant 1 -set resolve 1 -prove request 1",
    f"{STEP} -prove advance 1",
    f"{STEP} -prove encoding 1",
    f"{STEP} -prove tracks 1",
    f"{STEP} -prove pending 1",
    f"{STEP} -prove reads 1",
    f"{STEP} -prove lane_tags 1",
    f"{STEP} -prove branches 1",
)


def run(tmp, variant, checks, label=None, mutant=None):
    top = f"rv32_surf_{variant}"
    source = mutant or ROOT / f"rtl/{top}.sv"
    label = f"{variant}-{label}" if label else variant
    flags = "-DFAST" if variant == "fast" else ""
    rf = [f".\\regs[{i}] (regs[{32*i} +: 32])" for i in range(32)]
    (tmp / "regfile.svh").write_text(",\n        ".join(rf) + "\n")
    signals = ("id ex issued tags* a rs2_data wait_a wait_b issue kill ctrl_tags ctrl_held "
               "ctrl_saved redirect_pending wait_jalr src_?.match_q src_?.snapshot")
    expose = " ".join(f"{top}/w:{signal}" for signal in signals.split())
    script = f"""
read_verilog -sv -lib rtl/rv32_surf_exec.sv surfing/control/rv32_surf_target.sv timing/control/boundary.sv
read_verilog -sv -noautowire "{source}"
hierarchy -check -top {top}
proc
flatten
expose {expose}
opt
memory -nordff
opt_clean
select -assert-count 1 {top}/c:control {top}/t:rv32_surf_target %i
select -assert-count 1 {top}/c:arithmetic {top}/t:rv32_surf_exec %i {top}/r:LATENCY=1 %i
select -assert-count 1 {top}/c:operations {top}/t:rv32_surf_logic_exec %i {top}/r:LATENCY=1 %i
expose -evert {top}/c:control {top}/c:arithmetic {top}/c:operations
expose {top}/w:regs*
check -assert
read_verilog -I{tmp} -sv -noautowire {flags} surfing/ops/reference.sv formal/ops/monitor.sv
hierarchy -check -top monitor
proc
flatten
opt
check -assert
"""
    ys = tmp / "proof.ys"
    ys.write_text(script + "\n".join(checks) + "\n")
    log = ROOT / "build" / "formal" / "ops" / f"{label}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w") as out:
        job = subprocess.run(["yosys", "-s", ys], cwd=ROOT, stdout=out, stderr=subprocess.STDOUT)
    text = log.read_text()
    message = "model found: FAIL!" if mutant else "no model found: SUCCESS!"
    if job.returncode or text.count(message) != len(checks) or "Resizing cell port" in text:
        raise SystemExit(f"{label} failed, see {log}")
    result = f"detected {label}" if mutant else f"{label} {len(checks)} checks"
    print(f"PASS {result}", flush=True)


def mutations(tmp, variant):
    """Drive short reset-started traces into temporary controller copies."""
    source = (ROOT / f"rtl/rv32_surf_{variant}.sv").read_text()
    mutant = tmp / f"rv32_surf_{variant}.sv"

    def detect(name, old, new, words, goal, step):
        if source.count(old) != 1:
            raise ValueError(f"expected one mutation site for {name}")
        mutant.write_text(source.replace(old, new))
        inputs = "-set reset 0 -set-at 1 reset 1 -set imem_rdata 0 -set dmem_rdata 0"
        for t, word in enumerate(words, 2):
            inputs += f" -set-at {t} imem_rdata 32'h{word}"
        if goal in ("dmem_write", "dmem_read"):
            expose, expected = f"expose monitor/w:{goal}\n", 0
        else:
            expose, expected = "", 1
        check = (f"{expose}delete -output monitor/o:* monitor/o:{goal} %d\nopt_clean\n"
                 f"sat -falsify -timeout 90 -seq {step} -prove-skip {step-1} "
                 f"{inputs} -prove {goal} {expected} -show-inputs -show-outputs")
        if name == "shadow":
            check += " -show dmem_write,dmem_wdata,store_data"
        run(tmp, variant, [check], name, mutant)

    if variant == "ops":
        # A true BEQ must suppress SW through the decision edge.
        detect("escaped-store", "branch_issue || branch_early", "branch_issue",
               ["00000463", "00002023"], "dmem_write", 8)
        # BNE falls through. Holding ID on the decision edge costs a cycle.
        detect("late-release", "branch_issue || branch_early", "branch_issue || branch_wait",
               ["00001463", "00504093"], "advance", 7)
        # The result sent to ADD must be the 5 from XORI.
        detect("wrong-lane", "mem.use_logic ? logic_result : surf_result", "surf_result",
               ["00504093", "00108133"], "dispatch", 6)
    else:
        # A faulty LW must reveal the earlier x1 = 5 to SW.
        detect("shadow", "!mem.fault && result_valid", "result_valid",
               ["00504093", "00202083", "00102023"], "advance", 8)
        # Computing x1 + 1 with x1 = 1 produces an unaligned address of 2.
        detect("bad-address", "a[1:0] != 2'b0 - ex.imm[1:0]", "a[1:0] != ex.imm[1:0]",
               ["00104093", "0010a103"], "dmem_read", 8)
        # Taken BEQ to PC + 2 must fault and release the next instruction.
        detect("bad-branch", "if (branch) issued.fault = low_target != 0;",
               "if (branch) issued.fault = 0;", ["00000163", "00504093"], "resolve", 6)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutations", action="store_true", help="also challenge three faulty variants per core")
    parser.add_argument("--core", choices=CORES, help="check only this controller")
    args = parser.parse_args()
    cores = (args.core,) if args.core else CORES
    print(subprocess.check_output(["yosys", "-V"], text=True).strip())
    files = [f"rtl/rv32_surf_{core}.sv" for core in cores]
    files += ["rtl/rv32_surf_exec.sv", "surfing/control/rv32_surf_target.sv",
              "timing/control/boundary.sv", "surfing/ops/reference.sv",
              "formal/ops/monitor.sv", "formal/ops/prove.py"]
    hashes = {path: sha256((ROOT / path).read_bytes()).hexdigest() for path in files}
    for path, digest in hashes.items():
        print(digest, path, flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        for core in cores:
            run(Path(tmp), core, CHECKS)
            if args.mutations:
                mutations(Path(tmp), core)
    for path, digest in hashes.items():
        if digest != sha256((ROOT / path).read_bytes()).hexdigest():
            raise SystemExit(f"{path} changed during the proof")
