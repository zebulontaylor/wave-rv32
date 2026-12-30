"""Measure source-logic coverage, pulse cell costs and RF input alignment."""

from collections import Counter, defaultdict
from pathlib import Path
import json
import re
import subprocess
import tempfile

from compile import HERE, REGIONS
from frontend import check_wave
from surfing.energy import calibration


def count(cells, allowed):
    counts = Counter(c["type"] for c in cells.values())
    other = counts.keys() - check_wave.GATES - allowed
    if other:
        raise ValueError(f"unaccounted cells {other}")
    return Counter({k: counts[k] for k in sorted(check_wave.GATES) if counts[k]})


def coverage(directory, ports):
    """Use identical Yosys technology mapping inside and outside the pulse regions."""
    top = "rv32_state_cut"
    pulse_modules = {"rv32_cut_primary", "rv32_cut_bridge", "rv32_cut_hold", "rv32_cut_return"}
    with tempfile.TemporaryDirectory() as temp:
        native, plain = Path(temp)/"native.json", Path(temp)/"plain.json"
        # Mirror check_wave.elaborate. Preserve the pulse boundaries so that
        # logic cannot be merged across a transmitter or receiver.
        script = (f"hierarchy -check -top {top}; blackbox {' '.join(sorted(pulse_modules))}; "
                  "proc; flatten -noscopeinfo; check -assert; opt_dff -keepdc; techmap; "
                  f'opt_expr -keepdc; opt_clean; check -assert; write_json "{native}"; '
                  f'dffunmap; opt_clean; write_json "{plain}"')
        subprocess.run(["yosys", "-q", "-f", "verilog -sv -noautowire", "-p", script,
                        HERE/"core.sv", directory/"state_cut_graph.sv", HERE/"step.sv"], check=True)

        def boundary(path, storage):
            cells = json.loads(path.read_bytes())["modules"][top]["cells"]
            if sum(c["type"] in storage for c in cells.values()) != 1022:
                raise ValueError("incorrect CPU state width")
            return count(cells, pulse_modules | storage)

        native_gates = boundary(native, {"$_SDFF_PP0_", "$_SDFFE_PP0P_"})
        plain_gates = boundary(plain, {"$_DFF_P_"})

    def logic(kind):
        module = check_wave.elaborate("rv32_cut_"+kind, REGIONS)
        return count(module["cells"], {"$_DFF_P_"})

    primary, wb = logic("ports" if ports else "full"), logic("writeback")
    rf = logic("read") if ports else Counter()
    covered = sum((primary+wb).values())
    denominators = [covered+sum((rf+outer).values()) for outer in (native_gates, plain_gates)]
    return dict(primary=primary, writeback=wb, ordinary_reads=rf, boundary=native_gates,
                boundary_explicit_reset_enable=plain_gates, covered=covered,
                native_total=denominators[0], explicit_total=denominators[1],
                native_pct=round(100*covered/denominators[0], 3),
                explicit_pct=round(100*covered/denominators[1], 3))


def rf_prefix(graph):
    """Count private alignment relays before any split on a register launch bit."""
    users = defaultdict(list)
    for node in graph["nodes"]:
        for pin in node["args"]:
            users[pin].append(node)
    for terminal in graph["outputs"]:
        users[terminal].append(None)
    counts = Counter()
    for index, bit in enumerate(graph["launch"]):
        if not bit.startswith("regs["):
            continue
        sinks = users[index]
        depth = 0
        while len(sinks) == 1 and sinks[0] and sinks[0]["op"] == "sbuf":
            depth += 1
            sinks = users[sinks[0]["id"]]
        counts[depth] += 1
    return dict(sorted(counts.items()))


def footprint(graphs):
    """Count data and boundary cells only. No assist tree is implied by a delay model."""
    family = HERE.parents[2]/"wave-physical/surfing"
    data = Counter(n["op"] for g in graphs for n in g["nodes"])
    io = dict(surf_tx=len(graphs[0]["inputs"])+len(graphs[2]["inputs"]), surf_rx=33)
    areas = {}
    for cells, source in ((data, "cell_shrink/folded.lef"), (io, "autocell/narrow.lef")):
        lef = (family/source).read_text()
        for name, count in cells.items():
            macro = lef.split(f"MACRO {name}\n", 1)[1].split(f"END {name}\n", 1)[0]
            width, height = re.search(r"SIZE ([\d.]+) BY ([\d.]+)", macro).groups()
            areas[name] = round(count*float(width)*float(height), 4)
    coeff, _, digest = calibration()
    cells = dict(data, **io)
    weighted = sum(coeff[k]*n for k, n in cells.items())
    return dict(data_cells=sum(data.values()), by_cell=cells,
                area_um2=areas, subtotal_um2=round(sum(areas.values()), 4),
                probe_sha256=digest, cell_weight_pj=round(weighted/1000, 3),
                rf_alignment_depths=rf_prefix(graphs[0]))
