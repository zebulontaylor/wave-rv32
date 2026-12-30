"""Connect two registered RV32 operands to a five-pulse TT ADD/SUB circuit."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
import sys
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
RV = HERE.parents[2]
PHYSICAL = RV.parent / "wave-physical"
sys.path.insert(0, str(PHYSICAL))
from surfing.burst_clock.control import Trim, burst, drive
from surfing.compile import emit
from surfing.compile_io import bench
from surfing.dot8.bench import pwl
from surfing.extracted.run import simulate
from surfing.reference import hd

FIRST = 800
PERIOD = 6200
FIT = PHYSICAL / "surfing/burst_clock/direct_fit.json"
GRAPH = RV / "surfing/exec/graph.json"
WORDS = RV / "surfing/physical/cpu.hex"
EXTRA = {
    "buf_2": ("15ccc8c5e39a5b8f71caec5ced147b68299a543a4c98e09e244f856e7ad68acf", 3),
    "buf_4": ("ea462df085563296d3ee44d60cc9bbb257892a0506c7cb86c13533d20c40d682", 5),
    "buf_12": ("4288d2f35a81e4b0137698998b276f8afd66d675b69b2979054345f4f35f1146", 16),
    "inv_2": ("3f43c8487f2eb480193f14957db59d40a0fe92b0ee3f2c88f2b3f0d8db3c14f1", 2),
    "nand2_2": ("90624697a8d4d7f5864eb3b1bdb776a791b3c745d961beb95e166819bce1490e", 4),
}


def additional_cells(work):
    """Translate the five extra HD cells at the same revision as the macro."""
    previous = hd.CACHE
    parts = []
    try:
        hd.CACHE = work.parent
        for name, (checksum, fingers) in EXTRA.items():
            path = hd.CACHE / (hd.PREFIX + name + ".spice")
            if not path.is_file():
                url = f"{hd.HD}/cells/{name.split('_')[0]}/{path.name}"
                with urlopen(url, timeout=30) as stream:
                    data = stream.read()
                path.write_bytes(data)
            if hd.digest(path) != checksum:
                raise ValueError(f"different SKY130 cell {name}")
            geom = {k: dict(fingers=fingers, width_nm=fingers*w, max_width_nm=w, lengths_nm=[150])
                    for k, w in [("n", 650), ("p", 1000)]}
            if name == "buf_2":
                geom["n"]["width_nm"] = 1720
                geom["p"]["width_nm"] = 2640
            pins, model = hd.translate(name, geom)
            if pins != ["A", *(["B"] if name.startswith("nand") else []),
                        "VGND", "VNB", "VPB", "VPWR", "Y" if name.startswith(("nand", "inv")) else "X"]:
                raise ValueError(f"unexpected pins for {name}")
            parts.append(model)
    finally:
        hd.CACHE = previous
    (work / "extra.spice").write_text("\n".join(parts))


def selector(pilot, slots):
    trim = Trim(**json.loads(FIT.read_bytes())["steps"][-1]["trim_ff"])
    sources = [pwl("reset", [(200, 0)], start=1)]
    roots = [FIRST + i * PERIOD for i in range(len(slots)+1)]
    sources += [pwl("slow_clk", [(t+k, v) for t in roots for k, v in [(0, 1), (380, 0)]], 100),
                pwl("request", [(FIRST-400, 1), (roots[-1]-400, 0)])]
    components = ['.include "extra.spice"', *sources, "Rreset reset clear 20"]
    for row in burst(trim) + drive(True):
        if not row.startswith(("Vburst ", "Hburst ", "Vfeed ", "Hfeed ", "Cmacro ", "Cbank ", "Csel_out ")):
            components.append(re.sub(r"\b(burst_vdd|feed)\b", "vdd", row))
    components += ["Cselect select 0 4.834f", "Csave ctrl_clk 0 64f"]
    if pilot:
        components += ["Cmacro ctrl_clk 0 82.12f", "Cclear clear 0 2f"]

    probes = ["ctrl_clk", "select", "slow_clk", "request", "reset", "burst_en", "burst_enq"]
    guesses = []

    def cell(out, kind, inputs, load=0):
        components.append(f"Xw_{out} {inputs} 0 0 vdd vdd {out} {kind}")
        if load:
            components.append(f"Cw_{out} {out} 0 {load:g}f")
        probes.append(out)
        if kind == "dfxtp_1":
            guesses.append(f"xw_{out}")

    cell("oldroot", "buf_4", "select")
    cell("newroot", "inv_2", "select")
    for i in range(8):
        cell(f"old{i}", "inv_2", "oldroot")
        cell(f"new{i}", "inv_2", "newroot")
    for i in range(65):
        for j in range(2):
            key = f"in{j}_{i}"
            bits = [(t-400, (pair[j] >> i) & 1) for t, pair in zip(roots, slots)]
            components.append(pwl(key, bits, 100))
            probes.append(key)
            cell(f"hold{j}_{i}", "dfxtp_1", f"slow_clk {key}", 2)
        cell(f"m0_{i}", "nand2_1", f"hold0_{i} old{i%8}")
        cell(f"m1_{i}", "nand2_1", f"hold1_{i} new{i%8}")
        cell(f"merged{i}", "nand2_2", f"m0_{i} m1_{i}")
        cell(f"ext{i}", "buf_12", f"merged{i}", 19.7 if pilot else 6.8)
    for i in range(32):
        if pilot:
            components.append(f"Vstatic{i} out{i} 0 0")
        else:
            guesses.append(f"xout{i}")
        components.append(f"Cqport{i} out{i} 0 2.595f")
        probes.append(f"out{i}")
        cell(f"first{i}", "dfxtp_1", f"ctrl_clk out{i}", 6)
        cell(f"second{i}", "buf_2", f"out{i}", 6)
    components.extend(f".nodeset v({name}.a_891_413#)=0 v({name}.a_1059_315#)=1.8" for name in guesses)
    components.append(".nodeset v(burst_lq)=0 v(burst_lqn)=1.8 v(select)=0 v(clk)=0")
    return components, probes


def design(pilot=False, pairs=2, route=None):
    rows = emit.vectors(WORDS)[:2*pairs]
    slots = [(a[0], b[0]) for a, b in zip(rows[::2], rows[1::2], strict=True)]
    d = bench.design(json.loads(GRAPH.read_bytes()), rows, period=760, high_ps=380,
                     phase_ps=-255, capture=3, drain=3, route=route)
    lines = d["deck"].splitlines()
    start = lines.index("Vclk clk 0 PWL(0 0")
    end = next(i for i, row in enumerate(lines) if row.startswith("X"))
    components, probes = selector(pilot, slots)
    deck = [*lines[:start], *components]
    if not pilot:
        for row in lines[end:]:
            if row.startswith(".save"):
                break
            deck.append(re.sub(r"\bclk\b", "ctrl_clk", row))
        for i in range(65):
            probes += [f"pin_xl{i}_d", f"pin_xl{i}_gate_n", f"pin_xtx{i}_d", f"f{i}"]
        for i in range(65 + len(json.loads(GRAPH.read_bytes())["nodes"])):
            probes += [f"t{i}", f"n{i}"]
        for i in range(32):
            probes += [f"pin_xrx{i}_one", f"pin_xrx{i}_zero", f"pin_xout{i}_clk", f"pin_xout{i}_d"]
    stop = 3440 if pilot else FIRST + pairs * PERIOD + 1450
    for i in range(0, len(probes), 24):
        deck.append(".save " + " ".join(f"v({p})" for p in probes[i:i+24]))
    deck.extend([".save i(vdd)", ".control", "set num_threads=1", ".endc",
                 f".tran 5p {stop}p 0 5p", ".end", ""])
    return dict(d, deck="\n".join(deck), stop=stop, rows=rows, slots=slots)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--pairs", type=int, default=2, choices=(1, 2))
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--route", type=Path)
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()
    d = design(args.pilot, args.pairs, args.route)
    bench.stage(d, args.out)
    additional_cells(args.out)
    print("Staged", args.out, hd.digest(args.out / "run.sp"), flush=True)
    if args.simulate:
        simulate(args.out)


if __name__ == "__main__":
    main()
