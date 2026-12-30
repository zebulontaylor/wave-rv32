"""Prove the dual-issue controller across arbitrary streams using Yosys SAT."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]
CPU = ROOT / "surfing/dual/rv32_surf_dual.sv"
PAIR = ROOT / "surfing/control_burst/pair.sv"
HERE = ROOT / "formal/dual"
SCORE = ROOT / "surfing/dual/scoreboard/rv32_surf_scoreboard.sv"
BUSY = SCORE.with_name("rv32_surf_busy.sv")
RAW = SCORE.with_name("rv32_surf_raw.sv")


def check(goals, given="", step=False):
    """Keep only the signals needed for this lemma, so unrelated adders and RF lookups drop out."""
    pins = [f"monitor/o:{p}" for p in (given + " " + goals).split() if p != "reset"]
    selected = " ".join(pins + ["%u"] * (len(pins) - 1))
    args = ["sat", "-verify", "-timeout 90", "-show-inputs", "-show-outputs",
            "-seq 2 -prove-skip 1" if step else "-seq 1"]
    args += [f"-set-at 1 {pin} 1" for pin in given.split()]
    args += [f"-prove {pin} 1" for pin in goals.split()]
    return (f"design -load prepared\ndelete -output monitor/o:* {selected} %d\n"
            "opt_clean -purge\n" + " ".join(args))


def proofs(source, dual, serial):
    score = serial is not None
    ports = " lookup select_ok" if score else ""
    checks = [
        check("quiet", "reset"),
        check("decode contract"),
        check("invariant front tx pipeline retire regfile memory", "reset", True),
        check("execute", "encoding"),
    ]
    if score:
        checks += [check("effective", "owners encoding execute slots"),
                   check("owners", "owners encoding execute slots", True),
                   check("lookup", "effective decode"),
                   check("select_ok", "unique_writer")]
    needs = "slots queue execute" + ports
    if source == BUSY:
        checks.append(check("compact", "slots encoding decode execute", True))
        needs += " encoding decode compact"
    checks += [
        check("dispatch", needs),
        check("memory", "slots", True),
        check("front", "queue execute dispatch", True),
        check("tx pipeline", "encoding", True),
        check("retire", "slots", True),
        check("regfile", "slots", True),
        check("queue", "queue execute", True),
        check("encoding", "queue decode dispatch", True),
        check("slots", "slots encoding execute", True),
        check("reads0", "slots execute dispatch" + ports, True),
        check("reads1", "slots execute dispatch" + ports, True),
    ]
    if serial:
        checks.append(check("unique_writer", "unique_writer effective dispatch", True))
    return checks + [fill(dual)]


def fill(dual):
    """Reach the first retirement as the fourth group of ADDIs issues."""
    inputs = "-set reset 0 -set-at 1 reset 1"
    for group in range(4):
        for lane, pin in enumerate(["imem_rdata", "imem_rdata2"][:1 + dual]):
            rd = group * (1 + dual) + lane + 1
            addi = ((rd + 4) << 20) | (rd << 7) | 0x13
            inputs += f" -set-at {group+2} {pin} 32'h{addi:08x}"
    return ("design -load prepared\ndelete -output monitor/o:* monitor/o:filled %d\nopt_clean -purge\n"
            f"sat -verify -timeout 90 -seq 7 -prove-skip 6 {inputs} -prove filled 1 -show-inputs -show-outputs")


def run(tmp, source, dual, serial, checks, mutant=None, label="proof"):
    score = serial is not None
    top = source.stem
    if score:
        mode, prefix = f"SERIAL_WAW={serial}", f"S{serial}"
    elif source == CPU:
        mode, prefix = f"DUAL={dual}", f"D{dual}"
    else:
        mode = prefix = top.removeprefix("rv32_surf_")
    params = f"-set DUAL {dual}" + (f" -set SERIAL_WAW {serial}" if score else "")
    signals = ("id id2 decoded decoded2 ex ex2 take take2 blocked issued issued2 burst burst2 "
               "mem mem2 target direct_target branch_target2 link lane*.a lane*.rs2_data arithmetic.*")
    flags = f"-DCPU={top}"
    if source == BUSY:
        flags += " -DCOMPACT"
        signals += " waiting"
    if score:
        flags += " -DSCOREBOARD"
        signals += " live_slots waw waw2 lane*.src_?.hit lane*.src_?.winner"
    expose = " ".join(f"{top}/w:{s}" for s in signals.split())
    regfile = [f".\\regs[{i}] (regs[{32*i} +: 32])" for i in range(32)]
    arrays = f"{top}/w:regs*"
    if score:
        arrays += f" {top}/w:scoreboard*"
        regfile += [f".\\scoreboard[{i}] (scoreboard[{6*i} +: 6])" for i in range(32)]
    (tmp / "regfile.svh").write_text(",\n        ".join(regfile) + "\n")
    script = f"""
read_verilog -sv -noautowire "{PAIR}" "{mutant or source}"
chparam {params} {top}
hierarchy -check -top {top}
rename -top {top}
select -assert-count 1 {top}/c:arithmetic {top}/t:rv32_surf_pair %i
proc
flatten
expose {expose}
opt
memory -nordff
opt_clean
expose {arrays}
check -assert
read_verilog -I{tmp} -Iformal/dual {flags} -sv -noautowire formal/dual/monitor.sv
chparam {params} monitor
hierarchy -check -top monitor
proc
flatten
opt
check -assert
design -save prepared
"""
    path = tmp / "proof.ys"
    path.write_text(script + "\n".join(checks) + "\n")
    log = ROOT / "build/formal/dual" / f"{prefix}-{label}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w") as stream:
        job = subprocess.run(["yosys", "-s", path], cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
    text = log.read_text()
    expected = "no model found: SUCCESS!" if mutant is None else "model found: FAIL!"
    if job.returncode or text.count("SAT proof finished - " + expected) != len(checks) or "Resizing cell port" in text:
        raise SystemExit(f"{mode} {label} failed, see {log}")
    result = f"{len(checks)} proofs" if mutant is None else f"detected {label}"
    print(f"PASS {mode} {result}", flush=True)


def mutations(tmp, cpu):
    """Require a concrete counterexample after reset for each temporary dual-issue edit."""
    source = cpu.read_text()
    mutant = tmp / "mutant.sv"

    def detect(label, old, new, fetch, goal, step, expected=1, serial=0):
        if source.count(old) != 1:
            raise ValueError(f"expected one mutation site for {label}")
        mutant.write_text(source.replace(old, new))
        inputs = ("-set reset 0 -set-at 1 reset 1 -set dmem_rdata 32'hdeadbeef "
                  "-set imem_rdata 32'h00000013 -set imem_rdata2 32'h00000013")
        for time, (first, second) in enumerate(fetch, start=2):
            inputs += f" -set-at {time} imem_rdata 32'h{first} -set-at {time} imem_rdata2 32'h{second}"
        expose = f"expose monitor/w:{goal}\n" if goal.startswith("dmem_") else ""
        cmd = (f"{expose}delete -output monitor/o:* monitor/o:{goal} %d\nopt_clean -purge\n"
               f"sat -falsify -timeout 90 -seq {step} -prove-skip {step-1} {inputs} "
               f"-prove {goal} {expected} -show-inputs -show-outputs")
        run(tmp, cpu, 1, serial if cpu == SCORE else None, [cmd], mutant, label)

    # Fetch on step 2. The first pair issues on step 4, reaches memory
    # on step 6, retires on step 7 and updates the file for step 8.
    nop, addi, xori = "00000013", "00500093", "00704093"  # x1 = 5, x1 = 7
    use_x1, store = "0000c133", "00102023"  # xor x2,x1,x0 and sw x1,0(x0)
    if cpu == BUSY:
        detect("late-writer", "admit & ~admit2", "admit",
               [(addi, xori)], "compact", 4)
        detect("load-hidden", "current & ~current2", "current",
               [("00002083", xori)], "compact", 5)
        detect("faulted-link", " && decoded.pairable ? 32'd1", " ? 32'd1",
               [("00002083", nop), ("002000ef", nop)], "compact", 5)
        return
    if cpu == RAW:
        detect("immediate", "src != 0 && raw ==", "raw != 0 && raw ==",
               [(addi, nop), ("00100113", nop)], "dispatch", 4)
        detect("second-source", ".raw(insn[24:20])", ".raw(insn[19:15])",
               [(addi, nop), ("0011c133", nop)], "dispatch", 4)
        return
    if cpu == SCORE:
        detect("lost-second", "take2 && !redirect && decoded2.rd == r", "1'b0",
               [(addi, xori)], "owners", 4)
        detect("lost-age", "{active[3:0],", "{active[3:1], 1'b0,",
               [(addi, xori)], "owners", 5)
        detect("poison", "{!fault, !fault2, 2'b11", "{!fault, 1'b1, 2'b11",
               [(xori, "00202083"), (use_x1, nop)], "reads0", 7)
        detect("jump", "!link_fault, 1'b1", "1'b1, 1'b1",
               [("002000ef", nop)], "effective", 4)
        detect("pair-waw", "decoded.rd == decoded2.rd", "1'b0",
               [(addi, xori)], "dispatch", 3, serial=1)
        detect("early", "6'b001111", "6'b000011",
               [(addi, nop), (xori, nop)], "dispatch", 5, serial=1)
        detect("late", "6'b001111", "6'b111111",
               [(addi, nop), (xori, nop)], "dispatch", 6, serial=1)
        return
    detect("priority", "hit[i] && !(|hit[i-1:0])", "hit[i]",
           [(addi, xori), (use_x1, nop)], "dispatch", 4)
    detect("pair-raw", "decoded.rd == decoded2.rs1", "1'b0",
           [(addi, use_x1)], "dispatch", 3)
    # A misaligned LW in slot 1 must expose the older x1 = 7.
    detect("poison", "fault2 ? 5'd0 : mem2.rd,", "mem2.rd,",
           [(xori, "00202083"), (use_x1, nop)], "reads0", 7)
    detect("capture", "i == 0 ? first_q : second_q", "first_q",
           [(addi, "00800113")], "pipeline", 6)
    detect("store-partner", "partner ? mem.result :", "",
           [(addi, store)], "memory", 6)
    detect("store-wb", "from_wb2 ? commit_data2 :", "",
           [(addi, xori), (store, nop)], "memory", 7)
    detect("waw", "if (commit_rd2 != 0) regs", "if (commit_rd2 != 0 && commit_rd2 != commit_rd) regs",
           [(addi, xori)], "regfile", 8)
    # A taken BEQ in slot 1 to PC+8 must prevent the next SW.
    detect("escaped-store", "assign redirect = |transfer;", "assign redirect = transfer[0];",
           [(addi, "00000463"), (store, nop)], "dmem_write", 7, expected=0)
    detect("branch-fault", "if (taken && target[1:0] != 0)", "if (i == 0 && taken && target[1:0] != 0)",
           [(addi, "00000163")], "execute", 4)
    detect("lost-retirement", "commit_valid2 <= mem2.instr.valid;", "commit_valid2 <= 0;",
           [(addi, "00000463")], "retire", 7)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--scoreboard", action="store_true", help="check both scoreboard policies")
    mode.add_argument("--compact", action="store_true", help="check the busy bits and raw-source comparator")
    mode.add_argument("--dual", type=int, choices=[0, 1], help="check only this DUAL setting")
    parser.add_argument("--mutations", action="store_true", help="also challenge the proofs with faulty RTL")
    args = parser.parse_args()
    if args.mutations and args.dual == 0:
        parser.error("mutations require DUAL=1")
    if args.scoreboard:
        variants = [(SCORE, 1, 0), (SCORE, 1, 1)]
    elif args.compact:
        variants = [(BUSY, 1, None), (RAW, 1, None)]
    else:
        widths = [1, 0] if args.dual is None else [args.dual]
        variants = [(CPU, width, None) for width in widths]
    print(subprocess.check_output(["yosys", "-V"], text=True).strip())
    controllers = list(dict.fromkeys(cpu for cpu, _, _ in variants))
    files = [*controllers, PAIR, HERE / "isa.svh", HERE / "monitor.sv", HERE / "prove.py"]
    if args.scoreboard:
        files.append(HERE / "owners.svh")
    hashes = {path: sha256(path.read_bytes()).hexdigest() for path in files}
    for path, digest in hashes.items():
        print(digest, path.relative_to(ROOT), flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        for cpu, width, serial in variants:
            run(Path(tmp), cpu, width, serial, proofs(cpu, width, serial))
        if args.mutations:
            for cpu in controllers:
                mutations(Path(tmp), cpu)
    for path, digest in hashes.items():
        if digest != sha256(path.read_bytes()).hexdigest():
            raise SystemExit(f"{path} changed during the proof")
