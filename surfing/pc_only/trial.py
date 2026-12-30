"""Emit the earlier receive and wider RF write windows for the TT boundary trial."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
WINDOWS = {"receive": ((11700, 12400), (11500, 12200)),
           "write_window": ((32100, 32800), (31800, 32650))}


def shift(model):
    """Change only the simulation window source, leaving both graphs byte-identical."""
    for name, (old, new) in WINDOWS.items():
        for level, before, after in zip((1, 0), old, new, strict=True):
            line = f"        {name} <= #{before} {level};"
            if model.count(line) != 1:
                raise ValueError(f"missing nominal {name} transition at {before} ps")
            model = model.replace(line, f"        {name} <= #{after} {level};")
    return model


def generate(out, check):
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        command = [sys.executable, "-B", HERE/"compile.py", "--out", base]
        subprocess.run(command, check=True)
        metadata = json.loads((base/"pc_only.json").read_bytes())
        models = {name: shift((base/name).read_text()) for name in metadata["models"]}
    metadata.update(windows_ps={k: values[1] for k, values in WINDOWS.items()},
                    models={name: sha256(body.encode()).hexdigest() for name, body in models.items()})
    models["pc_only.json"] = json.dumps(metadata, indent=2, sort_keys=True)+"\n"
    if not check:
        out.mkdir(parents=True, exist_ok=True)
    for name, body in models.items():
        path = out/name
        if path.is_symlink():
            raise ValueError(f"refusing linked output {path}")
        if check:
            if path.read_text() != body:
                raise ValueError(f"stale trial output {path}")
        else:
            path.write_text(body)
    print("PASS TT trial local window selection")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.out.resolve() == (HERE.parents[1]/"build/rv32_surf/pc").resolve():
        parser.error("choose an output directory separate from the nominal PC-only build")
    try:
        generate(args.out, args.check)
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
