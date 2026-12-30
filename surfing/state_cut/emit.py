"""Emit one settled or nominal pulse network, preserving the compiler's rail equations."""

from collections import defaultdict
from itertools import groupby
from surfing.lower.prove import EQUATIONS, validate
from surfing.lower.pipeline import digest

HALF = 20_000
PITCH = 112
WIDTH = 270
TAIL = 24
RX = 100


def bridge():
    """Relay the 101 non-memory outputs from the first graph to the capture edge."""
    n = 101
    nodes = [dict(id=i, args=[i-n], op="sbuf", level=i//n, invert=[False])
             for i in range(n, (TAIL+1)*n)]
    graph = dict(name="rv32_cut_bridge", launch=[f"in[{i}]" for i in range(n)],
                 capture=[f"out[{i}]" for i in range(n)], inputs=list(range(n)),
                 nodes=nodes, depth=TAIL, output_invert=[False]*n,
                 outputs=list(range(TAIL*n, (TAIL+1)*n)))
    validate(graph)
    return graph


def pins(stem, bits):
    """Pack pins least significant first and compress consecutive runs."""
    groups = groupby(enumerate(bits), key=lambda item: (item[1][0], item[1][1]-item[0]))
    ranges = []
    for (rail, _), items in groups:
        run = [item[1][1] for item in items]
        high = f"{run[-1]}:" if len(run) > 1 else ""
        ranges.append(f"{rail}{stem}[{high}{run[0]}]")
    return "{" + ", ".join(reversed(ranges)) + "}"


def connections(level, nodes):
    """Vectorize gates of one kind without changing their operand order or polarity."""
    by_op = defaultdict(list)
    for node in nodes:
        by_op[node["op"]].append(node)
    for op, group in by_op.items():
        for start in range(0, len(group), 128):
            block = group[start:start+128]
            yield f"    if (1) begin : bank_{level}_{op}_{start}"
            for j in range(len(block[0]["args"])):
                for rail in "tf":
                    bits = [(("f" if rail == "t" else "t") if g["invert"][j] else rail,
                             g["args"][j]) for g in block]
                    yield (f"        wire [{len(block)-1}:0] {'abc'[j]}{rail} = "
                           f"{pins(level-1, bits)};")
            for rail, eq in zip(("dt", "df"), EQUATIONS[op]):
                targets = pins(level, [(rail, g["id"]) for g in block])
                yield f"        assign {targets} = {eq};"
            yield "    end"


def assist(level, rise, high, low, timed):
    size = high-low+1
    if timed:
        # Ignore initialization X to 0. The first real falling edge follows reset.
        start = rise - PITCH - 10 if level else rise
        stop = rise - PITCH + WIDTH if level else rise + WIDTH
        yield f"    logic assist_{level} = 0;"
        yield "    always @(negedge clk) if ($time != 0) begin"
        yield f"        assist_{level} <= #{start} 1;"
        yield f"        assist_{level} <= #{stop} 0;"
        yield "    end"
        yield "    always @(negedge clk) if ($time != 0) begin"
        yield f"        #{rise+WIDTH//2};"
        yield f"        if ((t{level} ^ f{level}) !== '1)"
        yield f'            $fatal(1, "%m non-one-hot rail at level {level}");'
        yield f"        #{WIDTH};"
        yield f"        if ((t{level} | f{level}) !== '0)"
        yield f'            $fatal(1, "%m missing spacer at level {level}");'
        yield "    end"
    for rail in "tf":
        pulse = f"d{rail}{level}"
        if timed:
            pulse += f" & {{{size}{{assist_{level}}}}}"
        delay = f"#{PITCH} " if level and timed else ""
        yield f"    assign {delay}{rail}{level} = {pulse};"


def network(g, timed):
    validate(g)
    tape = g["name"] == "rv32_cut_bridge"
    primary = g["name"] in ("rv32_cut_full", "rv32_cut_ports")
    depth = g["depth"]
    first = HALF - WIDTH//2 - PITCH*(depth + (TAIL if primary else 0))
    if first <= 320 or g.get("capture_lead") or g.get("input_bits"):
        raise ValueError("need a single transmitter per launch bit and aligned outputs")
    n = len(g["inputs"])
    yield f"// {g['name']} SHA256 {digest(g)}"
    if tape:
        yield "module rv32_cut_bridge (input wire clk, input wire [100:0] in_t, in_f,"
        yield "                       output wire [100:0] one, zero);"
        yield "    wire [100:0] t0 = in_t, f0 = in_f;"
    else:
        if primary:
            yield "module rv32_cut_primary (input wire clk, input wire [29:0] pc,"
            yield "    input wire [31:0] insn, input wire [991:0] regs, output wire [133:0] one, zero);"
            if g["name"] == "rv32_cut_ports":
                yield "    wire [31:0] left, right;"
                yield "    rv32_cut_read ports (.regs, .rs1(insn[19:15]), .rs2(insn[24:20]), .left, .right);"
                word = "{right, left, insn, pc}"
            else:
                word = "{regs, insn, pc}"
        else:
            yield "module rv32_cut_return (input wire clk, load, input wire [31:0] result, response,"
            yield "                       output wire [31:0] one, zero);"
            word = "{response, result, load}"
        yield f"    wire [{n-1}:0] t0, f0, dt0, df0;"
        yield f"    assign dt0 = {word};"
        yield "    assign df0 = ~dt0;"
        yield from assist(0, first, n-1, 0, timed)
    for level, items in groupby(g["nodes"], key=lambda node: node["level"]):
        nodes = list(items)
        high, low = nodes[-1]["id"], nodes[0]["id"]
        yield f"    wire [{high}:{low}] t{level}, f{level}, dt{level}, df{level};"
        yield from connections(level, nodes)
        yield from assist(level, first + level*PITCH, high, low, timed)
    for out, rails in (("one", "tf"), ("zero", "ft")):
        bits = [(rails[inv], wire) for inv, wire in zip(g["output_invert"], g["outputs"])]
        yield f"    assign {out} = {pins(depth, bits)};"
    yield "endmodule"


def emit(graphs, timed):
    lines = ["`timescale 1ps/1fs", "// Generated by surfing/state_cut/compile.py."]
    if timed:
        lines += ["// Simulation only. Uncalibrated 112 ps stages with a 40 ns clock."]
    for graph in graphs:
        lines.extend(network(graph, timed))
    lines += ["module rv32_cut_hold (input wire [32:0] one, zero, output logic [32:0] held);"]
    if timed:
        lines += ["    for (genvar i = 0; i < 33; i++) begin : receive",
                  "        always @(posedge one[i] or posedge zero[i])",
                  f"            held[i] <= #{RX} one[i];", "    end"]
    else:
        lines += ["    assign held = one;"]
    return "\n".join([*lines, "endmodule", ""])
