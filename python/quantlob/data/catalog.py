"""The data center: one row for every session of every market, installed or not. Counts and quality checks run once per file and are
kept in results/catalog.json under the file's hash, so a changed file is checked again."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .adapters import snapshot_checks
from .dataset import SEC, Dataset
from .markets import MISSING, ROOT, Session, Universe
from .quality import audit

STORE = ROOT / "results/catalog.json"


def describe(s: Session, sha: str) -> dict:
    d = Dataset.load(s.file, mmap=True)
    ev = d.events
    a = audit(d, snapshot_checks(d.name) if s.source == "bitstamp" else None)
    n = {k.lower(): v for k, v in a["types"].items()}
    return dict(sha=sha, name=d.name, events=len(ev), orders=n["add"], trades=int(np.count_nonzero(np.diff(ev["ts"][(ev["type"] == 4) | (ev["type"] == 5)]) > 0) + 1) if n["execute"] + n["trade"] else 0, counts=n,
                minutes=(int(ev["ts"][-1]) - int(ev["ts"][0])) / 60 / SEC, bytes=s.file.stat().st_size, source_text=d.source, t0=d.t0, t1=d.t1,
                qa=a["worst"], checks=a["rows"], per_minute=a["per_minute"].tolist(), gap_hist=dict(hist=a["gap_hist"]["hist"].tolist(), edges=a["gap_hist"]["edges"].tolist()), types=a["types"])


def catalog(u: Universe | None = None, log=print) -> dict:
    u = u or Universe()
    old = json.loads(STORE.read_text()) if STORE.exists() else {}
    jobs = [(m, s) for m in u.markets for s in u.sessions(m)]

    def row(x):
        m, s = x
        sha, key = s.info["sha"], s.file.stem
        if old.get(key, {}).get("sha") == sha:
            return key, old[key]
        r = describe(s, sha)
        log(f"  {key}: {r['events']:,} events, quality {r['qa']}", flush=True)
        return key, r
    with ThreadPoolExecutor(3) as ex:
        rows = dict(ex.map(row, jobs))
    STORE.parent.mkdir(exist_ok=True)
    STORE.write_text(json.dumps(rows, separators=(",", ":"), default=float))
    return rows


def center(u: Universe, rows: dict) -> list[dict]:
    """Markets with their sessions, as the data center shows them. A market without data is listed with the command that installs it."""
    out = []
    for m in u.markets:
        have = u.sessions(m)
        out.append(dict(symbol=m.symbol, name=m.name, venue=m.venue, group=m.group, asset=m.asset, status=u.status(m), sources=list(m.sources),
                        get=[u.source_info[s]["get"].format(day="2025-12-08", symbol=m.symbol, pair=m.symbol.lower()) for s in m.sources] if u.status(m) == MISSING else [],
                        sessions=[{k: v for k, v in rows[s.file.stem].items() if k not in ("checks", "per_minute", "gap_hist", "types")} | dict(source=s.source, day=s.day, key=s.file.stem, study=m.study_name(s.source), license=u.source_info[s.source]["license"], source_name=u.source_info[s.source]["name"]) for s in have]))
    return out
