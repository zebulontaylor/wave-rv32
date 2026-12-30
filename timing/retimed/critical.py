"""Break down the matched L1 retimed controller by start and end registers."""
import argparse
import json
import os
from pathlib import Path
import re
import tempfile

from testmap import CORNERS, HERE, digest, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("map", type=Path, help="output directory of testmap.py l1")
    path = parser.parse_args().map.resolve()
    saved = json.loads((HERE / "l1.json").read_text())
    if digest(path / "mapped.v") != saved["core"]["inputs"]["mapped.v"]:
        parser.error("expected the archived L1 retimed mapping")
    lib = Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{CORNERS[0]}.lib"
    if digest(lib) != saved["libraries"][lib.name]:
        parser.error("TT library differs")
    net = json.loads((path / "mapped.json").read_text())["modules"]["rv32_surf_core"]
    q = {c["connections"]["Q"][0]: n for n, c in net["cells"].items() if "Q" in c["connections"]}
    bits = {n: obj["bits"] for n, obj in net["netnames"].items()}
    names = {q[b]: f"{n}[{i}]" for n, row in bits.items() if not n.startswith("_")
             for i, b in enumerate(row) if b in q}
    groups = {
        "id": bits["decoded"][-65:],
        "target": bits["ex"][32:64],
        "link": bits["ex"][:32],
        "ex": bits["ex"],
        "mem": bits["bypass[1].slot"],
        "cmp": bits["src_a.match_q"] + bits["src_b.match_q"],
    }
    out = Path(tempfile.mkdtemp(prefix="critical.", dir=path))
    print(out, flush=True)
    with (out / "critical.tcl").open("w") as script:
        print(f"source {{{HERE.parent / 'surf/paths.tcl'}}}", file=script)
        for key, row in groups.items():
            for what, pin in (("source", "CLK"), ("sink", "D")):
                pins = " ".join(sorted({f"{q[b]}/{pin}" for b in row if b in q}))
                print(f"set {what}({key}) [get_pins {{{pins}}}]", file=script)
        for label, src, dst in (("decode_target", "id", "target"), ("decode_link", "id", "link"),
                                ("decode_snapshot", "id", "snapshot"), ("decode_matches", "id", "cmp"),
                                ("ex_pc", "ex", "pc"), ("capture_pc", "capture", "pc"),
                                ("tag_pc", "tags", "pc"), ("commit_pc", "wb", "pc"),
                                ("snapshot_pc", "snapshot", "pc"), ("increment", "pc", "pc"),
                                ("capture_first", "capture", "first"), ("ex_first", "ex", "first"),
                                ("wb_rf", "wb", "array"), ("mem_wb", "mem", "wb")):
            # The retimed map calls the original register-file group 'array'.
            target = "$sink(rf)" if dst == "array" else f"$sink({dst})"
            print(f"measure {label} $source({src}) {target}", file=script)
    log = run(["sta", "-threads", "1", "-no_init", "-exit", "critical.tcl"],
              out, "sta.log", TOP="rv32_surf_core", LIB=str(lib), DRIVE="1",
              **{k.upper(): str(v) for k, v in saved["settings"].items() if k.endswith("_ps")})
    if re.search("^(Error|Warning):", log, re.M):
        raise ValueError(f"diagnostics in {out / 'sta.log'}")
    rows = {}
    for line in log.splitlines():
        if line.startswith("PATH "):
            _, key, cost, hold, a, b = line.split()
            rows[key] = dict(setup_ps=int(cost), hold_ps=int(hold),
                             start=names.get(a.split("/")[0], a), end=names.get(b.split("/")[0], b))
    if len(rows) != 34:
        raise ValueError("incomplete path groups")
    print({k: r["setup_ps"] for k, r in rows.items()})
    result = dict(map_sha256=digest(path / "mapped.v"), script_sha256=digest(Path(__file__)),
                  groups_sha256=digest(path / "groups.tcl"), report_sha256=digest(out / "registers.rpt"),
                  paths=rows)
    (out / "critical.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
