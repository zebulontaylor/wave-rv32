"""Check the target pipeline against branch and jump semantics with one-step induction."""

import argparse
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "rtl/rv32_surf_control.sv"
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
)


def run(tmp, label, checks, source=SOURCE):
    rf = [f".\\regs[{i}] (regs[{32*i} +: 32])" for i in range(32)]
    (tmp / "regfile.svh").write_text(",\n        ".join(rf) + "\n")
    signals = ("id ex issued tags* a rs2_data wait_a wait_b issue kill ctrl_tags ctrl_held "
               "ctrl_saved redirect_pending wait_jalr src_?.match_q src_?.snapshot")
    top = "rv32_surf_control"
    expose = " ".join(f"{top}/w:{signal}" for signal in signals.split())
    script = f"""
read_verilog -sv -lib rtl/rv32_surf_exec.sv surfing/control/rv32_surf_target.sv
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
expose -evert {top}/c:control {top}/c:arithmetic
expose {top}/w:regs*
check -assert
read_verilog -I{tmp} -sv -noautowire formal/control/monitor.sv
hierarchy -check -top monitor
proc
flatten
opt
check -assert
"""
    ys = tmp / "proof.ys"
    ys.write_text(script + "\n".join(checks) + "\n")
    log = ROOT / "build" / "formal" / "control" / f"{label}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w") as out:
        job = subprocess.run(["yosys", "-s", ys], cwd=ROOT, stdout=out, stderr=subprocess.STDOUT)
    text = log.read_text()
    mutant = source != SOURCE
    message = "model found: FAIL!" if mutant else "no model found: SUCCESS!"
    if job.returncode or text.count(message) != len(checks) or "Resizing cell port" in text:
        raise SystemExit(f"{label} failed, see {log}")
    result = f"detected {label}" if mutant else f"{label} {len(checks)} checks"
    print(f"PASS {result}", flush=True)


def mutations(tmp):
    """Check failures from reset, with the first instruction fetched on SAT step 2."""
    source = SOURCE.read_text()
    mutant = tmp / SOURCE.name

    def detect(name, old, new, words, goal, step, response=None):
        if source.count(old) != 1:
            raise ValueError(f"expected one mutation site for {name}")
        mutant.write_text(source.replace(old, new))
        inputs = ("-set reset 0 -set-at 1 reset 1 -set imem_rdata 0 "
                  "-set rx_valid 0 -set rx_result 0 -set dmem_rdata 0")
        for t, word in enumerate(words, 2):
            inputs += f" -set-at {t} imem_rdata 32'h{word}"
        if response:
            inputs += f" -set-at {response} rx_valid 1"
        if goal == "dmem_write":
            expose, expected = "expose monitor/w:dmem_write\n", 0
        else:
            expose, expected = "", 1
        check = (f"{expose}delete -output monitor/o:* monitor/o:{goal} %d\nopt_clean\n"
                 f"sat -falsify -timeout 90 -seq {step} -prove-skip {step-1} "
                 f"{inputs} -prove {goal} {expected} -show-inputs -show-outputs")
        if goal == "advance":
            check += " -show pc,next_pc"
        run(tmp, name, [check], mutant)

    # LW returns zero. BEQ waits in EX through the candidate return.
    detect("lost-hold", "ctrl_held <= 1;", "ctrl_held <= 0;",
           ["00002083", "00008663", "00002023"], "resolve", 8, response=6)
    # BNE falls through to BEQ. Both targets launch before either returns.
    detect("lost-second", "{ctrl_tags[0], ctrl_launch}", "{ctrl_tags[0], ctrl_launch && !ctrl_tags[0]}",
           ["00001463", "00000863"], "advance", 7)
    # XORI sets x1 to 13. JALR must select 12 over the younger branch PC.
    detect("wrong-base", "ctrl_jalr ? a : id.pc", "id.pc",
           ["00d04093", "00008067", "00000863", "00002023"], "advance", 8)
    # JALR with a target of 2 must fault and preserve the next instruction.
    detect("bad-alignment", "if (taken && low_target != 0) issued.fault = 1;", "",
           ["00200067", "0080006f"], "resolve", 4)
    # The taken BEQ must squash SW. With the kill removed, require an
    # actual write request on the memory port.
    detect("escaped-store", "if (kill || redirect_pending)", "if (redirect_pending)",
           ["00000463", "00002023"], "dmem_write", 7, response=7)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutations", action="store_true", help="also challenge five faulty variants")
    args = parser.parse_args()
    print(subprocess.check_output(["yosys", "-V"], text=True).strip())
    files = ("rtl/rv32_surf_control.sv", "rtl/rv32_surf_exec.sv",
             "surfing/control/rv32_surf_target.sv", "formal/control/monitor.sv", "formal/control/prove.py")
    hashes = {path: sha256((ROOT / path).read_bytes()).hexdigest() for path in files}
    for path, digest in hashes.items():
        print(digest, path, flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), "control", CHECKS)
        if args.mutations:
            mutations(Path(tmp))
    for path, digest in hashes.items():
        if digest != sha256((ROOT / path).read_bytes()).hexdigest():
            raise SystemExit(f"{path} changed during the proof")
