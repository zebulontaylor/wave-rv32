"""Read an explored winner or a single surf_block run without executing any of its files."""

from hashlib import sha256
import json
from pathlib import Path


def load(path, digest=None):
    data = path.read_bytes()
    if digest is not None and sha256(data).hexdigest() != digest:
        raise ValueError(f"stale {path.name}")
    return json.loads(data)


def selected(execution, manifest):
    root = Path(execution)
    outer = run = load(root / "run.json")
    ranked = None
    choice = None
    if outer.get("exploration"):
        stages = outer["stages"]
        stage, = (s for s in stages.values() if "choice_sha256" in s)
        choice = load(root / "choice.json", stage["choice_sha256"])
        winner = choice["winner"]
        if Path(winner).name != winner or winner in ("", ".", ".."):
            raise ValueError("invalid trial name")
        ranking = load(root / "ranking.json", stages["graph"]["ranking_sha256"])
        key = choice["graph_sha256"]
        if key not in ranking["ranking"] or not ranking["candidates"][key]["feasible"]:
            raise ValueError("selected graph is outside the feasible ranking")
        ranked = ranking["candidates"][key]
        root = root / "trials" / winner
        run = load(root / "run.json", choice["run_sha256"])
        if (choice["policy_sha256"] != run["policy_sha256"]
                or choice["snapshot_sha256"] != stages["policy"]["snapshot_sha256"]):
            raise ValueError("trial policy or compiler snapshot changed")

    info = run["stages"]["graph"]
    if info["status"] != "pass" or not info["proof"] or info["proof"] == "failed":
        raise ValueError("a successful compiler graph proof is required")
    if load(root / "manifest.json", info["manifest_sha256"]) != manifest:
        raise ValueError("wrong execution manifest")
    graph = load(root / "logic" / (manifest["top"] + ".json"), info["file_sha256"])
    report = load(root / "mapping.json", info["mapping_sha256"])
    key = sha256(json.dumps(graph, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    records = [outer, run, report] + ([choice] if choice else [])
    if any(record["graph_sha256"] != key for record in records):
        raise ValueError("execution and selected graph disagree")
    if info["selected"] != report["selected"] or info["proof"] != report["proof"]:
        raise ValueError("wrong mapping report")
    if ranked and (ranked["mapping_sha256"] != info["mapping_sha256"]
                   or ranked["manifest_sha256"] != info["manifest_sha256"]
                   or ranked["data_cells"] != len(graph["nodes"])
                   or ranked["depth"] != graph["depth"]):
        raise ValueError("graph differs from ranked candidate")
    return graph, report, dict(winner=choice["winner"] if choice else report["selected"],
                               graph_sha256=key, mapping_sha256=info["mapping_sha256"],
                               source_file_sha256=info["file_sha256"], source_proof=info["proof"])
