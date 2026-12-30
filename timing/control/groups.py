"""Get all path groups from mapped Q pins and count disjoint storage roles."""


def write(path, design, fixed, ops):
    cells, nets = design["cells"], design["netnames"]
    d = {c["connections"]["D"][0]: n for n, c in cells.items() if "Q" in c["connections"]}
    q = {c["connections"]["Q"][0]: n for n, c in cells.items() if "Q" in c["connections"]}

    def group(*names):
        bits = {b for n in names for b in nets[n]["bits"] if b in q}
        return sorted(q[b] for b in bits)

    names = {}
    for name, net in nets.items():
        if not name.startswith("_"):
            for i, b in enumerate(net["bits"]):
                if b in q:
                    names[q[b]] = f"{name}[{i}]" if len(net["bits"]) > 1 else name
    groups = {
        "pc": group("imem_addr"),
        "wb": group(*(n for n in nets if n.startswith("commit_"))),
        "array": group(*(n for n in nets if n.startswith("regs["))),
        "first": group("bypass[0].slot"),
        "tags": group("bypass[0].slot", "bypass[1].slot"),
        "snapshot": group("src_a.snapshot", "src_b.snapshot"),
        "id": [q[b] for b in nets["decoded"]["bits"][-65:] if b in q],
        "target_hold": group("ctrl_saved"),
    }
    regions = ["macro", "ctrl"] + (["logic"] if ops else [])
    for key in regions:
        tx = "launch" if key == "macro" else key + "_tx"
        rx = "capture" if key == "macro" else key + "_rx"
        groups[tx] = group(key + "_tx")
        # JALR forces bit 0 low. Only bits 1..31 feed the PC.
        first = int(key == "ctrl")
        groups[rx] = [d[b] for b in nets[key + "_stored"]["bits"][first:]]
        for i, cell in enumerate(groups[rx], first):
            names[cell] = f"{rx}[{i}]"
    groups["upper"] = groups["capture"][2:]
    groups["rf"] = groups["snapshot"]
    roles = dict(array=1024, pc=32, tags=150 if ops else 212, snapshot=64,
                 launch=65, capture=32, ctrl_tx=65, ctrl_rx=31)
    if ops:
        roles.update(logic_tx=69, logic_rx=32)
    assigned = set()
    for key, count in roles.items():
        selected = set(groups[key])
        if len(selected) != count or assigned & selected:
            raise ValueError(f"unexpected {key} group of {len(selected)} flops")
        assigned.update(selected)
    roles["others"] = len(q) - len(assigned)
    with (path / "groups.tcl").open("w") as f:
        print(f"set flops {len(q)}", file=f)
        for key, values in groups.items():
            for what, pin in [("source", "CLK"), ("sink", "D"), ("result", "Q")]:
                pins = " ".join(f"{c}/{pin}" for c in values)
                print(f"set {what}({key}) [get_pins {{{pins}}}]", file=f)
        if not fixed:
            for prefix in regions[1:]:
                print(f"""set_load 0.006 [get_ports {prefix}_tx*]
set_load 0.018 [get_nets -of_objects $sink({prefix}_tx)]
set_load 0.0044 [get_nets -of_objects $result({prefix}_rx)]
set_input_transition 0.100 [get_ports {prefix}_stored*]
set_input_delay -clock clk 0 [get_ports {prefix}_stored*]
set_clock_latency [expr {{-$env(ADVANCE_PS) / 1000.0}}] $source({prefix}_tx)
set_clock_latency [expr {{$env(CAPTURE_PS) / 1000.0}}] $source({prefix}_rx)""", file=f)
    return names, roles
