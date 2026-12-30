"""Regenerate a named RV32 transistor deck and optionally compare its new transient."""

from argparse import ArgumentParser
from pathlib import Path
import subprocess
import sys

from report import CHALLENGE, GRAPH, HERE, PHYSICAL, RUNS, design, digest, read, require
import startup
from surfing.extracted.run import simulate
from surfing.tile import trace


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("case", choices=sorted(read(HERE / "summary.json")["runs"]))
    p.add_argument("out", type=Path, help="fresh working directory")
    p.add_argument("--route", type=Path, help="audited registered route for extracted cases")
    p.add_argument("--stage", action="store_true", help="only generate the deck and compare hashes")
    args = p.parse_args()
    row = read(RUNS / args.case / "results.json")
    annotation = row["annotation"]
    extracted = annotation["mode"] == "extracted"
    if extracted != bool(args.route):
        p.error("supply --route only for extracted cases")
    work = args.out.resolve()
    work.mkdir(parents=True)
    burst = args.case.split("-")[-1]
    vectors = HERE / (burst + ".hex")
    if burst == "challenge":
        vectors = CHALLENGE
    if burst == "pair":
        vectors = work / "pair.hex"
        vectors.write_text("".join((HERE / "cpu.hex").read_text().splitlines(True)[:2]))
    out = work / "simulation"
    source = row["source"]
    cmd = [sys.executable, "-B", "-m", "surfing.compile_io", GRAPH, vectors, "--out", out,
           "--corner", row["corner"], "--period", str(source["period_ps"]),
           "--high-ps", str(row["high_ps"]), "--phase-ps", str(row["data_offset_ps"]),
           "--capture", str(row["cycles"]), "--read-after-capture", str(row["read_delay_ps"])]
    if burst in ("pair", "control"):
        cmd += ["--drain", "1"]
    if extracted:
        cmd += ["--route", args.route.resolve()]
    # SPEF contains a run date. Compare the generated resistor and capacitor
    # network in the actual deck, before spending time on a new transient.
    rc = subprocess.run(cmd + ["--stage"], cwd=PHYSICAL).returncode
    if rc:
        return rc
    require(digest(out / "run.sp") == row["deck_sha256"], "generated deck differs")
    for name, expected in row["includes_sha256"].items():
        require(digest(out / name) == expected, f"different {name}")
    if not args.stage:
        simulate(out)
        rc = subprocess.run(cmd + ["--measure-only"], cwd=PHYSICAL).returncode
        if rc not in (0, 1):
            return rc
        result = read(out / "results.json")
        errors = result["errors"].copy()
        if startup.initial_port(row["errors"]):
            # The strict check stops at the first failing member of an unordered set.
            # Compare every startup crossing before accepting a different first pin.
            t, v = trace.read_raw(out / "trace.raw", source["stop_ps"])
            d = design(result, read(GRAPH))
            initial = startup.observe(d, t, v)
            require(read(RUNS / args.case / "startup.json") == initial, "startup data differ")
            startup.replay(d, initial)
            errors["capture"] = row["errors"]["capture"]
        require(rc == int(not row["passed"]) and row["errors"] == errors,
                "electrical verdict differs")
        require(result["samples_sha256"] == row["samples_sha256"], "transient differs")
    print("Matched", args.case, "deck" if args.stage else "deck and samples")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
