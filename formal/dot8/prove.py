"""Prove the one-cycle DOT8 controller with Yosys SAT."""

import argparse
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
DOT = "rv32_surf_dot8"
BASE = "rv32_surf_retimed"
SOURCE = ROOT / "rtl/rv32_surf_dot8.sv"
SAT = "sat -verify -show-inputs -show-outputs -timeout 90"
STEP = f"{SAT} -seq 2 -set-at 1 invariant 1 -prove-skip 1"
CHECKS = (
    f"{SAT} -seq 1 -set reset 1 -prove quiet 1",
    f"{SAT} -seq 2 -set-at 1 reset 1 -prove-skip 1 -prove invariant 1 -prove wb_ok 1",
    f"{SAT} -seq 1 -set invariant 1 -prove forwarding 1 -prove memory_ok 1",
    f"{SAT} -seq 1 -set invariant 1 -prove launches 1",
    f"{SAT} -seq 2 -prove-skip 1 -prove order 1 -prove rf_ok 1",
    f"{STEP} -prove wb_ok 1",
    f"{STEP} -prove encoding 1 -prove tags_ok 1",
    f"{STEP} -prove matches 1 -prove snapshots 1",
)
WORD = (f"{SAT} -seq 4 -prove-skip 3 -prove exact 1",)
SCALAR = (
    f"{SAT} -seq 2 -set-at 1 reset 1 -prove-skip 1 -prove same 1",
    f"{SAT} -seq 1 -set same 1 -prove ports 1",
    f"{SAT} -seq 2 -set-at 1 same 1 -set-at 1 ports 1 -set-at 1 ordinary 1 "
    "-prove-skip 1 -prove same 1",
)


def prepare(top, source):
    """Map the register file without duplicating read address registers."""
    extra = ""
    if top == DOT:
        extra = "read_verilog -sv -lib surfing/dot8/rv32_surf_dot_exec.sv"
    dot = f"{top}/c:dot" if top == DOT else ""
    verify_dot = f"select -assert-count 1 {dot} {top}/t:rv32_surf_dot_exec %i" if dot else ""
    params = "" if top == DOT else f"chparam -set LATENCY 1 {top}"
    internal = ("id ex tags* src_?.match_q src_?.snapshot issue a rs2_data wait_a wait_b"
                + (" dot_tag" if top == DOT else ""))
    signals = " ".join(f"{top}/w:{signal}" for signal in internal.split())
    return f"""
read_verilog -sv -lib -noautowire rtl/rv32_surf_exec.sv
{extra}
read_verilog -sv -noautowire "{source}"
{params}
hierarchy -check -top {top}
rename -top {top}
proc
flatten
expose {signals}
opt
memory -nordff
opt_clean
select -assert-count 1 {top}/c:arithmetic {top}/t:rv32_surf_exec %i {top}/r:LATENCY=1 %i
{verify_dot}
expose -evert {top}/c:arithmetic {dot}
expose {top}/w:regs*
check -assert
design -stash {top}
"""


def bind(top, net):
    """Bind the flattened register words and executor ports to the monitor."""
    ports = [".clk", ".reset", ".imem_rdata", ".dmem_rdata"]

    def port(pin, signal):
        if "." in pin or "[" in pin:
            pin = "\\" + pin + " "
        ports.append(f".{pin}({signal})")

    for name in "imem_addr id ex src_a.match_q src_a.snapshot src_b.match_q src_b.snapshot".split():
        port(name, f"{net}.state.{name.replace('.', '_')}")
    for name in "valid pc insn fault rd data".split():
        port("commit_" + name, f"{net}.state.wb.{name}")
    for i in range(32):
        port(f"regs[{i}]", f"{net}.state.regs[{32*i} +: 32]")
    port("tags[0]", f"{net}.state.young")
    port("tags[1]", f"{net}.state.mem")
    for name in "dmem_read dmem_write dmem_addr dmem_wdata issue stall redirect wait_a wait_b a rs2_data".split():
        port(name, f"{net}.io.{name}")
    for name in "clk reset launch a b sub".split():
        port("arithmetic." + name, f"{net}.io.tx.{name}")
    port("arithmetic.result", "rx_result")
    port("arithmetic.valid", "rx_valid")
    if top == DOT:
        port("dot_tag", "dot_tag")
        for name in "clk reset launch a b".split():
            port("dot." + name, "dot_" + name)
        for name in "valid lo hi".split():
            port("dot." + name, "dot_" + name)
    return f"    {top} {net}_core (\n        " + ",\n        ".join(ports) + "\n    );\n"


def run(tmp, label, checks, source=SOURCE):
    cores = [(DOT, "dut", source)]
    option = ""
    if label == "scalar":
        cores.append((BASE, "base", ROOT / f"rtl/{BASE}.sv"))
        option = "-DSCALAR"
    if label == "word":
        option = "-DWORD ../wave-array/rtl/dot4.sv"
    (tmp / "bindings.svh").write_text("".join(bind(t, n) for t, n, _ in cores))
    script = "".join(prepare(t, s) for t, _, s in cores)
    script += "".join(f"design -copy-from {top} {top}\n" for top, _, _ in cores)
    script += f"""
read_verilog -I{tmp} -Iformal/dot8 -sv -noautowire {option} formal/dot8/controller.sv
hierarchy -check -top controller
proc
flatten
opt
check -assert
"""
    path = tmp / "proof.ys"
    path.write_text(script + "\n".join(checks) + "\n")
    log = ROOT / "build" / "formal" / "dot8" / f"{label}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w") as out:
        job = subprocess.run(["yosys", "-s", path], cwd=ROOT, stdout=out, stderr=subprocess.STDOUT)
    text = log.read_text()
    mutant = source != SOURCE
    message = "model found: FAIL!" if mutant else "no model found: SUCCESS!"
    if job.returncode or text.count(message) != len(checks) or "Resizing cell port" in text:
        raise SystemExit(f"{label} failed, see {log}")
    result = f"detected {label}" if mutant else f"{label} {len(checks)} checks"
    print(f"PASS {result}", flush=True)


def mutations(tmp):
    """Require a counterexample on the selected edge after reset."""
    source = SOURCE.read_text()
    mutant = tmp / SOURCE.name

    def detect(name, old, new, program, returns, goal, step):
        if source.count(old) != 1:
            raise ValueError(f"expected one mutation site for {name}")
        mutant.write_text(source.replace(old, new))
        inputs = ("-set reset 0 -set-at 1 reset 1 -set imem_rdata 0 -set dmem_rdata 0 "
                  "-set rx_valid 0 -set rx_result 0 -set dot_valid 0 -set dot_lo 0 -set dot_hi 0")
        for t, word in enumerate(program, 2):
            inputs += f" -set-at {t} imem_rdata 32'h{word}"
        for t, lo, hi in returns:
            inputs += f" -set-at {t} dot_valid 1 -set-at {t} dot_lo {lo} -set-at {t} dot_hi {hi}"
        check = (f"delete -output controller/o:* controller/o:{goal} %d\nopt_clean\n"
                 f"sat -falsify -timeout 90 -seq {step} -prove-skip {step-1} "
                 f"{inputs} -prove {goal} 1 -show-inputs -show-outputs")
        run(tmp, name, [check], mutant)

    # XORI sets x1 to 5. DOT8 x2,x1,x1 issues at SAT step 5.
    prefix = ["00504093", "0010810b"]
    detect("early-read", "!dot_tag[i] && ", "", prefix + ["001141b3"], [], "forwarding", 6)
    detect("lost-second", "{dot_tag[0], dot_launch}", "{dot_tag[0], dot_launch && !dot_tag[0]}",
           prefix + ["0010818b"], [(7, 25, 0), (8, 25, 0)], "wb_ok", 9)
    # A missing DOT8 x1,x1,x1 return must expose the older x1 to XOR immediately.
    detect("fault-shadow", " || (mem_dot && !dot_valid)", "",
           ["00504093", "0010808b", "0000c1b3"], [], "forwarding", 7)
    # Eight maximal products require the eleventh sum bit.
    detect("truncated", "{21'b0, dot_result}", "{22'b0, dot_result[9:0]}",
           ["fff04093", "0010810b"], [(7, 900, 900)], "wb_ok", 8)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutations", action="store_true", help="also challenge four faulty variants")
    args = parser.parse_args()
    print(subprocess.check_output(["yosys", "-V"], text=True).strip())
    files = ("rtl/rv32_surf_dot8.sv", "rtl/rv32_surf_retimed.sv", "rtl/rv32_surf_exec.sv",
             "surfing/dot8/rv32_surf_dot_exec.sv", "../wave-array/rtl/dot4.sv",
             "formal/dot8/controller.sv", "formal/dot8/word.svh", "formal/dot8/prove.py")
    hashes = {path: sha256((ROOT / path).read_bytes()).hexdigest() for path in files}
    for path, digest in hashes.items():
        print(digest, path, flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), "word", WORD)
        run(Path(tmp), "control", CHECKS)
        if args.mutations:
            mutations(Path(tmp))
        run(Path(tmp), "scalar", SCALAR)
    for path, digest in hashes.items():
        if digest != sha256((ROOT / path).read_bytes()).hexdigest():
            raise SystemExit(f"{path} changed during the proof")
