"""Experiment registry: every run gets an id, a full configuration and its results on disk."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import numpy as np

from ..config import QUEUE_MODELS, STRATEGIES
from ..data.dataset import Dataset
from ..sim import RunResult, run

ROOT = Path(__file__).resolve().parents[3]
KIND = {v: k for k, v in STRATEGIES.items()}
QKIND = {v: k for k, v in QUEUE_MODELS.items()}


def engine_version() -> str:
    """Hash of all C++ sources: results are only comparable when this is equal."""
    h = hashlib.sha256()
    for p in sorted((ROOT / "cpp").rglob("*.[ch]pp")):
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


ENGINES = ROOT / "tests/engines.json"


def equivalent(engine: str) -> bool:
    """Do results of `engine` still count today? Yes if it is the present engine, or if both have been proven to give the same
    bits: tests/engines.json lists the versions that reproduce the golden record and every stored experiment (`python -m quantlob prove`)."""
    now = engine_version()
    if engine == now:
        return True
    family = json.loads(ENGINES.read_text())["identical"] if ENGINES.exists() else {}
    return engine in family and now in family


def load_study(path: Path) -> dict:
    """A finished study. Rehearsals on development data are refused, so they can never be shown as test results."""
    doc = json.loads(Path(path).read_text())
    if doc.get("dry_run"):
        raise ValueError(f"{path} is a rehearsal on development data, not a study")
    return doc


class Registry:
    def __init__(self, root: Path | None = None, prefix: str = "MM"):
        self.root, self.prefix = Path(root or ROOT / "experiments"), prefix
        self.root.mkdir(parents=True, exist_ok=True)

    def ids(self) -> list[str]:
        return sorted(p.name for p in self.root.glob(f"{self.prefix}-*") if (p / "experiment.json").exists())

    def _new(self) -> Path:
        year = time.gmtime().tm_year
        n = 1 + max((int(p.name.rsplit("-", 1)[1]) for p in self.root.glob(f"{self.prefix}-{year}-*")), default=0)
        while True:
            try:
                (d := self.root / f"{self.prefix}-{year}-{n:04d}").mkdir()
                return d
            except FileExistsError:
                n += 1

    def record(self, ds: Dataset, r: RunResult, role: str, note: str = "", extra: dict | None = None, compact: bool = False) -> str:
        """`compact`: store the fingerprint of every order, fill and P&L point instead of the arrays themselves. A whole trading
        day has millions of them; the stored configuration produces them again and the fingerprint proves that they are the same."""
        d = self._new()
        c = r.config
        lat = c["latency"]
        doc = dict(id=d.name, created=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), role=role, note=note,
                   dataset=dict(name=ds.name, sha=ds.sha, source=ds.source, synthetic=ds.synthetic, events=len(ds)),
                   window=[int(r.t0), int(r.t1)], strategy=KIND[c["strategy"]["kind"]], parameters=c["strategy"],
                   latency_ms=sum(lat[k] for k in ("feed_ns", "decision_ns", "network_ns", "exchange_ns")) / 1e6, latency=lat, fees=c["fees"],
                   queue_model=QKIND[c["queue"]["kind"]], signals=c["strategy"].get("weights", {}), seed=c["seed"], engine=engine_version(),
                   config=c, results=r.metrics, stats=r.stats, **(extra or {}))
        (d / "experiment.json").write_text(json.dumps(doc, indent=1, default=float))
        if compact:
            from ..regression import fingerprint
            doc["digest"] = fingerprint(r)
            (d / "experiment.json").write_text(json.dumps(doc, indent=1, default=float))
            return d.name
        np.savez_compressed(d / "series.npz", orders=r.orders, fills=r.fills, equity=r.equity, mids_after=r.mids_after)
        return d.name

    def void(self, ids: list[str], reason: str) -> None:
        """Mark results as withdrawn. They stay on disk so the record is complete."""
        for i in ids:
            p = self.root / i / "experiment.json"
            p.write_text(json.dumps(json.loads(p.read_text()) | {"void": reason}, indent=1, default=float))

    def load(self, eid: str) -> dict:
        return json.loads((self.root / eid / "experiment.json").read_text())

    def series(self, eid: str) -> dict:
        return dict(np.load(self.root / eid / "series.npz"))

    def compare(self, ids: list[str] | None = None, keys=("pnl_net", "sharpe_session", "max_drawdown", "fill_rate", "adverse_selection_ticks", "inventory_std")) -> list[dict]:
        rows = []
        for i in ids or self.ids():
            e = self.load(i)
            rows.append(dict(id=i, void=e.get("void"), role=e["role"], dataset=e["dataset"]["name"], strategy=e["strategy"], latency_ms=e["latency_ms"], queue=e["queue_model"])
                        | {k: e["results"].get(k) for k in keys})
        return rows

    def reproduce(self, eid: str, ds: Dataset) -> dict:
        """Run again from the stored configuration and check that every fill is identical."""
        e = self.load(eid)
        if ds.sha != e["dataset"]["sha"]:
            raise ValueError(f"dataset hash {ds.sha} differs from the recorded {e['dataset']['sha']}")
        r = run(ds, e["config"], *e["window"])
        if "digest" in e:
            from ..regression import ARRAYS, fingerprint
            now = fingerprint(r)
            return dict(id=eid, identical=all(now[k] == e["digest"][k] for k in ARRAYS), same_engine=equivalent(e["engine"]), net=now["net"], recorded_net=e["results"]["pnl_net"])
        s = self.series(eid)
        return dict(id=eid, identical=bool(np.array_equal(r.fills, s["fills"]) and np.array_equal(r.orders["filled"], s["orders"]["filled"])),
                    same_engine=equivalent(e["engine"]), net=r.metrics["pnl_net"], recorded_net=e["results"]["pnl_net"])
