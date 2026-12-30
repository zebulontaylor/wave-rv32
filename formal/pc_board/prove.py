"""Prove the two-slot PC-only controller using the shared phase model."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from pc_only.windows import Controller


def mutations(controller, tmp):
    """Start after the first launch from reset, just before its result arrives."""
    def detect(label, old, new, goal, first, second, packet, ready=1):
        args = ("-set head 0 -set has_old 1 -set want_two 0 -set in_flight 1 "
                "-set arch_pc 0 -set regs 0 -set fetch_valid 1 -set issue_stall 0 "
                "-set retire_stall 0 -set service 1 -set other_ready 0 "
                f"-set ready {ready} -set older 32'h{first} -set incoming 32'h{second} "
                f"-set older_reply 134'h{packet:x}")
        controller.detect(tmp, label, old, new, goal, args)

    # ADDI x1,x0,1. The immediate appears in the instruction's raw rs2 field.
    addi = (1 << 125) | (1 << 61) | (1 << 30) | 1
    detect("raw", "!blocked && !raw && !waw", "!blocked && !waw", "launched",
           "00100093", "00108113", addi)
    detect("waw", "!blocked && !raw && !waw", "!blocked && !raw", "launched",
           "00100093", "00200093", addi)
    # Independent ADDI x2 follows. A release must not erase its new reservation.
    detect("release", "release_head && release_rd == r", "release_head && allocate_rd == r",
           "reserved", "00100093", "00200113", addi)
    # SW x0,0(x0) remains pending while the memory port refuses the request.
    detect("store", "dmem_write = commit_valid && store", "dmem_write = mem_valid && store",
           "retired", "00002023", "00000013", (1 << 131) | 1, ready=0)
    # An illegal OP reserves x1 but reports rd=0 when it faults.
    detect("fault", "release_rd = dest(commit_insn)", "release_rd = commit_rd",
           "reserved", "020000b3", "00000013", (1 << 132) | 1)


if __name__ == "__main__":
    fields = ["pc", "regs", "busy", "occupied", "completed", "tag0", "tag1", "effects0", "effects1",
              "commit_data", "head", "next_head", "armed", "launch_slot", "pending", "pending_slot", "accepted"]
    signals = "service,head,has_old,want_two,in_flight,fetch_valid,issue_stall,retire_stall,ready,older,younger,incoming"
    Controller(HERE, fields, 1488, signals).run(mutations)
