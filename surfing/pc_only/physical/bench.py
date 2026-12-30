"""Transistor test for the locally enabled register file."""

import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
PHYSICAL = HERE.parents[3] / "wave-physical"
sys.path.insert(0, str(PHYSICAL))
from surfing.reference import hd
from surfing.tile import trace

CORNERS = {"tt": ("tt_025C_1v80", 1.80, 25), "ff": ("ff_n40C_1v95", 1.95, -40),
           "ss": ("ss_n40C_1v40", 1.40, -40)}
EXTRA = {
    "dlxtp_1": "4f9a53e383528101109fb464f529a13e4c39a6fcfe700f50d038cd9094c4043a",
    "nor2b_1": "789cf2edde9fcc2d199983b6eac654ddfd608f30b689254f2df6cdef89448a64",
    "buf_16": "b34b1f49c03072dd02879e5b2f776b2ec278b644c9aa2310054f2e3963c493fd",
    "dlrtp_1": "c5cdf410689d4c4e256537f1d3f683e249c83993ec1fb3fb85d5db662c078639",
    "buf_8": "98bafb7bbd4aa107e9b0090ee241f30a6a84aa5b394bb8eaca5b189a207cd5c7",
}


def cell(cache, name):
    path = cache / (hd.PREFIX + name + ".spice")
    if not path.exists():
        url = f"{hd.HD}/cells/{name.split('_')[0]}/{path.name}"
        path.write_bytes(urlopen(url, timeout=30).read())
    if hd.digest(path) != EXTRA[name]:
        raise ValueError(f"wrong device netlist for {name}")
    header, body = path.read_text().split(".subckt ")
    pins, *rows = body.splitlines()
    order = "D GATE RESET_B VGND VNB VPB VPWR Q" if name == "dlrtp_1" else "A VGND VNB VPB VPWR X"
    if name == "dlxtp_1":
        order = "D GATE VGND VNB VPB VPWR Q"
    if name == "nor2b_1":
        order = "A B_N VGND VNB VPB VPWR Y"
    if pins != f"{hd.PREFIX}{name} {order}":
        raise ValueError(pins)
    lines = [header, f".subckt {name} {order}"]
    for row in rows[:-1]:
        x, d, g, s, b, model, w, length = row.split()
        width = float(w[2:-1])/1e6
        # The shared model has ordinary HVT bins. Keep the 360 nm widths of the pass devices.
        if model == hd.PR + "special_pfet_01v8_hvt" and width == .36:
            model = hd.PR + "pfet_01v8_hvt"
        if model == hd.PR + "special_nfet_01v8" and width == .36:
            model = hd.PR + "nfet_01v8"
        if length != "l=150000u" or model not in (hd.PR + "nfet_01v8", hd.PR + "pfet_01v8_hvt"):
            raise ValueError(row)
        a, p = .29 * width, 2 * (.29 + width)
        lines.append(f"M{x[1:]} {d} {g} {s} {b} {model}__model w={width} l=0.15"
                     f" ad={a:g} as={a:g} pd={p:g} ps={p:g} nrd=0 nrs=0 sa=0 sb=0 sd=0 nf=1")
    return "\n".join(lines + [".ends", ""])


def stage(dest, corner):
    dest.mkdir(parents=True, exist_ok=True)
    hd.stage(dest, corner)
    (dest / "extra.spice").write_text("\n".join(cell(dest.parent, name) for name in EXTRA))


def library(corner):
    lib = Path(os.environ["SKY130HD"]) / f"sky130_fd_sc_hd__{CORNERS[corner][0]}.lib"
    text = lib.read_text()
    parts = {}
    for name in ("and2_1", "dlrtp_1", "dlxtp_1", "inv_8", "buf_8"):
        parts[name] = text.split(f'cell ("{hd.PREFIX}{name}") {{', 1)[1].split('cell ("', 1)[0]

    def cap(name, pin):
        body = parts[name].split(f'pin ("{pin}") {{', 1)[1]
        return 1000 * float(re.search(r"\s+capacitance : ([\d.]+);", body)[1])

    return dict(lib_sha256=hd.digest(lib), root=cap("and2_1", "A"), data=cap("dlrtp_1", "D"),
                row=cap("dlrtp_1", "GATE"), reset=cap("dlrtp_1", "RESET_B"),
                commit=cap("dlxtp_1", "GATE"), inv=cap("inv_8", "A")), parts


def run(dest, deck, stop):
    dest.mkdir(exist_ok=False)
    (dest / "run.sp").write_text(deck)
    with (dest / "run.log").open("w") as log:
        subprocess.run(["ngspice", "-n", "-b", "-r", "trace.raw", "run.sp"], cwd=dest,
                       env=dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1"),
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    text = (dest / "run.log").read_text().lower()
    if "using klu" not in text or any(w in text for w in ("warning", "error", "aborted")):
        raise ValueError(f"inspect {dest}/run.log")
    return trace.read_raw(dest / "trace.raw", stop)


def fixture(corner, caps, *, slots="1", phase=316, width=700, data=1400, step=15,
            period=6000, skew=0, wire=1.0, full=True, guard=False, feedback=False, offset=0,
            clip=None):
    _, v, temp = CORNERS[corner]
    first = 3500
    roots = [first + period*i for i in range(len(slots))]
    stop = roots[-1] + 5400
    lines = ["SKY130 local RF write", ".option scale=1u klu", f".temp {temp}",
             ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
             '.include "../models.spice"', '.include "../hd.spice"', '.include "../extra.spice"',
             f"Vdd vdd 0 {v}"]

    def source(node, pulses, ramp=70):
        out = [f"V{node} {node} 0 PWL(0 0"]
        for t, span in pulses:
            out.append(f"+ {t-ramp/2}p 0 {t+ramp/2}p {v} {t+span-ramp/2}p {v} {t+span+ramp/2}p 0")
        lines.append("\n".join(out)+")")

    def cell(node, kind, inputs, load):
        lines.append(f"X{node} {inputs} 0 0 vdd vdd {node} {kind}")
        if load:
            lines.append(f"C{node} {node} 0 {load:g}f")

    reset = stop-1500 if clip is None else first+clip
    lines.append(f"Vreset reset 0 PWL(0 {v} 1215p {v} 1285p 0 {reset-35}p 0 {reset+35}p {v})")
    # A reset clipping a write drops the grant 100 ps after assertion.
    source("accept", [(t-1084, 4050 if clip is None else clip+1184)
                      for t, s in zip(roots, slots) if s != "-"])
    if guard:
        # The earlier tap opens the strobe until the later one drives the
        # inverter low. Both edges come from return_word, including in idle.
        source("t0", [(t-784+skew, 1400) for t in roots])
        for i in range(1, 8):
            cell(f"t{i}", "clkdlybuf4s25_1", f"t{i-1}", (5.2 if i <= 3 else 1)*wire)
        cell("ti", "clkinv_2", "t7", wire)
        cell("window", "and2_1", "t3 ti", 2*wire)
    else:
        source("window", [(t+phase+skew, width) for t in roots])
    if feedback:
        # The test driver holds the old value before returning its complement.
        # Its snapshot stands in for the intervening primary result bank.
        source("sample", [(t-2300, 1400) for t in roots])
        source("valid", [(t+offset, data) for t in roots])
        cell("old", "dlrtp_1", "r0 sample clear_n", 2)
        cell("opposite", "clkinv_2", "old", 2)
        cell("a", "and2_1", "opposite valid", 2)
        cell("b", "and2_1", "old valid", 2)
    else:
        source("a", [(t+offset, data) for t, s in zip(roots, slots) if s in "1-"])
        source("b", [(t+offset, data) for t, s in zip(roots, slots) if s == "0"])
    cell("local", "and2_1", "accept window", 2)
    cell("wen", "buf_8", "local", 29*caps["root"] + 8*wire)
    cell("precommit", "nor2b_1", "reset local", 2)
    cell("cg", "buf_8", "precommit", 30*caps["commit"] + 8*wire)
    cell("reset_group", "buf_16", "reset", 6*caps["inv"] + 8*wire)
    n = 32 if full else 2
    cell("clear_n", "inv_8", "reset_group", (32-n)*caps["reset"] + 8*wire)
    cell("sel", "and2_1", "wen vdd", 2)
    cell("g", "buf_8", "sel", (32-n)*caps["row"] + 8*wire)
    cell("idle_sel", "and2_1", "wen 0", 2)
    cell("idle", "buf_8", "idle_sel", 31*caps["row"] + 8*wire)
    cell("idle_reset", "inv_8", "reset_group", 31*caps["reset"] + 8*wire)
    cell("inactive", "dlrtp_1", "da idle idle_reset", 6)
    for bit in ("a", "b"):
        cell("q"+bit, "dlxtp_1", bit+" cg", 6)
        cell("d"+bit, "buf_8", "q"+bit, (29 if bit == "a" else 30)*caps["data"] + 8*wire)
    for i in range(n):
        bit = "ab"[i % 2]
        pin = "d"+bit
        if i > 1:
            lines.append(f"Ecopy{i} copy{i} 0 {pin} 0 1")
            pin = f"copy{i}"
        cell(f"r{i}", "dlrtp_1", pin+" g clear_n", 6)
    nodes = "reset clear_n accept a b window local wen cg qa qb sel g da db idle inactive".split()
    if guard:
        nodes.extend(["t0", "t3", "t7", "ti"])
    if feedback:
        nodes.extend(["sample", "old", "opposite", "valid"])
    nodes.extend(f"r{i}" for i in range(n))
    lines.extend([".save "+" ".join(f"v({p})" for p in nodes),
                  ".control", "set num_threads=1", ".endc",
                  f".tran {step}p {stop}p 0 {step}p", ".end", ""])
    return "\n".join(lines), stop
