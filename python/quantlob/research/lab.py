"""Robustness laboratory: how the frozen strategies behave when one assumption at a time is changed.

Everything here runs on DEVELOPMENT data (training and validation windows). The locked test window was opened once per
study; running hundreds of what-if configurations on it afterwards would turn it into a second training set.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from ..config import QUEUE_MODELS, latency, merge
from ..data.adapters import load_dataset
from ..data.dataset import SEC, Dataset
from ..metrics import bucket_pnl
from ..sim import RunResult, run_many
from . import analysis, hawkes, signals
from .experiments import ROOT, Registry, engine_version, load_study
from .strategies import points
from .study import FAMILIES, clean
from .sweep import grid, rank, summarize
from .validation import Split

LATENCIES = (0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, 3, 5, 7.5, 10, 15, 25, 50, 75, 100, 150, 200, 250)
CAPITAL = (1e3, 5e3, 1e4, 2.5e4, 5e4, 1e5, 2.5e5, 5e5, 1e6, 5e6)
SCALES = {"spread": (0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3), "quote_size": (0.25, 0.5, 1, 2, 3, 5), "inventory_limit": (0.25, 0.5, 1, 2, 4),
          "impact": (0, 0.5, 1, 2, 4), "risk_aversion": (0.1, 0.3, 1, 3, 10)}
QUEUES = ("fifo", "depletion", "probabilistic", "conservative", "naive")
KEEP = ("pnl_net", "pnl_gross", "pnl_spread_capture", "pnl_adverse_selection", "pnl_inventory", "pnl_slippage", "pnl_impact", "pnl_fees", "sharpe_session",
        "sharpe_lo", "sharpe_hi", "max_drawdown", "fill_rate", "maker_fills", "volume", "adverse_selection_ticks", "half_spread_captured_ticks",
        "realized_half_spread_ticks", "inventory_std", "inventory_max", "time_to_fill_median_s", "reject_rate", "latency_cost")
N_PATHS = 500


def _row(r: RunResult) -> dict:
    """Summary of one run, with net P&L per 5 minutes so distributions can be shown and not only totals."""
    return {k: r.metrics[k] for k in KEEP} | {"blocks": bucket_pnl(r, 300).round(4)}


def _scaled(cfg: dict, what: str, x: float) -> dict:
    s, r = cfg["strategy"], cfg["risk"]
    if what == "spread":
        return {"strategy.base_half_spread": s["base_half_spread"] * x} if s["kind"] == 0 else {"strategy.spread_mult": s.get("spread_mult", 1.0) * x}
    if what == "quote_size":
        return {"strategy.quote_qty": max(1, int(s["quote_qty"] * x))}
    if what == "inventory_limit":
        return {"risk.max_pos": max(1, int(r["max_pos"] * x))}
    if what == "impact":
        return {"impact.eta": cfg["impact"]["eta"] * x, "impact.signal_kappa": cfg["impact"]["signal_kappa"] * x}
    if what == "risk_aversion":
        return {"strategy.gamma": s["gamma"] * x}
    if what == "inv_penalty":
        return {"strategy.inv_penalty": x}
    if what == "signal":
        return {"strategy.weights": {k: w * x for k, w in s.get("weights", {}).items()}}
    raise KeyError(what)


def _plan(cfgs: dict[str, dict], primary: str, price: float, qty_scale: float) -> list[tuple[tuple, dict]]:
    """(label, configuration) of every run. One list, so the market is compiled once for all of them."""
    out: list[tuple[tuple, dict]] = []
    for f, c in cfgs.items():
        out += [(("latency", f, x), merge(c, {"latency": latency(x)})) for x in LATENCIES]
        out += [(("queue", f, q), merge(c, {"queue.kind": QUEUE_MODELS[q]})) for q in QUEUES]
        for what, xs in SCALES.items():
            if what == "risk_aversion" and f == "fixed":
                continue
            out += [((what, f, x), merge(c, _scaled(c, what, x))) for x in xs]
        for x in CAPITAL:
            lim = max(1, int(x / price * qty_scale))
            out.append((("capacity", f, x), merge(c, {"strategy.quote_qty": max(1, int(lim * 0.1)), "risk.max_pos": lim, "risk.emergency_pos": 0})))
    p = cfgs[primary]
    model = p if primary != "fixed" else cfgs["inventory_aware"]
    lat = (0, 0.25, 0.5, 1, 2, 5, 10, 25, 50, 100)
    for a in (0.1, 0.25, 0.5, 1, 2, 4, 10):
        out += [(("risk_aversion x spread", a, b), merge(model, _scaled(model, "risk_aversion", a) | _scaled(model, "spread", b))) for b in (0.25, 0.5, 0.75, 1, 1.5, 2, 3)]
    for a in lat:
        out += [(("latency x queue_model", a, q), merge(p, {"latency": latency(a), "queue.kind": QUEUE_MODELS[q]})) for q in QUEUES]
        out += [(("latency x signal_strength", a, b), merge(cfgs["signal"], {"latency": latency(a)} | _scaled(cfgs["signal"], "signal", b))) for b in (0, 0.5, 1, 2, 3)]
    for a in (0.25, 0.5, 1, 2, 4):
        out += [(("quote_size x inventory_penalty", a, b), merge(model, _scaled(model, "quote_size", a) | _scaled(model, "inv_penalty", b))) for b in (0, 0.5, 1, 2, 4)]
    return out


def _capacity_table(rows: dict, price: float, depth: float) -> dict:
    out = []
    for x in CAPITAL:
        r = rows[x]
        out.append({k: v for k, v in r.items() if k != "blocks"} | dict(capital=x, quote_size=0.1 * x / price, quote_vs_touch_depth=0.1 * x / price / depth,
                                                                        return_bps=r["pnl_net"] / x * 1e4, impact_bps=-r["pnl_impact"] / x * 1e4))
    lim, note = analysis.capacity_note(out)
    return dict(rows=out, breakpoint=lim, note=note)


def monte_carlo_runs(ds: Dataset, cfg: dict, t0: int, t1: int, n: int = N_PATHS) -> dict:
    """Full engine re-runs with a random queue model, 50% latency jitter and a new seed each time."""
    q = ds.instrument.qty_scale
    cfgs = [merge(cfg, {"seed": 5000 + i, "queue.kind": QUEUE_MODELS["probabilistic"], "latency.jitter": 0.5}) for i in range(n)]

    def keep(r: RunResult) -> tuple:
        m = r.metrics
        e = r.equity
        i = np.searchsorted(e["ts"], r.t0 + np.arange(1, int((r.t1 - r.t0) // (60 * SEC)) + 1) * 60 * SEC, side="right") - 1
        return bucket_pnl(r, 60).cumsum(), e["pos"][np.maximum(i, 0)] / q, [m[k] for k in ("pnl_net", "sharpe_session", "max_drawdown", "maker_fills", "inventory_std", "inventory_max")]

    paths, pos, stats = zip(*run_many(ds, cfgs, t0, t1, keep=keep))
    k = min(map(len, paths))
    return dict(n=n, minutes=k, paths=np.array([p[:k] for p in paths]).round(3), position=np.array([p[:k] for p in pos]).round(5),
                stats={k: np.array(v) for k, v in zip(("pnl_net", "sharpe_session", "max_drawdown", "maker_fills", "inventory_std", "inventory_max"), zip(*stats))})


def full_sweep(ds: Dataset, base: dict, cal: dict, t0: int, t1: int, min_fills: int) -> list[dict]:
    """The whole parameter grid of the study on the training window (the study keeps only the best 200 rows)."""
    pts = points(cal)
    res = run_many(ds, [merge(base, o) for _, _, o in pts], t0, t1, keep=summarize)
    keep = ("pnl_net", "sharpe_session", "fill_rate", "maker_fills", "adverse_selection_ticks", "inventory_std", "max_drawdown", "worst_fold_sharpe")
    rows = rank([{**m, "strategy": s, "params": p} for (s, p, _), m in zip(pts, res)], min_fills)
    out = [{k: r[k] for k in keep} | {"strategy": r["strategy"], "params": r["params"], "score": r["score"]} for r in rows]
    pareto(out)
    return out


def pareto(rows: list[dict], good: str = "pnl_net", bad: str = "max_drawdown") -> None:
    """Mark configurations that no other one beats on both net P&L and drawdown. Only runs that traded enough to be ranked count."""
    best = -np.inf
    for r in rows:
        r["pareto"] = False
    for r in sorted((r for r in rows if r["score"] is not None), key=lambda r: (r[bad], -r[good])):
        if r[good] > best:
            best, r["pareto"] = r[good], True


def feature_correlation(ds: Dataset, features: dict, t0: int, t1: int) -> dict:
    p = signals.panel(ds, t0, t1, features, horizons_s=(1,), every_s=1.0)
    names = signals.CORE
    x = p["x"][:, [signals.NAMES.index(n) for n in names]]
    ok = x.std(0) > 0
    c = np.full((len(names),) * 2, np.nan)
    c[np.ix_(ok, ok)] = np.corrcoef(x[:, ok].T)
    return dict(names=names, matrix=c.round(3))


def run_lab(name: str, registry: Registry | None = None, results: Path | None = None, log=print, fresh: bool = False) -> dict:
    """More than a thousand engine runs. Nothing is computed again when the stored laboratory belongs to this study and this engine."""
    clock = time.time()
    results = Path(results or ROOT / "results")
    doc, reg = load_study(results / f"{name}.json"), registry or Registry()
    if not fresh and (f := results / "lab" / f"{name}.json").exists():
        old = json.loads(f.read_text())
        if old.get("study") == doc["created"] and equivalent(old["engine"]):
            log(f"[{name}] up to date", flush=True)
            return old
    full = load_dataset(name)
    split = Split(*(tuple(doc["split"][k]) for k in ("train", "validation", "test")))
    dev = split.development(full)
    cfgs = {f: reg.load(doc["test"]["experiments"][f])["config"] for f in FAMILIES}
    primary, cap = doc["primary"], doc["test"]["capacity"]
    cross = hawkes.fit_cross(dev, split.train, split.validation)  # first, because it is quick and the only part that can fail to converge
    log(f"[{name}] {time.time() - clock:5.1f}s cross-excitation", flush=True)
    plan = _plan(cfgs, primary, cap["price"], full.instrument.qty_scale)
    res = run_many(dev, [c for _, c in plan], *split.validation, keep=_row)
    log(f"[{name}] {time.time() - clock:5.1f}s {len(plan)} robustness runs", flush=True)

    one: dict = {}
    two: dict = {}
    for (kind, a, b), r in zip((k for k, _ in plan), res):
        if " x " in kind:
            two.setdefault(kind, []).append({"a": a, "b": b} | {k: v for k, v in r.items() if k != "blocks"})
        else:
            one.setdefault(kind, {}).setdefault(a, {})[b] = r
    capacity = {f: _capacity_table(one["capacity"][f], cap["price"], cap["touch_depth"]) for f in FAMILIES}
    sens = {k: {f: [{"x": x} | r for x, r in rows.items()] for f, rows in v.items()} for k, v in one.items() if k != "capacity"}
    for f, rows in sens["latency"].items():
        rows[0]["threshold_ms"], rows[0]["note"] = analysis.latency_note([{"latency_ms": r["x"], **r} for r in rows])
    mc = monte_carlo_runs(dev, cfgs[primary], *split.validation)
    log(f"[{name}] {time.time() - clock:5.1f}s {mc['n']} Monte Carlo runs", flush=True)
    rows = full_sweep(dev, doc["base"], doc["calibration"], *split.train, 20 if full.instrument.unit == "coins" else 100)
    log(f"[{name}] {time.time() - clock:5.1f}s {len(rows)} sweep runs", flush=True)
    out = clean(dict(name=name, study=doc["created"], engine=engine_version(), created=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), window="validation", primary=primary, sensitivity=sens, grids=two,
                     capacity=capacity, monte_carlo=mc, sweep=rows, hawkes_cross=cross,
                     feature_correlation=feature_correlation(dev, doc["calibration"]["features"], *split.train)))
    (results / "lab").mkdir(parents=True, exist_ok=True)
    (results / "lab" / f"{name}.json").write_text(json.dumps(out, separators=(",", ":")))
    log(f"[{name}] {time.time() - clock:5.1f}s done", flush=True)
    return out


__all__ = ["run_lab", "pareto", "grid"]
