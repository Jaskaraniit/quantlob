"""Predicted against realized: the interface that will later connect the simulator to paper or live trading.

A live or paper gateway only has to write one `LiveRecord` per order. Until such data
exists, the same code validates the fill and markout models on data they were not fitted on.
"""
from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Iterable

import numpy as np

from ..data.dataset import Dataset
from . import calibration as cal_
from .probes import touch_probes


@dataclass
class LiveRecord:
    order_id: str
    ts: int  # ns, order arrival at the exchange
    side: int
    price: float
    qty: float
    predicted_fill_prob: float  # within the stated horizon
    fill_horizon_s: float
    predicted_markout: float  # ticks, `markout_horizon_s` after the fill, spread included
    markout_horizon_s: float
    predicted_spread_capture: float  # ticks per share
    actual_filled_qty: float = 0.0
    actual_fill_within_horizon: int = 0
    held_full_horizon: int = 1  # 0 if we cancelled earlier: such orders are censored, not "unfilled"
    actual_markout: float = float("nan")
    actual_spread_capture: float = float("nan")


class LiveJournal:
    """Append-only CSV journal shared by simulation, paper and live trading."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def write(self, rows: Iterable[LiveRecord]) -> None:
        new = not self.path.exists()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", newline="") as f:
            w = csv.DictWriter(f, [x.name for x in fields(LiveRecord)])
            if new:
                w.writeheader()
            w.writerows(asdict(r) for r in rows)

    def read(self) -> dict[str, np.ndarray]:
        with self.path.open() as f:
            rows = list(csv.DictReader(f))
        return {x.name: np.array([r[x.name] if x.name == "order_id" else float(r[x.name]) for r in rows]) for x in fields(LiveRecord)}


def reliability(pred: np.ndarray, actual: np.ndarray, bins: int = 10) -> dict:
    """Calibration table, Brier score, skill against always forecasting the average, and expected calibration error."""
    pred, actual = np.asarray(pred, float), np.asarray(actual, float)
    edges = np.unique(np.quantile(pred, np.linspace(0, 1, bins + 1)))
    i = np.clip(np.searchsorted(edges, pred, side="right") - 1, 0, max(0, len(edges) - 2))
    rows, ece = [], 0.0
    for b in np.unique(i):
        m = i == b
        p, a, n = float(pred[m].mean()), float(actual[m].mean()), int(m.sum())
        se = float(np.sqrt(max(a * (1 - a), 1e-9) / n))
        rows.append(dict(predicted=p, actual=a, n=n, lo=max(0.0, a - 1.96 * se), hi=min(1.0, a + 1.96 * se)))
        ece += n / len(pred) * abs(p - a)
    brier = float(((pred - actual) ** 2).mean())
    ref = float(actual.mean() * (1 - actual.mean()))
    return dict(rows=rows, brier=brier, skill=1 - brier / ref if ref > 0 else None, ece=ece, mean_predicted=float(pred.mean()),
                mean_actual=float(actual.mean()), n=len(pred))


def calibration_report(j: dict[str, np.ndarray]) -> dict:
    """From a journal: fill probability, markout and spread-capture calibration."""
    held = (j["held_full_horizon"] == 1) | (j["actual_fill_within_horizon"] == 1)
    out = dict(orders=len(held), censored=int((~held).sum()), fill=reliability(j["predicted_fill_prob"][held], j["actual_fill_within_horizon"][held]))
    for k in ("markout", "spread_capture"):
        p, a = j[f"predicted_{k}"], j[f"actual_{k}"]
        ok = ~np.isnan(a) & ~np.isnan(p)
        if ok.sum() > 2:
            q = np.argsort(np.argsort(p[ok])) * 5 // ok.sum()
            out[k] = dict(mean_predicted=float(p[ok].mean()), mean_actual=float(a[ok].mean()), n=int(ok.sum()),
                          correlation=float(np.corrcoef(p[ok], a[ok])[0, 1]) if p[ok].std() > 0 and a[ok].std() > 0 else None,
                          rows=[dict(predicted=float(p[ok][q == b].mean()), actual=float(a[ok][q == b].mean()), n=int((q == b).sum())) for b in range(5)])
    return out


def shadow_validation(ds: Dataset, cal: dict, t0: int, t1: int, journal: LiveJournal | None = None) -> dict:
    """Apply models fitted on the training window to shadow orders in a later window, through the live interface."""
    r = touch_probes(ds, t0, t1, every_s=1.0)
    p = cal_.fill_probability(r, cal["fill_coef"])
    mk = cal_.predict_markout(r, cal["markout_coef"])
    tick = ds.instrument.tick
    cap = np.where(r["filled_any"], r["side"] * (r["mid_fill"] - r["price"] / tick), np.nan)
    recs = [LiveRecord(f"shadow-{i}", int(r["ts"][i]), int(r["side"][i]), float(r["price"][i]) / ds.instrument.price_scale, float(r["qty"][i]), float(p[i]), 10.0,
                       float(mk[i]), 1.0, float(r["spread"][i] / 2), float(r["filled"][i]), int(r["filled_any"][i]), 1, float(r["edge_1.0"][i]), float(cap[i]))
            for i in range(len(p))]
    if journal is not None:
        journal.write(recs)
    return calibration_report({f.name: np.array([getattr(x, f.name) for x in recs]) for f in fields(LiveRecord)})
