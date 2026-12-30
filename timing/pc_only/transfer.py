"""Prove each stored-bit transfer and every exposed output for an arbitrary state."""
import json


BANKS = {"execute_pc": 30, "execute_regs": 992, "commit_insn": 32, "effects": 134,
         "commit_data": 32, "armed": 1, "accepted": 1, "done": 1}


def cut(net, kind, banks):
    # All latches sample the same arbitrary Q vector. One step is a single
    # transparent update, not a clock or an entire pulse. PC D is checked
    # unconditionally. Repeated updates therefore also agree at fixed point.
    nets = net["netnames"]
    cells = net["cells"]
    state = []
    for key, width in banks.items():
        bits = nets[key]["bits"]
        if len(bits) != width:
            raise ValueError(f"missing {key} state")
        state.extend(bits)
    if len(set(state)) != len(state):
        raise ValueError("state alias")
    pc = set(state[:banks["execute_pc"]])
    new = {}
    first = max(b for net in nets.values() for b in net["bits"] if isinstance(b, int)) + 1
    for name, cell in list(cells.items()):
        op = cell["type"]
        if op not in ("$_DLATCH_P_", "$_DLATCH_N_", "$_DFF_P_"):
            continue
        p = cell["connections"]
        q, = p["Q"]
        d, = p["D"]
        if q in new or (q in pc) != (op == "$_DFF_P_"):
            raise ValueError(f"unexpected state bit {name}")
        if q in pc:
            if p["C"] != net["ports"]["clk"]["bits"]:
                raise ValueError("PC clock changed")
            new[q] = d
            del cells[name]
        else:
            y = first + len(new)
            a, b = (q, d) if op == "$_DLATCH_P_" else (d, q)
            new[q] = y
            cell.update(type="$_MUX_", connections=dict(A=[a], B=[b], S=p["E"], Y=[y]),
                        port_directions=dict(A="input", B="input", S="input", Y="output"))
    if new.keys() != set(state):
        raise ValueError(f"unexpected storage in {kind}")
    for name, direction, bits in (("prior", "input", state),
                                  ("following", "output", [new[b] for b in state])):
        net["ports"][name] = dict(direction=direction, bits=bits)
        nets[name] = dict(hide_name=0, bits=bits, attributes={})
    return dict(modules={kind: net})


def prove(out, lib, src, top, run, banks=BANKS):
    (out / "macros.sv").write_text((out / "cells.sv").read_text().split("// Replace the inferred RF")[0])
    (out / "cut.ys").write_text(f"""read_verilog -sv macros.sv "{src}"
hierarchy -check -top {top}
proc
flatten
expose -evert -sep _ t:rv32_pc_primary t:rv32_pc_return
opt
techmap
opt
dffunmap
write_json gold.json
design -reset
read_liberty -ignore_miss_func -ignore_miss_data_latch "{lib}"
read_verilog mapped.v
hierarchy -check -top {top}
proc
flatten
opt
techmap
opt
write_json gate.json
""")
    run(["yosys", "-s", "cut.ys"], out, "cut.log")
    for label in ("gold", "gate"):
        net = json.loads((out / f"{label}.json").read_text())["modules"][top]
        (out / f"{label}-cut.json").write_text(json.dumps(cut(net, label, banks)))
    (out / "prove.ys").write_text("""read_json gold-cut.json
read_json gate-cut.json
miter -equiv -flatten gold gate check_transfer
hierarchy -check -top check_transfer
opt_clean
check -assert
sat -verify -prove trigger 0 check_transfer
""")
    log = run(["yosys", "-s", "prove.ys"], out, "prove.log")
    if "SAT proof finished - no model found: SUCCESS!" not in log:
        raise ValueError("missing SAT certificate")
