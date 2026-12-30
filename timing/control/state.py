"""Count each mapped Ops or Fast flop once by its Q pin."""
import argparse
import json
from pathlib import Path

from map import HERE, digest


def count(path, key):
    expected = json.loads((HERE / f"{key}.json").read_text())["core"]
    if digest(path / "mapped.v") != expected["controller_sha256"]:
        raise ValueError(f"expected the archived {key} controller")
    net = json.loads((path / "mapped.json").read_text())["modules"]["rv32_surf_core"]
    q = {c["connections"]["Q"][0] for c in net["cells"].values() if "Q" in c["connections"]}
    nets = net["netnames"]
    groups = {
        "register_file": [n for n in nets if n.startswith("regs[")],
        "pc": ["imem_addr"],
        "id": ["decoded"],
        "ex": ["ex"],
        "tags": ["bypass[0].slot", "bypass[1].slot"],
        "wb": [n for n in nets if n.startswith("commit_")],
        "snapshots": ["src_a.snapshot", "src_b.snapshot"],
        "matches": ["src_a.match_q", "src_b.match_q"],
        "saved_target": ["ctrl_saved"],
        "redirect_state": ["ctrl_held", "wait_jalr", "redirect_pending"],
        "return_valid": ["arithmetic.pending", "control.adder.pending", "operations.pending", "logic_valid"],
        "scalar_banks": ["macro_tx", "arithmetic.captured"],
        "target_banks": ["ctrl_tx", "control.adder.captured"],
        "logic_banks": ["logic_tx", "operations.captured"],
        "store_data": ["store_forward", "store_word"] if key == "fast" else [],
    }
    taken = set()
    result = {}
    for role, names in groups.items():
        bits = q.intersection(b for name in names for b in nets[name]["bits"])
        if taken & bits:
            raise ValueError(f"{role} aliases an earlier role")
        result[role] = len(bits)
        taken.update(bits)
    if taken != q or len(q) != expected["flops"]:
        raise ValueError(f"unassigned storage in {key}")
    return dict(bits=result, total=len(q), controller_sha256=digest(path / "mapped.v"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ops", type=Path)
    parser.add_argument("fast", type=Path)
    args = parser.parse_args()
    data = {k: count(v, k) for k, v in vars(args).items()}
    data["script_sha256"] = digest(Path(__file__))
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
