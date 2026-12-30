"""Check the PC-only latch controller at the specified local pulse windows."""

from pathlib import Path

from windows import Controller


def mutations(controller, tmp):
    """Challenge copies at the first offer after a reset edge."""
    def detect(label, old, new, goal, instruction, ready):
        args = ("-set pc 0 -set regs 0 -set pending 0 -set fetch_valid 1 "
                "-set issue_stall 0 -set retire_stall 0 -set other_ready 0 "
                f"-set ready {ready} -set next_insn 32'h{instruction}")
        controller.detect(tmp, label, old, new, goal, args)

    # An ungranted store must neither transfer nor lose its retained completion.
    detect("lost", "(ack && accepted)", "ack", "held", "00002023", 0)
    detect("duplicate", "dmem_write = commit_valid && store", "dmem_write = mem_valid && store",
           "retired", "00002023", 0)
    # A reserved store survives a later deassertion of ready.
    detect("revoked", "dmem_write = commit_valid && store",
           "dmem_write = commit_valid && store && dmem_ready", "retired", "00002023", 1)
    # ADDI x1,x1,1 must read the old value and leave one in the real RF.
    detect("rf", ".data(commit_data)", ".data(~commit_data)", "advanced", "00108093", 1)


if __name__ == "__main__":
    fields = ["pc", "regs", "insn", "effects", "commit_data", "done", "armed", "accepted"]
    signals = "pending,issue_stall,retire_stall,ready,next_insn,held_insn,fetch_valid"
    Controller(Path(__file__).resolve().parent, fields, 1223, signals).run(mutations)
