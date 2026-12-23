"""From research to paper: exactly the validated configuration, and a record of what is different and why.

A strategy started with the settings of a study must run with the parameters which that study froze. Only what belongs to the
circumstances may differ, and each such difference is written down with both values. Any other difference stops the start.
"""
from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

from ..published import study_file
from ..research.experiments import Registry, engine_version, load_study

ROOT = Path(__file__).resolve().parents[3]
WINDOW = ("t_start", "t_end", "keep_features", "marks", "controls")
MAY_DIFFER = {  # path in the configuration -> why paper may use another value
    "latency": "chosen for this paper account", "fees": "fee schedule chosen for this paper account", "queue.kind": "queue model chosen for this paper account", "risk": "paper limits",
    "strategy.quote_qty": "size of one quote chosen in money", "strategy.max_depth_ticks": "how far the book is searched for a price", "seed": "random numbers of the jitter", "tick": "unit of the live feed", "price_scale": "unit of the live feed",
    "qty_scale": "unit of the live feed", "equity_interval_ns": "how often equity is written down", "impact": "impact model scales with the quote size",
}


class Modified(ValueError):
    """The configuration is not the validated one."""


def flat(c: dict, at: str = "") -> dict[str, object]:
    out: dict[str, object] = {}
    for k, v in c.items():
        p = f"{at}.{k}" if at else k
        if isinstance(v, dict):
            out |= flat(v, p)
        else:
            out[p] = v
    return out


def paper_hash(cfg: dict) -> str:
    """Hash of everything that decides, without the times of the session."""
    from ..terminal.frames import config_hash
    return config_hash({k: v for k, v in cfg.items() if k not in WINDOW})


def differences(research: dict, paper: dict) -> list[dict]:
    """What is not equal, with the reason why it may differ. `why` is None where nothing allows it."""
    a, b = flat({k: v for k, v in research.items() if k not in WINDOW}), flat({k: v for k, v in paper.items() if k not in WINDOW})
    rows = []
    for k in sorted(set(a) | set(b)):
        if a.get(k) != b.get(k):
            why = next((w for p, w in MAY_DIFFER.items() if k == p or k.startswith(p + ".")), None)
            default = (k not in a or k not in b) and not (a.get(k) or b.get(k))
            rows.append(dict(path=k, research=a.get(k), paper=b.get(k), why="written out here, left out there: both are zero" if why is None and default else why))
    return rows


def deployment(venue: str, symbol: str, family: str, cfg: dict) -> dict:
    """The chain research -> validated configuration -> paper account, for a strategy with settings of a study."""
    name = f"{venue}_{symbol.lower()}"
    doc, reg = load_study(study_file(name)), Registry()
    rec = reg.load(doc["test"]["experiments"][family])
    diff = differences(rec["config"], cfg)
    if bad := [d["path"] for d in diff if d["why"] is None]:
        raise Modified(f"these parameters are not the ones that were validated: {', '.join(bad)}")
    from ..terminal.export import experiment_card
    card = experiment_card(rec)
    return dict(study=name, experiment=rec["id"], role=rec["role"], created=rec["created"], dataset=dict(rec["dataset"]), window=rec["window"], research_engine=rec["engine"], engine=engine_version(), engine_proven=proven(rec["engine"], engine_version()),
                live_code=live_code(), research_hash=card["config_hash"], paper_hash=paper_hash(cfg), research_config=rec["config"], differences=diff, expected=dict(results=rec["results"], hours=(rec["window"][1] - rec["window"][0]) / 3.6e12, latency_ms=rec["latency_ms"], fees=rec["config"]["fees"], qty_scale=rec["config"]["qty_scale"], quote_qty=rec["config"]["strategy"]["quote_qty"]),
                primary=doc["primary"], note="These are results of the locked test of the study. Its conclusion about this market stays as it is, whatever happens here.")


def proven(a: str, b: str) -> bool:
    """Were the two engine versions shown to give identical results?"""
    import json
    p = ROOT / "tests" / "engines.json"
    known = json.loads(p.read_text())["identical"] if p.exists() else {}
    return a == b or (a in known and b in known)


@lru_cache(maxsize=1)
def live_code() -> str:
    """Hash of the live package: normalizers, paper accounts, limits."""
    h = hashlib.sha256()
    for f in sorted(Path(__file__).parent.glob("*.py")):
        h.update(f.name.encode() + f.read_bytes())
    return h.hexdigest()[:12]


__all__ = ["deployment", "differences", "paper_hash", "live_code", "Modified"]
