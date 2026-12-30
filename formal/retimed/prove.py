"""Use one-step induction to compare the two surfing CPU controllers."""

import argparse
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CORES = (("rv32_surf_core", "refcpu"), ("rv32_surf_retimed", "dut"))
SOURCE = ROOT / "rtl/rv32_surf_retimed.sv"
SAT = "sat -verify -timeout 120 -show-inputs -show-outputs"
STEP = f"{SAT} -seq 2 -set-at 1 invariant 1 -set-at 1 outputs 1 -set-at 1 execution 1 -prove-skip 1"

# A lemma is used as a hypothesis only after its own universal check.
# Together the last four goals cover every conjunct of invariant.
CHECKS = (
    f"{SAT} -seq 1 -set reset 1 -prove quiet 1",
    f"{SAT} -seq 2 -prove-skip 1 -prove order 1",
    f"{SAT} -seq 2 -set-at 1 reset 1 -prove-skip 1 -prove invariant 1",
    f"{SAT} -seq 1 -set invariant 1 -prove forwarding 1 -prove store 1",
    f"{SAT} -seq 1 -set invariant 1 -prove outputs 1 -show read_ok,mem_ok,tx_ok",
    f"{SAT} -seq 1 -set invariant 1 -set outputs 1 -prove execution 1",
    f"{STEP} -prove same_front 1 -prove same_tags 1 -prove same_wb 1",
    f"{STEP} -prove same_rf 1",
    f"{STEP} -prove targets 1 -prove matches 1",
    f"{STEP} -prove snapshots 1",
)


def prepare(top, latency, source):
    """Keep the actual RF read addresses and expose both sides of the arithmetic port."""
    if top.endswith("retimed"):
        extra = "src_a.match_q src_b.match_q src_a.snapshot src_b.snapshot"
    else:
        extra = "src_a.rf_data src_b.rf_data"
    signals = "ex id tags* a rs2_data wait_a wait_b issue issued target " + extra
    expose = " ".join(f"{top}/w:{s}" for s in signals.split())
    return f"""
read_verilog -sv -lib -noautowire rtl/rv32_surf_exec.sv
read_verilog -sv -noautowire "{source}"
chparam -set LATENCY {latency} {top}
hierarchy -check -top {top}
rename -top {top}
proc
flatten
expose {expose}
opt
memory -nordff
opt_clean
select -assert-count 1 {top}/c:arithmetic {top}/t:rv32_surf_exec %i {top}/r:LATENCY={latency} %i
expose -evert {top}/c:arithmetic
expose {top}/w:regs*
check -assert
design -stash {top}
"""


def bind(top, name, latency):
    """Connect Yosys's escaped array and hierarchy names to packed monitor fields."""
    ports = [".clk", ".reset", ".imem_rdata", ".dmem_rdata"]

    def port(pin, net):
        if "." in pin or "[" in pin:
            pin = "\\" + pin + " "
        ports.append(f".{pin}({net})")

    signals = ("imem_addr dmem_read dmem_write dmem_addr dmem_wdata stall redirect "
               "issue issued target id a rs2_data wait_a wait_b")
    for signal in signals.split():
        port(signal, f"{name}.{signal}")
    for signal in "valid pc insn fault rd data".split():
        port(f"commit_{signal}", f"{name}.wb.{signal}")
    for signal in "a b sub launch clk reset".split():
        port(f"arithmetic.{signal}", f"{name}.tx.{signal}")
    for signal in ("valid", "result"):
        port(f"arithmetic.{signal}", f"rx_{signal}")
    for i in range(32):
        port(f"regs[{i}]", f"{name}.regs[{i*32} +: 32]")
    for i in range(latency + 1):
        port(f"tags[{i}]", f"{name}.tags[{i*106} +: 106]")
    if top.endswith("retimed"):
        port("ex", f"{{{name}.ex, ex_target, ex_link}}")
        for src in "ab":
            port(f"src_{src}.match_q", f"match_{src}")
            port(f"src_{src}.snapshot", f"snapshot_{src}")
    else:
        port("ex", f"{name}.ex")
        for src in "ab":
            port(f"src_{src}.rf_data", f"rf_{src}")
    return f"    {top} {name}_cpu (\n        " + ",\n        ".join(ports) + "\n    );\n"


def run(directory, latency, checks, source=SOURCE, label="proof"):
    bindings = "".join(bind(top, name, latency) for top, name in CORES)
    (directory / "bindings.svh").write_text(bindings)
    script = "".join(prepare(top, latency, source if name == "dut" else f"rtl/{top}.sv")
                     for top, name in CORES)
    script += "".join(f"design -copy-from {top} {top}\n" for top, _ in CORES)
    script += f"""
read_verilog -I{directory} -sv -noautowire formal/retimed/miter.sv
chparam -set LATENCY {latency} miter
hierarchy -check -top miter
proc
flatten
opt
check -assert
"""
    path = directory / "proof.ys"
    path.write_text(script + "\n".join(checks) + "\n")
    log = ROOT / "build" / "formal" / "retimed" / f"L{latency}-{label}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w") as out:
        job = subprocess.run(["yosys", "-s", path], cwd=ROOT, stdout=out, stderr=subprocess.STDOUT)
    text = log.read_text()
    expected = "no model found: SUCCESS!" if label == "proof" else "model found: FAIL!"
    matches = text.count("SAT proof finished - " + expected)
    if job.returncode or matches != len(checks) or "Resizing cell port" in text:
        raise SystemExit(f"L{latency} {label} failed, see {log}")
    result = f"{len(checks)} proofs" if label == "proof" else f"detected {label}"
    print(f"PASS L{latency} {result}", flush=True)


def mutations(directory, latency):
    """Demand a concrete counterexample from reset for each temporary source edit."""
    source = SOURCE.read_text()
    mutant = directory / SOURCE.name

    # The first fetch is SAT step 2. The first issue is step 4. A memory
    # operation issued at t presents its address before step t + L + 1.
    def detect(label, old, new, words, issue, step, goal, address=0):
        if source.count(old) != 1:
            raise ValueError(f"expected one mutation site for {label}")
        mutant.write_text(source.replace(old, new))
        valid_at = issue + latency + 1
        inputs = ("-set reset 0 -set-at 1 reset 1 -set rx_valid 0 "
                  "-set rx_result 0 -set dmem_rdata 0 -set imem_rdata 0")
        if valid_at <= step:
            inputs += f" -set-at {valid_at} rx_valid 1 -set-at {valid_at} rx_result {address}"
        for t, word in enumerate(words, 2):
            inputs += f" -set-at {t} imem_rdata 32'h{word}"
        check = (f"delete -output miter/o:* miter/o:{goal} %d\nopt_clean\n"
                 f"sat -falsify -timeout 120 -seq {step} -prove-skip {step-1} "
                 f"{inputs} -prove {goal} 1 -show-inputs -show-outputs")
        run(directory, latency, [check], mutant, label)

    # lw x1,0(x0) / xori x1,x0,5 / xor x3,x1,x0
    detect("priority", "hit[i] && !(|hit[i-1:0])", "hit[i]",
           ["00002083", "00504093", "0000c1b3"], 4, 6, "forwarding")
    # xori x1,x0,5 / lw x2,0(x0) / xor x3,x1,x2
    detect("stale-snapshot", "if (hit[WB]) snapshot <= wb_data;", "",
           ["00504093", "00002103", "0020c1b3"], 5, latency + 7, "forwarding")
    # xori x1,x0,5 / lw x1,2(x0) / xor x3,x1,x0
    detect("fault-shadow", " && !(i == LATENCY && mem_fault)", "",
           ["00504093", "00202083", "0000c1b3"], 5, latency + 6, "forwarding", 2)
    # xori x1,x0,5 / sw x1,0(x0)
    detect("store-data", "writes_rd && commit_rd == store_rs2 ? commit_data : ", "",
           ["00504093", "00102023"], 5, latency + 6, "store")
    # sw x0,0(x0)
    detect("lost-retirement", "commit_valid <= mem.instr.valid;",
           "commit_valid <= mem.instr.valid && !mem.store;",
           ["00002023"], 4, latency + 6, "order")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("latency", type=int, nargs="*", default=[1, 3])
    parser.add_argument("--mutations", action="store_true", help="also check five faulty RTL variants")
    args = parser.parse_args()
    if min(args.latency) < 1:
        parser.error("LATENCY must be positive")
    print(subprocess.check_output(["yosys", "-V"], text=True).strip())
    files = ("rtl/rv32_surf_core.sv", "rtl/rv32_surf_retimed.sv", "rtl/rv32_surf_exec.sv",
             "formal/retimed/miter.sv", "formal/retimed/prove.py")
    hashes = {path: sha256((ROOT / path).read_bytes()).hexdigest() for path in files}
    for path, digest in hashes.items():
        print(digest, path, flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        for latency in args.latency:
            run(Path(tmp), latency, CHECKS)
            if args.mutations:
                mutations(Path(tmp), latency)
    for path, digest in hashes.items():
        if digest != sha256((ROOT / path).read_bytes()).hexdigest():
            raise SystemExit(f"{path} changed during the proof")
