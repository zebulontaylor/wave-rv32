"""Map the PC-only shell and expose both pulse networks as timed ports."""
import json
import os
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "timing/surf"))
from bind import bind
from transfer import prove
from audit import verify
import waveforms
from screen import CORNERS, digest, run

TOP = "rv32_pc_only_core"
SOURCE = ROOT / "surfing/pc_only/core.sv"


def synth(out, lib, top=TOP):
    if top == TOP:
        bind(SOURCE, out)
        (out / "cells.sv").write_bytes((HERE / "cells.sv").read_bytes())
    (out / "abc.constr").write_text("set_driving_cell sky130_fd_sc_hd__buf_2\nset_load 0\n")
    (out / "map.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{lib}"
read_verilog -sv bound.sv
read_verilog -sv cells.sv
hierarchy -check -top {top}
proc
flatten
select -assert-count 1 t:rv32_pc_primary
select -assert-count 1 t:rv32_pc_return
expose -evert -sep _ t:rv32_pc_primary t:rv32_pc_return
synth -top {top} -flatten -noabc
techmap -map "{HERE / 'latches.v'}"
dfflibmap -dont_use sky130_fd_sc_hd__edf* -liberty "{lib}"
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{lib}" -constr abc.constr
clean -purge
rename -enumerate
write_verilog -noattr -noexpr mapped.v
check -assert
tee -o stats.json stat -json -liberty "{lib}"
write_json mapped.json
""")
    run(["yosys", "-s", "map.ys"], out, "yosys.log")
    return json.loads((out / "mapped.json").read_text())["modules"][top]


def main():
    base = ROOT / "build/timing"
    base.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="pc-only.", dir=base))
    print(out, flush=True)
    libs = [Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{c}.lib" for c in CORNERS]
    net = synth(out, libs[0])
    prove(out, libs[0], SOURCE, TOP, run)
    print("PASS matched transfer functions", flush=True)
    windows = ROOT.parent / "wave-physical/surfing/pc_clock/windows.json"
    files = [SOURCE, HERE.parent / "surf/screen.py", *sorted(HERE.glob("*.py")), HERE / "latches.v", HERE / "cells.sv"]
    files = [f for f in files if f.name != "check.py"]
    summary = dict(sources={str(f.relative_to(ROOT)): digest(f) for f in files},
                   libraries={lib.name: digest(lib) for lib in libs},
                   clock_sha256=digest(windows), mapped_sha256=digest(out / "mapped.v"),
                   area_um2=json.loads((out / "stats.json").read_text())["design"]["area"],
                   yosys=run(["yosys", "-V"], out, "yosys.version").strip(),
                   sta=run(["sta", "-version"], out, "sta.version").strip(),
                   transfer_proof=True, corners={})
    for corner, lib in zip(CORNERS, libs):
        banks, audit = verify(net, lib)
        result = summary["corners"][corner] = {"audit": audit}
        cases = [("nominal", waveforms.NOMINAL, None), ("trial", waveforms.TRIAL, None)]
        if corner == CORNERS[0]:
            cases.append(("measured", waveforms.TRIAL, json.loads(windows.read_text())))
        for name, profile, measured in cases:
            key = "measured_delays" if measured else "delays"
            if key not in result:
                path = out / f"{corner}-{key}"
                path.mkdir()
                result[key] = waveforms.delays(path, lib, banks, measured)
            path = out / f"{corner}-{name}"
            path.mkdir()
            trial = waveforms.window(path, lib, banks, result[key], profile, measured)
            result[name] = trial
            print(corner, name, "pulse", trial["pulse_margin_ps"], "row",
                  trial["slack_ps"]["row"]["setup"], "imem hold",
                  trial["slack_ps"]["instruction"]["hold"], flush=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
