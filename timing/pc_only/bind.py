"""Use clear pins for priority resets and drivers for the three wide gates."""
from pathlib import Path
import re


def bind(src: Path, out: Path):
    text = src.read_text().split("module rv32_pc_rf (")[0]
    # Each priority control latch needs a real asynchronous clear. If the
    # clear drives both latch D and GATE, its release can reload the latch.
    for q, gate in [("armed", "offer"), ("done", "receiving"), ("accepted", "decide")]:
        pattern = (r"always_latch begin\s+if \(([^\n]+)\) " + q + r" <= 0;\s+"
                   r"else if \(" + gate + r"\) " + q + r" <= ([^;]+);\s+end")
        match = re.search(pattern, text)
        if match is None:
            raise ValueError(f"check the priority clear on {q}")
        clear, data = match.groups()
        data = "1'b1" if data == "1" else data
        cell = f"""sky130_fd_sc_hd__dlrtp_1 keep_{q} (
        .RESET_B(!({clear})), .GATE({gate}), .D({data}), .Q({q})
    );"""
        text = text[:match.start()] + cell + text[match.end():]
    start = text.index("    wire local_write =")
    stop = text.index("    rv32_pc_rf rf", start)
    text = text[:start] + """    wire local_write, commit_gate;
    sky130_fd_sc_hd__and2_1 grant (.A(accepted), .B(write_window), .X(local_write));
    sky130_fd_sc_hd__nor2b_1 inhibit (.A(reset), .B_N(local_write), .Y(commit_gate));
    always_latch if (commit_gate) commit_data <= data_t;
""" + text[stop:]
    for q, drive in [("insn", 8), ("effects", 16), ("commit_data", 8)]:
        pattern = r"always_latch if \(([^\n]+)\) " + q + r" <= (\w+);"
        match = re.search(pattern, text)
        if match is None:
            raise ValueError(f"check {q} latch")
        gate, value = match.groups()
        body = f"""wire open_{q};
    sky130_fd_sc_hd__buf_{drive} drive_{q} (.A({gate}), .X(open_{q}));
    always_latch if (open_{q}) {q} <= {value};"""
        text = text[:match.start()] + body + text[match.end():]
    (out / "bound.sv").write_text(text)
