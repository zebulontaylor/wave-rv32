"""Replay the loaded PC timer output and delay its return pulse to represent WB."""

import argparse
from pathlib import Path
import re

from bench import CORNERS, HERE, trace


def read(path, supply):
    header, *rows = path.read_text().splitlines()
    if header != "ps\treturn_word\twrite_window":
        raise ValueError("unknown PC timer channels")
    t, data, window = zip(*(map(float, line.split()) for line in rows))
    if any(a >= b for a, b in zip(t, t[1:])):
        raise ValueError("unordered PC timer samples")
    pulse, strobe = (trace.edges(t, values, supply / 2) for values in (data, window))
    return t, data, window, pulse["rise_ps"][0], strobe["fall_ps"][0]


def extract(path, corner, scale):
    """Retain the two complete measured pulses and their local baselines."""
    time, _, _, start, end = read(path, CORNERS[corner][1])
    header, *rows = path.read_text().splitlines()
    selected = [line for t, line in zip(time, rows) if start-500*scale <= t <= end+800*scale]
    return header+"\n"+"\n".join(selected)+"\n"


def insert(deck, corner, settings):
    t, data, window, launch, _ = read(HERE / (corner+".tsv"), CORNERS[corner][1])
    scale = 1
    for name in ("a", "b", "window"):
        lines = [f"V{name} {name} 0 PWL(0 0"]
        rail = name != "window"
        lag = 784*scale+settings.get("offset", 0) if rail else 0
        values = data if rail else window
        for index, bit in enumerate(settings["slots"]):
            if rail and (name == "a") != (bit == "1"):
                continue
            root = (3500+6000*index)*scale
            for stamp, v in zip(t, values):
                when = root + (stamp-launch) - 784*scale + lag
                lines.append(f"+ {when:.6f}p {v:.10g}")
        text = "\n".join(lines)+")"
        deck, n = re.subn(rf"^V{name} .*?\)$", text, deck, flags=re.M | re.S)
        if n != 1:
            raise ValueError(name)
    return deck


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("corner", choices=["tt", "ss"])
    parser.add_argument("scale", type=float)
    args = parser.parse_args()
    print(extract(args.file, args.corner, args.scale), end="")
