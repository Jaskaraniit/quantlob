"""Grid search that does not rank by P&L alone."""
from __future__ import annotations

import itertools
from typing import Iterable

import numpy as np

from ..config import merge
from ..data.dataset import Dataset
from ..metrics import bucket_pnl
from ..sim import RunResult, run_many

# criterion: (metric, weight, +1 larger is better / -1 smaller is better)
CRITERIA = {
    "net_sharpe": ("sharpe_session", 0.30, 1),
    "stability": ("worst_fold_sharpe", 0.20, 1),
    "adverse_selection": ("adverse_selection_ticks", 0.15, 1),
    "drawdown": ("drawdown_per_unit", 0.15, -1),
    "fill_quality": ("net_per_unit_ticks", 0.10, 1),
    "inventory_risk": ("inventory_ratio", 0.10, -1),
}
KEEP = ("pnl_net", "pnl_gross", "pnl_spread_capture", "pnl_adverse_selection", "pnl_inventory", "pnl_fees", "pnl_slippage", "pnl_impact",
        "sharpe_session", "sharpe_lo", "sharpe_hi", "p_value", "max_drawdown", "fill_rate", "cancel_rate", "maker_fills", "taker_fills", "quotes",
        "volume", "participation", "adverse_selection_ticks", "half_spread_captured_ticks", "net_per_unit_ticks", "inventory_std", "inventory_max",
        "time_outside_half_limit", "time_to_fill_median_s", "improving_quote_share")


def summarize(r: RunResult, folds: int = 5) -> dict:
    m = {k: r.metrics.get(k) for k in KEEP}
    pnl = bucket_pnl(r)
    parts = np.array_split(pnl, max(1, min(folds, len(pnl) // 2)))  # at least two minutes per fold
    sh = [float(p.mean() / p.std(ddof=1) * np.sqrt(len(p))) if len(p) > 1 and p.std(ddof=1) > 0 else 0.0 for p in parts]
    m["worst_fold_sharpe"], m["positive_folds"] = min(sh), float(np.mean([s > 0 for s in sh]))
    m["drawdown_per_unit"] = m["max_drawdown"] / max(m["volume"], 1e-12) / r.instrument.tick_value
    m["inventory_ratio"] = m["inventory_std"] / (r.config["risk"]["max_pos"] / r.instrument.qty_scale)
    m["pnl_1min"] = pnl
    return m


def grid(space: dict[str, Iterable]) -> list[dict]:
    keys = list(space)
    return [dict(zip(keys, v)) for v in itertools.product(*space.values())]


def rank(rows: list[dict], min_fills: int = 100) -> list[dict]:
    """Average rank over all criteria (0..1, higher is better). Runs with too few fills are not ranked: not trading
    looks wonderful on drawdown and inventory, and proves nothing."""
    ok = [r for r in rows if r["maker_fills"] >= min_fills]
    for r in rows:
        r["score"] = None
    if not ok:
        return rows
    score = np.zeros(len(ok))
    for metric, w, sign in CRITERIA.values():
        x = sign * np.array([r[metric] if r[metric] is not None else -np.inf * sign for r in ok], float)
        score += w * (np.argsort(np.argsort(x, kind="stable"), kind="stable") + 0.5) / len(x)
    for r, s in zip(ok, score):
        r["score"] = float(s)
    return sorted(ok, key=lambda r: -r["score"]) + [r for r in rows if r["score"] is None]


def sweep(ds: Dataset, base: dict, points: list[tuple[str, dict, dict]], t0: int, t1: int, min_fills: int = 100) -> list[dict]:
    """points: (strategy label, parameters to report, config overrides)."""
    res = run_many(ds, [merge(base, o) for _, _, o in points], t0, t1, keep=summarize)
    return rank([{**m, "strategy": s, "params": p, "override": o} for (s, p, o), m in zip(points, res)], min_fills)


def neighborhood(rows: list[dict]) -> None:
    """Mean score of grid neighbors (one parameter different). A good point on a plateau beats a lone peak."""
    ranked = [r for r in rows if r["score"] is not None]
    for r in ranked:
        near = [q["score"] for q in ranked if q["strategy"] == r["strategy"] and q is not r and
                sum(q["params"].get(k) != v for k, v in r["params"].items()) == 1]
        r["neighbor_score"] = float(np.mean(near)) if near else r["score"]
