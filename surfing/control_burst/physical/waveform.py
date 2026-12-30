"""Draw the second ADD/SUB pair from measured ngspice voltages."""

from argparse import ArgumentParser
import json
from pathlib import Path
from xml.sax.saxutils import escape

import bench
from measure import REPORT
from surfing.dot8.waveform import reduce_points
from surfing.tile import trace

DATA = bench.HERE / "waveform.json"
PLOT = bench.HERE / "waveform.svg"
BLUE, TEAL, RUST = "#285592", "#007267", "#ae4116"
NAVY, MUTED, RULE = "#142e49", "#475d72", "#d7e1e9"
TRACKS = [
    ("CPU clock", "slow_clk", BLUE),
    ("Local clock", "ctrl_clk", BLUE),
    ("Select second", "select", BLUE),
    ("Subtract input", "ext64", BLUE),
    ("TX add", "n64", TEAL),
    ("TX subtract", "t64", RUST),
    ("Level 8 XOR", "t590", TEAL),
    ("Receive bit 0 high", "pin_xrx0_one", TEAL),
    ("Receive bit 0 low", "pin_xrx0_zero", RUST),
    ("Macro Q[31]", "out31", BLUE),
    ("Saved answer[31]", "first31", TEAL),
    ("Direct answer[0]", "second0", RUST),
]


def export(raw, report):
    if trace.payload_sha256(raw) != report["trace_payload_sha256"]:
        raise ValueError("trace differs from the measured result")
    t, signals = trace.read_raw(raw, report["stop_ps"])
    edge = report["clocks"]["bursts"][1]["cpu_edge_ps"]
    return {pin: reduce_points([[round(x-edge, 3), round(1000*v, 2)]
                                for x, v in zip(t, signals[pin], strict=True)
                                if -150 <= x-edge <= 6350])
            for _, pin, _ in TRACKS}


def render(series, report):
    """Plot time relative to the second slow edge, with data amplitudes in mV."""
    if set(series) != {p for _, p, _ in TRACKS}:
        raise ValueError("incomplete probe coverage")
    command = report["samples"][1]
    if (command["inputs"] != ["0ffffffff80000000", "1ffffffff00000001"]
            or command["outputs"] != ["7fffffff", "00000002"]):
        raise ValueError("update the waveform labels for these instructions")
    roots = report["clocks"]["bursts"][1]["fast_rise_ps"]
    dual = report["pulses"]["useful_overlap"][1]
    left, right = [roots[0]+dt for dt in dual["common_high_ps"]]
    height, width = 818, 1270
    body = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="{width}" height="{height}" role="img" aria-labelledby="title desc">',
            '<title id="title">Two instructions in one adder</title>',
            '<desc id="desc">Measured signal voltages and bus activity in the second CPU cycle. '
            'The subtraction starts before all 89 level-eight gates finish the addition.</desc>',
            '<style>text{font-family:system-ui,sans-serif}.mono{font-family:monospace}</style>']

    def label(x, y, text, color=NAVY, size=14, weight=500, align="start", mono=False):
        face = ' class="mono"' if mono else ''
        body.append(f'<text x="{x:.1f}" y="{y:.1f}" fill="{color}" text-anchor="{align}"'
                    f' font-size="{size}" font-weight="{weight}"{face}>{escape(text)}</text>')

    def box(x, y, w, h, color, r=0):
        body.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}"'
                    f' rx="{r}" fill="{color}"/>')

    def line(x1, y1, x2, y2, color=RULE, dash=None):
        pat = f' stroke-dasharray="{dash}"' if dash else ''
        body.append(f'<path d="M{x1:.2f} {y1:.2f}L{x2:.2f} {y2:.2f}" stroke="{color}"{pat}/>')

    def px(ps):
        return 290 + ps * .149

    box(0, 0, width, height, "#ffffff")
    label(22, 33, "Two instructions in one adder", size=24, weight=730)
    label(1244, 30, "SKY130 TT   ·   1.80 V   ·   25 °C   ·   Estimated wires", MUTED, 15, align="end")
    for x, color, caption in [
        (22, TEAL, "PC 0x48    ADDI   0x80000000 + (−1)       → 0x7FFFFFFF"),
        (642, RUST, "PC 0x4C    SUB    0x00000001 − 0xFFFFFFFF → 0x00000002")
    ]:
        box(x, 49, 600, 39, "#e5f4ee" if color == TEAL else "#fff0e7", 6)
        label(x+13, 74, caption, color, 16, 650, mono=True)
    label(22, 120, "Measured pin", weight=700)
    label(262, 120, "0–1.8 V", MUTED, 13, align="end")
    box(px(left), 299, px(right)-px(left), 144, "#fff0b7")
    for tick in range(0, 6001, 1000):
        line(px(tick), 129, px(tick), 743)
    for j, (stamp, action) in enumerate(zip(roots, ["1  ADDI", "2  SUB", "3  drain", "4  capture", "5  save"], strict=True)):
        line(px(stamp), 125, px(stamp), 743, "#8ea9bb", "3 4")
        label(px(stamp), 119, action, [TEAL, RUST, MUTED, BLUE, BLUE][j], 14, 650, "middle")
    label(px(6200), 119, "CPU read", NAVY, 14, 650, "middle")
    for i, (name, pin, color) in enumerate(TRACKS):
        y = 161+i*42
        label(22, y-6, name, color, 15, 670)
        label(255, y-6, pin, MUTED, 12, align="end", mono=True)
        line(px(-150), y, px(6350), y)
        points = " ".join(f"{px(time):.2f},{y-26*v/1800:.2f}" for time, v in series[pin])
        body.append(f'<polyline points="{points}" stroke="{color}" stroke-width="2.1"'
                    ' fill="none" stroke-linejoin="round" stroke-linecap="round"/>')
    line(px(6200), 126, px(6200), 741, NAVY)
    box(22, 647, 13, 15, "#fff0b7")
    label(44, 660, f'{dual["width_ps"]:.1f} ps overlap', weight=700)
    label(266, 660, "All 65 subtract TX pairs and all 89 add level-8 pairs drive the correct rails above 0.9 V.", size=15)
    for i, (name, key, color) in enumerate([("Saved ADDI", "first", TEAL), ("Direct SUB", "second", RUST)]):
        y = 677 + i*32
        start, end = command["stable_ps"][key]
        label(22, y+14, name, color, 15, 670)
        label(255, y+14, "32 bits", MUTED, 13, align="end")
        box(px(start), y, px(min(6350, end))-px(start), 18, color, 3)
        label(px(start)-10, y+14, f"valid from {start:.1f} ps", color, 14, align="end")
    for i in [0, 1, 2, 3, 4, 5, 6.2]:
        label(px(1000*i), 761, f"{i:g}", MUTED, 14, align="middle")
    label(22, 761, "Time from issue (ns)", MUTED, 14, 650)
    line(22, 776, 1246, 776)
    label(22, 801, "The repeated subtract pulses drain the first two words. The bars show all 32 bits below 0.18 V or above 1.62 V.", MUTED, 15)
    return "\n".join([*body, "</svg>", ""])


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, nargs="?")
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    report = json.loads(REPORT.read_bytes())
    if not report["passed"]:
        raise ValueError("plot requires a passing connected transient")
    series = export(args.work/"trace.raw", report) if args.work else json.loads(DATA.read_bytes())
    body = render(series, report)
    if args.record:
        DATA.write_text(json.dumps(series, separators=(",", ":")) + "\n")
        PLOT.write_text(body)
    if json.loads(DATA.read_bytes()) != series or PLOT.read_text() != body:
        raise ValueError("stale waveform data or drawing")
    print("PASS paired waveform")


if __name__ == "__main__":
    main()
