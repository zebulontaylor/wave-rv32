"""Emit a continuous dual-rail event model with one assist pulse per graph level."""

import argparse
from collections import defaultdict
import json
from pathlib import Path

from generate import HERE, binding, functions, gate, outputs


FIT = HERE.parents[2] / "wave-eda/surfing/transfer/backannotate"
BUILD = HERE.parents[1] / "build/rv32_surf"
VARIANTS = {recipe.stem: recipe for recipe in sorted((HERE / "profiles").glob("*.json"))}


def recipe(name):
    options = json.loads(VARIANTS[name].read_text())
    return FIT / options.pop("profile"), options


def checked(graph, profile):
    if profile["graph_sha256"] != binding(graph):
        raise ValueError("delay profile belongs to another graph")
    if not profile["source"].strip() or len(profile["levels"]) != graph["depth"]:
        raise ValueError("missing timing source or graph level")

    def times(*values):
        if any(type(x) is not int or x <= 0 for x in values):
            raise ValueError("expected positive integer picoseconds")
        return values

    period, latency, launch, read = times(*(profile[key] for key in
                                         ("period_ps", "latency", "input_ps", "receiver_ps")))
    prev, end = times(*profile["tx_ps"])
    if (not end-period < launch < prev < end or prev >= period
            or not 1 < end-prev < period-1):
        raise ValueError("transmitter crosses a launch data change")
    stages = []
    for i, row in enumerate(profile["levels"], 1):
        a, b = times(*row["assist_ps"])
        r, f = times(*row["pulse_ps"])
        start = max(prev, a)
        stop = min(end, b)
        dr, df = r-start, f-stop
        width = stop-start
        if not (end-period < a < b < prev+period and b-a < period and
                0 < dr < width and 0 < df < period-width and 1 < f-r < period-1):
            raise ValueError(f"level {i} lacks an isolated inertial pulse")
        stages.append((a, b, r, f, dr, df))
        prev, end = r, f
    if not prev < read < latency * period < read + period:
        raise ValueError("receiver update misses or overtakes capture")
    return stages


def overlap(graph, profile):
    """Find a sample where the largest number of consecutive waves is active."""
    arithmetic = sorted({g["level"] for g in graph["nodes"] if g["op"] != "sbuf"})
    period = profile["period_ps"]
    tx_start, tx_end = profile["tx_ps"]
    best = None
    # Keep the sample inside the launch clock so issued[age] still
    # identifies the wave at each chosen arithmetic level.
    for sample in range(tx_start + 1, min(tx_end, period)):
        active = [0]
        reserve = min(sample - tx_start, tx_end - sample)
        for age in range(1, profile["latency"]):
            t = sample + age * period

            def slack(level):
                start, stop = profile["levels"][level-1]["pulse_ps"]
                return min(t - start, stop - t)

            margin, index = max(((slack(i), i) for i in arithmetic), default=(0, 0))
            if margin <= 0:
                break
            active.append(index)
            reserve = min(reserve, margin)
        candidate = len(active), reserve, sample, active
        if best is None or candidate > best:
            best = candidate
    if not best or (best[0] < 2 and profile["latency"] > 1):
        raise ValueError("no overlapping arithmetic wave during TX")
    return best[2], best[3]


ROOT = """    logic [{depth}:0] expected = '0;
`ifdef RV32_SUPPRESS_IDLE
    // The enable is transparent only during the low phase. Qualify
    // the source edge once, before transport down the timing spine.
    logic enabled;
    integer slots = 0, sent = 0;
    wire expected_fire = launch && !reset;
    always_latch if (!clk) enabled <= expected_fire;
    wire root = clk && enabled;
    initial $display("SURF_SUPPRESS_IDLE");
    always @(posedge clk) begin
        if (enabled !== expected_fire) $fatal(1, "unstable assist enable");
        slots <= slots + 1;
    end
    always @(posedge root) sent <= sent + 1;
    final $display("SURF_ROOT slots=%0d pulses=%0d", slots, sent);
`else
    wire expected_fire = 1'b1;
    wire root = clk;
`endif
"""


def _boundary(period, high, setup, capture, visible):
    if not (0 < capture < high < period and 0 < setup < period-high and capture < visible < period):
        raise ValueError("single-cycle clock phases are inconsistent")
    # Probe the external data during the low phase. The graph launches
    # on the external edge and the local return clock arrives later.
    return f"""
    logic probe, primed = 0, capture_valid;
    logic [65:0] early;
    wire [65:0] request = reset || !launch ? 66'd0 : {{launch, sub, b, a}};
    wire #{capture} capture_clock = clk;
    always @(negedge clk) begin
        if (previous != 0 && $time - previous != {high})
            $fatal(1, "wrong clock high time");
        probe <= #{period-high-setup} 1'b1;
        probe <= #{period-high-setup+1} 1'b0;
    end
    always @(posedge probe) begin
        early <= request;
        primed <= 1;
    end
    always @(posedge clk) begin
        if (primed && request !== early)
            $fatal(1, "request changed between setup probe and launch");
        capture_valid <= !reset && issued[LATENCY-1];
    end
    always @(posedge capture_clock) begin
        valid <= #{visible-capture} capture_valid;
        result <= #{visible-capture} capture_valid ? receiver : 32'd0;
    end
"""


def emit(graph, p, *, idle_option=False, single_clock=None):
    boundary = ""
    capture_data = ("valid <= !reset && issued[LATENCY-1];\n"
                    "        result <= !reset && issued[LATENCY-1] ? receiver : 32'd0;")
    if single_clock:
        boundary = _boundary(*single_clock)
        period, _, _, capture, _ = single_clock
        if not capture < p["receiver_ps"]:
            raise ValueError("the next receiver update overtakes capture")
        projected = p["period_ps"] != period or p["latency"] != 1
        label = "Single-clock projection of " if projected else ""
        p = dict(p, period_ps=period, latency=1, source=label + p["source"])
        capture_data = "// The local capture clock samples the return."
    stages = checked(graph, p)
    sample, active = overlap(graph, p)
    period = p["period_ps"]
    latency = p["latency"]
    delay = p["receiver_ps"] - stages[-1][2]
    last = len(graph["nodes"]) + 64
    depth = len(stages)
    root = (ROOT.format(depth=depth) if idle_option else "") + boundary
    launch_comment = ("// Data and validity use the ungated processor clock." if idle_option else
                      "// All clocks fire TX, including bubbles. Only the tag pipeline\n"
                      "        // controls which captured word the processor can consume.")
    lines = [f"""`timescale 1ps/1fs

// Generated by surfing/exec/pulses.py. Timed simulation only.
// Graph SHA256 {p['graph_sha256']}
// Timing from {' '.join(p['source'].splitlines())}
module rv32_surf_exec #(parameter integer LATENCY = {latency}) (
    input wire clk, reset, launch, sub,
    input wire [31:0] a, b,
    output logic valid,
    output logic [31:0] result
);
    localparam integer PERIOD_PS = {period};
    logic [64:0] word;
    logic [LATENCY-1:0] issued;
    logic [31:0] receiver;
    logic [{depth}:0] assist = '0;
    logic [{depth}:0] observe = '0, spacer = '0;
    logic inspect = 0, reported = 0;
    wire [{last}:0] t, f;
    wire [{last}:65] dt, df;
    wire [31:0] sum_t, sum_f;
    time previous = 0;
{root}
    initial if (LATENCY != {latency}) $fatal(1, "LATENCY differs from timing profile");

    always @(posedge clk) begin
        if (previous != 0 && $time - previous != PERIOD_PS)
            $fatal(1, "clock period differs from timing profile");
        previous = $time;

        {launch_comment}
        word <= #{p['input_ps']} (reset || !launch) ? 65'd0 : {{sub, b, a}};
        issued <= reset ? '0 : (issued << 1) | launch;
        {capture_data}

        // Nonblocking transport events keep older assists in flight.
        inspect <= #{sample} 1'b1;
        inspect <= #{sample+1} 1'b0;"""]
    assists = []
    for i, (a, b, r, f, _, _) in enumerate([(*p["tx_ps"], *p["tx_ps"], 0, 0), *stages]):
        if idle_option:
            lines.append(f"        expected[{i}] <= #{(r+f)//2-1} expected_fire;")
        for signal, on, off in (("assist", a, b),
                                ("observe", (r+f)//2, (r+f)//2+1),
                                ("spacer", (f+r+period)//2, (f+r+period)//2+1)):
            dest = assists if idle_option and signal == "assist" else lines
            dest += [f"        {signal}[{i}] <= #{on} 1'b1;",
                     f"        {signal}[{i}] <= #{off} 1'b0;"]
    if idle_option:
        lines += ["    end", "", "    always @(posedge root) begin", *assists]
    lines += ["    end", "", "    assign t[64:0] = assist[0] ? word : 65'd0;",
              "    assign f[64:0] = assist[0] ? ~word : 65'd0;", "", *functions(graph)]
    levels = defaultdict(list)
    for node in graph["nodes"]:
        levels[node["level"]].append(node)
    spans = {}
    for i in range(depth+1):
        lo, hi = 0, 64
        if i:
            group = levels[i]
            lo, hi = group[0]["id"], group[-1]["id"]
            dr, df = stages[i-1][-2:]
            lines.append("")
            lines.extend(map(gate, group))
            lines += [f"    for (genvar j = {lo}; j <= {hi}; j++) begin : level_{i}",
                      f"        assign #({dr}, {df}) t[j] = dt[j] & assist[{i}];",
                      f"        assign #({dr}, {df}) f[j] = df[j] & assist[{i}];",
                      "    end"]
        span = f"[{hi}:{lo}]"
        spans[i] = span
        lines.append(f"    always @(posedge observe[{i}])")
        if idle_option:
            lines += [f"        if (expected[{i}] === 1'b0) begin",
                      f"            if ((t{span} | f{span}) !== '0)",
                      f'                $fatal(1, "level {i} fired on idle request");',
                      f"        end else if (expected[{i}] !== 1'b1 || (t{span} ^ f{span}) !== '1)"]
        else:
            lines.append(f"        if ((t{span} ^ f{span}) !== '1)")
        lines += [f'            $fatal(1, "level {i} lacks a one-hot pulse");',
                  f"    always @(posedge spacer[{i}])",
                  f"        if ((t{span} | f{span}) !== '0)",
                  f'            $fatal(1, "level {i} failed to reset");']
    labels = ",".join(map(str, active))
    # A tail can still be active when the oldest word reaches RX. The
    # level model has a single TX rise and a single RX rise for all bits.
    early = sum(p["tx_ps"][0] + age*period < stages[-1][2] for age in range(len(active)))
    lines += ["", "    always @(posedge inspect) begin",
              f"        if (!reported && (&issued[{len(active)-1}:0]) === 1'b1 && (|word) === 1'b1) begin"]
    for level in active:
        span = spans[level]
        lines += [f"            if ((t{span} ^ f{span}) !== '1)",
                  f'                $fatal(1, "incomplete overlapping wave on level {level}");']
    marker = "SURF_SINGLE" if latency == 1 else "SURF_OVERLAP"
    lines += [f'            $display("{marker} time_ps=%0d words={len(active)} '
              f'phase_ps={sample} levels={labels} tx=%h", $time, word);']
    if idle_option:
        lines.append(f'            $display("SURF_PRE_RX pre_rx_words={early}");')
    lines += ["            reported = 1;", "        end", "    end", "",
              *outputs(graph),
              "    for (genvar j = 0; j < 32; j++) begin : receive",
              "        always @(posedge sum_t[j] or posedge sum_f[j])",
              f"            receiver[j] <= #{delay} sum_t[j];",
              "    end", "endmodule", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=VARIANTS, help="stage a fitted implementation for CAE")
    parser.add_argument("--profile", type=Path, help="override the delay profile")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--idle-option", action="store_true",
                        help="allow RV32_SUPPRESS_IDLE to qualify the assist root")
    parser.add_argument("--single-clock", type=int, nargs=5,
                        metavar=("PERIOD", "HIGH", "SETUP", "CAPTURE", "VISIBLE"),
                        help="single-cycle boundary timings in ps")
    args = parser.parse_args()
    if args.variant:
        default, options = recipe(args.variant)
        output = args.out or BUILD / f"rv32_surf_{args.variant}.sv"
    else:
        default, options = HERE / "timing.json", {}
        output = args.out or HERE / "rv32_surf_pulses.sv"
    profile = args.profile or default
    text = profile.read_text()
    files = {}
    if args.variant:
        files[output.parent / f"{args.variant}_profile.json"] = text
    sources = {profile.resolve(), (HERE / "graph.json").resolve()}
    paths = [output, *files]
    if (len(set(paths)) != len(paths)
            or any(p.is_symlink() or p.resolve() in sources for p in paths)):
        parser.error("outputs must be distinct regular files separate from inputs")
    settings = dict(options)
    if args.idle_option:
        settings["idle_option"] = True
    if args.single_clock:
        settings["single_clock"] = args.single_clock
    files[output] = emit(json.loads((HERE / "graph.json").read_text()), json.loads(text), **settings)
    for path, body in files.items():
        if args.check:
            if path.read_text() != body:
                raise SystemExit(f"stale {path}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)


if __name__ == "__main__":
    main()
