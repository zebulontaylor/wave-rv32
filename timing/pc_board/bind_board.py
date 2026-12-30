"""Use explicit resettable reservation latches and the same 31 RF rows."""
import re
from pathlib import Path

LAYOUT = dict(execute_pc=30, execute_regs=992, tag0=62, tag1=62, effects0=134, effects1=134,
              occupied=2, completed=2, busy=31, armed=1, launch_slot=1, pending=1, pending_slot=1,
              head=1, next_head=1, accepted=1, commit_data=32)


def bind(src, out):
    text = src.read_text().split("module rv32_pc_board_rf (")[0]
    # The SAT miter checks every equation below against the unchanged RTL.
    def latch(q, gate, d, clear="reset"):
        cell = q.split("[")[0]
        return (f"sky130_fd_sc_hd__dlrtp_1 keep_{cell} "
                f"(.RESET_B(!({clear})), .GATE({gate}), .D({d}), .Q({q}));")

    # In source order, replace the reset-priority blocks only. The
    # positional check fails if the controller adds another state update.
    banks = [
        [latch("armed", "offer", "take_offer"), latch("launch_slot", "offer", "target")],
        [latch("pending", "ack", "armed"), latch("pending_slot", "ack", "launch_slot")],
        [latch("occupied[slot]", "issue && launch_slot == slot", "1'b1", "reset || release_slot")],
        [latch("completed[slot]", "receiving && pending_slot == slot", "1'b1", "reset || release_slot")],
        [latch("busy[r-1]", "issue && allocate_rd == r", "1'b1", "reset || (release_head && release_rd == r)")],
        [latch("accepted", "decide", "grant", "reset || drop")],
        [latch("next_head", "decide", "head ^ grant")],
        [latch("head", "drop", "next_head")],
    ]
    blocks = list(re.finditer(r"(?m)^( +)always_latch begin\n.*?^\1end$", text, flags=re.S))
    for match, rows in reversed(list(zip(blocks, banks, strict=True))):
        prefix = match[1]
        text = text[:match.start()] + prefix + ("\n" + prefix).join(rows) + text[match.end():]
    for q, scale in [("tag0", 16), ("tag1", 16), ("effects0", 16), ("effects1", 16),
                     ("commit_data", 8)]:
        pattern = r"always_latch if \(([^\n]+)\) " + q + r" <= ([^;]+);"
        match = re.search(pattern, text)
        if match is None:
            raise ValueError(f"check {q} latch")
        gate, value = match.groups()
        body = f"""wire open_{q};
    sky130_fd_sc_hd__buf_{scale} drive_{q} (.A({gate}), .X(open_{q}));
    always_latch if (open_{q}) {q} <= {value};"""
        text = text[:match.start()] + body + text[match.end():]
    (out / "bound.sv").write_text(text)
    cells = (Path(__file__).resolve().parents[1] / "pc_only/cells.sv").read_text()
    (out / "cells.sv").write_text(cells.replace("rv32_pc_rf", "rv32_pc_board_rf"))
