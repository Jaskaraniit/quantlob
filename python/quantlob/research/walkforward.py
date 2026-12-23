"""Rolling walk-forward: recalibrate, reselect, then trade the next unseen window."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import numpy as np

from ..config import merge
from ..data.dataset import Dataset
from ..metrics import max_drawdown, sharpe_stats
from ..sim import run
from .calibration import apply, calibrate
from .strategies import points
from .sweep import summarize, sweep
from .validation import rolling_windows


def walk_forward(ds: Dataset, base: dict, t0: int, t1: int, train_s: float, test_s: float, strategy: str | None = None, workers: int = 4) -> dict:
    """In every step calibration and parameter choice use the training window only. `strategy` restricts the choice to
    one family; None lets each step choose between all of them."""
    def step(w):
        tr, te = w
        cal = calibrate(ds, *tr, light=True)
        b = apply(base, cal)
        pts = [p for p in points(cal, "small") if strategy in (None, p[0])]
        rows = sweep(ds, b, pts, *tr, min_fills=30)
        best = rows[0]
        m = summarize(run(ds, merge(b, best["override"]), *te), folds=2)
        return dict(train=list(map(int, tr)), test=list(map(int, te)), strategy=best["strategy"], params=best["params"], ranked=best["score"] is not None,
                    train_net=best["pnl_net"], train_sharpe=best["sharpe_session"], A=cal["intensity"]["A"], k=cal["intensity"]["k"],
                    alpha_imb1=cal["alphas"]["5.0"]["weights"]["imb1"], net=m["pnl_net"], gross=m["pnl_gross"], fees=m["pnl_fees"], fills=m["maker_fills"],
                    volume=m["volume"], sharpe=m["sharpe_session"], as_ticks=m["adverse_selection_ticks"], pnl_1min=m["pnl_1min"])

    with ThreadPoolExecutor(workers) as ex:
        steps = list(ex.map(step, rolling_windows(t0, t1, train_s, test_s)))
    return summary(steps)


def roll_forward(ds, base: dict, windows: list[tuple[int, int]], choose, log=lambda s: None) -> dict:
    """Whole sessions: train on one day, choose on the next, trade the one after, then move on by a day. `choose` is the study's
    own selection procedure, so this measures the procedure and not one lucky configuration."""
    steps = []
    for w in zip(windows, windows[1:], windows[2:]):
        c = choose(w[0], w[1])
        best = c["chosen"][c["primary"]]
        r = run(ds, merge(c["base"], best["override"]), *w[2])
        m = summarize(r)
        steps.append(dict(train=list(map(int, w[0])), validation=list(map(int, w[1])), test=list(map(int, w[2])), strategy=c["primary"], params=best["params"], ranked=True,
                          train_net=best["train"]["pnl_net"], train_sharpe=best["train"]["sharpe_session"], validation_net=best["pnl_net"], A=c["cal"]["intensity"]["A"],
                          k=c["cal"]["intensity"]["k"], alpha_imb1=c["cal"]["alphas"]["5.0"]["weights"].get("imb1", 0.0), net=m["pnl_net"], gross=m["pnl_gross"], fees=m["pnl_fees"],
                          fills=m["maker_fills"], volume=m["volume"], sharpe=m["sharpe_session"], as_ticks=m["adverse_selection_ticks"], fill_rate=m["fill_rate"], pnl_1min=m["pnl_1min"]))
        log(f"roll-forward, trading day {len(steps)}: net {m['pnl_net']:.2f}")
    return summary(steps)


def summary(steps: list[dict]) -> dict:
    if not steps:
        return dict(steps=[], note="data too short for one step")
    pnl = np.concatenate([s.pop("pnl_1min") for s in steps])
    keys = [(s["strategy"], tuple(sorted(s["params"].items()))) for s in steps]
    num: dict[str, list[float]] = {}
    for s in steps:
        for k, v in s["params"].items():
            num.setdefault(k, []).append(float(v))
        num.setdefault("A", []).append(s["A"]), num.setdefault("k", []).append(s["k"])
    stab = {k: dict(mean=float(np.mean(v)), cv=float(np.std(v) / abs(np.mean(v))) if np.mean(v) else None) for k, v in num.items()}
    tr, te = np.array([s["train_net"] for s in steps]), np.array([s["net"] for s in steps])
    return dict(steps=steps, net=float(pnl.sum()), **sharpe_stats(pnl), max_drawdown=max_drawdown(pnl.cumsum()), curve=pnl.cumsum().tolist(),
                positive_steps=float((te > 0).mean()), parameter_stability=stab,
                same_choice_as_previous=float(np.mean([a == b for a, b in zip(keys, keys[1:])])) if len(keys) > 1 else None,
                train_test_correlation=float(np.corrcoef(tr, te)[0, 1]) if len(steps) > 2 and tr.std() > 0 and te.std() > 0 else None)
