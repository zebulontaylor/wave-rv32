"""Map the two-slot PC-only controller into a separate timing directory."""
import json
import os
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SHARED = HERE.parent / "pc_only"
sys.path.insert(0, str(SHARED))
from map import CORNERS, digest, run, synth
from audit import verify
from transfer import prove
from bind_board import LAYOUT, bind
from inspect_paths import measure, PROFILES

TOP = "rv32_pc_board_core"
SOURCE = ROOT / "surfing/pc_board/core.sv"


def main():
    base = ROOT / "build/timing"
    base.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="pc-board.", dir=base))
    print(out, flush=True)
    libs = [Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{c}.lib" for c in CORNERS]
    bind(SOURCE, out)
    net = synth(out, libs[0], TOP)
    banks, audit = verify(net, libs[0], LAYOUT)
    print(audit["total"], audit["pin_load_ff"])
    prove(out, libs[0], SOURCE, TOP, run, LAYOUT)
    print("PASS matched transfer functions", flush=True)
    files = [SOURCE, HERE / "board.py", HERE / "bind_board.py", HERE / "inspect_paths.py",
             HERE.parent / "surf/screen.py", *[SHARED / f for f in
             ("map.py", "audit.py", "transfer.py", "waveforms.py", "cells.sv", "latches.v")]]
    summary = dict(sources={str(f.relative_to(ROOT)): digest(f) for f in files},
                   library={libs[0].name: digest(libs[0])}, mapped_sha256=digest(out / "mapped.v"),
                   area_um2=json.loads((out / "stats.json").read_text())["design"]["area"],
                   yosys=run(["yosys", "-V"], out, "yosys.version").strip(),
                   sta=run(["sta", "-version"], out, "sta.version").strip(),
                   transfer_proof=True, audit=audit, schedules={})
    for name, profile in PROFILES.items():
        trial = measure(out / name, libs[0], banks, name, profile)
        summary["schedules"][name] = trial
        print(name, trial["paths_ps"], flush=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
