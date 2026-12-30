"""Fixed receiver stimuli and directed local timing variations."""

import re

from bench import fixture, run
from replay import insert

COMMON = {
    "wide": dict(phase=16, width=850),
    "nominal": {},
    "short": dict(phase=116, width=100, data=270),
    "generated": dict(guard=True),
}
TYPICAL = {
    "consecutive": dict(guard=True, feedback=True, slots="10-1"),
    "early": dict(guard=True, skew=-80, wire=.95, full=False),
    "late": dict(guard=True, skew=80, wire=1.05, full=False),
    "late_fail": dict(guard=True, skew=200, wire=1.05, full=False),
    "nominal_pair": dict(slots="10", full=False, step=6),
    "wide_pair": dict(slots="10", phase=16, width=850, full=False, step=6),
    "generated_pair": dict(slots="10", guard=True, full=False, step=6),
    **{f"reset_{ps}": dict(guard=True, clip=ps, full=False, step=8) for ps in (500, 850, 1200)},
    **{f"data_{ps}": dict(guard=True, offset=ps, slots="10", full=False, step=10)
       for ps in (-200, -100, -80, 200, 400, 500, 600, 700, 800)},
    "timer": dict(slots="10", timer=True),
    "timer_shift": dict(slots="10", timer=True, offset=200, full=False),
    "slow_data": dict(slots="10", guard=True, full=False, vt_mv=25),
    "fast_data": dict(slots="10", guard=True, full=False, vt_mv=-25),
}


def variations(deck, folder, mv):
    """Move data and strobe threshold magnitudes in opposite directions."""
    cells = (folder / "hd.spice").read_text() + (folder / "extra.spice").read_text()
    commands, expected = [], {}
    for inst in ("precommit", "cg", "qa", "qb", "da", "db", "wen", "sel", "g"):
        kind = re.search(rf"^X{inst} .* (\w+)$", deck, re.M)[1]
        shift = mv * (-1 if inst in ("wen", "sel", "g") else 1)
        body = cells.split(f".subckt {kind} ", 1)[1].split(".ends", 1)[0]
        for row in body.splitlines():
            if not row.startswith("M"):
                continue
            key = f"@m.x{inst}.{row.split()[0].lower()}[delvto]"
            expected[key] = shift / (-1000 if "pfet" in row else 1000)
            commands.extend([f"alter {key} = {expected[key]}", f"print {key}"])
    if not expected:
        raise ValueError("empty variation set")
    return deck.replace(".endc", "\n".join(commands) + "\n.endc"), expected


def simulate(dest, corner, caps, settings, reuse=False):
    options = dict(settings)
    shift = options.pop("vt_mv", 0)
    timer = options.pop("timer", False)
    deck, stop = fixture(corner, caps, **options)
    if timer:
        deck = insert(deck, corner, settings)
    if shift:
        deck, expected = variations(deck, dest.parent, shift)
    if reuse:
        from bench import trace
        if deck != (dest / "run.sp").read_text():
            raise ValueError(f"{dest} deck changed")
        log = (dest / "run.log").read_text().lower()
        if "using klu" not in log or any(w in log for w in ("warning", "error", "aborted")):
            raise ValueError(f"inspect {dest}/run.log")
        t, waves = trace.read_raw(dest / "trace.raw", stop)
    else:
        t, waves = run(dest, deck, stop)
    if shift:
        actual = {p: float(v) for p, v in re.findall(r"^(@m\..+?\[delvto\])\s*=\s*(\S+)",
                                                      (dest / "run.log").read_text(), re.M)}
        if actual != expected:
            raise ValueError(f"{dest} threshold readback differs")
    return t, waves
