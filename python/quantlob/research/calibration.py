"""Everything the strategies and models need to learn from data, estimated on a training window only."""
from __future__ import annotations

import numpy as np
from scipy.optimize import minimize

from .. import _core
from ..config import STRATEGIES, merge
from ..data.dataset import ASK, BID, SEC, Dataset
from . import hawkes, probes, signals

ALPHA_HORIZONS = (1.0, 5.0, 10.0)


def fill_intensity(ds: Dataset, t0: int, t1: int, qty: int = 100, horizon_s: float = 30, every_s: float = 5) -> dict:
    """lambda(d) = A*exp(-k*d) for an order that joins the BACK of the queue d ticks from mid.

    Textbook calibration uses how deep trades reach and ignores the queue. Here every
    point is a set of virtual orders held in the real queue, so waiting time is included.
    """
    ev = ds.window(t0, t1, tail_s=horizon_s + 5)
    tick = ds.instrument.tick
    grid = np.arange(t0, t1, int(every_s * SEC), dtype=np.int64)
    bts, px, _ = _core.book_series(ev, 1, 0)
    i = np.maximum(np.searchsorted(bts, grid, side="right") - 1, 0)
    bb, ba = px[i, 0], px[i, 1]
    spread = float(np.median((ba - bb) / tick))
    mt, mm = probes.mid_path(ev, tick)
    m1 = probes.asof(mt, mm, np.arange(t0, t1, SEC, dtype=np.int64))
    sig1 = float(np.nanstd(np.diff(m1)))  # one-second volatility in ticks
    # distances must span the range prices actually travel, which on tiny-tick markets is far more than the spread
    scale = max(1.0, spread, sig1)
    step = max(1, int(round(scale / 4)))
    rows = []
    for d in (0, 1, 2, 3):
        off = d * step * tick
        ts, side = np.repeat(grid, 2), np.tile(np.array([BID, ASK], np.int8), len(grid))
        price = np.stack([bb - off, ba + off], 1).ravel()
        r = _core.run_probes(ev, ts, side, price, np.full(len(ts), qty), int(horizon_s * SEC), tick)
        ok = r["price"] > 0
        hit = (r["ts_first"] > 0) & ok
        wait = np.where(hit, (r["ts_first"] - ts) / SEC, horizon_s)[ok]
        dist = float(np.mean(np.abs(price / tick - np.repeat((bb + ba) / 2 / tick, 2))[ok]))
        rows.append((dist, hit.sum() / wait.sum(), int(hit.sum())))  # censored exponential MLE
    d, lam, n = map(np.array, zip(*rows))
    use = n >= 5
    if use.sum() < 2:
        return dict(A=1.0, k=1.0, points=[list(map(float, r)) for r in rows], median_spread=spread, price_step=scale, ok=False)
    b, a = np.polyfit(d[use], np.log(lam[use]), 1, w=np.sqrt(n[use]))
    return dict(A=float(np.exp(a)), k=float(max(-b, 1e-3)), points=[list(map(float, r)) for r in rows], median_spread=spread, price_step=scale, ok=True)


def _design(r: dict, ahead: np.ndarray) -> np.ndarray:
    """Must match Simulator::predict_fill."""
    avg = np.maximum(1.0, r["avg_trade"])
    return np.stack([np.ones(len(ahead)), np.log1p(ahead / avg), r["side"] * r["imb1"], np.log1p(r["exec_rate"] * 10 / avg), np.log1p(r["spread"])], 1)


def fill_model(r: dict) -> list[float]:
    """Logistic P(any fill within 10 s) from probes at the touch."""
    X, y = _design(r, r["ahead0"]), r["filled_any"].astype(float)

    def nll(b):
        z = X @ b
        p = 1 / (1 + np.exp(-z))
        return (np.logaddexp(0, z) - y * z).mean() + 1e-4 * (b[1:] ** 2).sum(), X.T @ (p - y) / len(y) + 2e-4 * np.r_[0, b[1:]]

    return [float(v) for v in minimize(nll, np.zeros(5), jac=True, method="L-BFGS-B").x]


def fill_probability(r: dict, coef) -> np.ndarray:
    return 1 / (1 + np.exp(-_design(r, r["ahead0"]) @ np.asarray(coef)))


MARK_FEATURES = ("const", "side_imb1", "log_ahead", "spread", "sigma")


def _mark_design(r: dict) -> np.ndarray:
    return np.stack([np.ones(len(r["ts"])), r["side"] * r["imb1"], np.log1p(r["ahead0"] / np.maximum(1, r["avg_trade"])), r["spread"], r["sigma"]], 1)


def markout_model(r: dict, h: float = 1.0) -> list[float]:
    """Linear model of the 1 s markout (ticks, spread included) of a filled order, from its state when it joined."""
    f = ~np.isnan(r[f"edge_{h}"])
    X, y = _mark_design(r)[f], r[f"edge_{h}"][f]
    return [float(v) for v in np.linalg.solve(X.T @ X + 1e-3 * len(y) * np.diag([0, 1, 1, 1, 1]), X.T @ y)]


def predict_markout(r: dict, coef) -> np.ndarray:
    return _mark_design(r) @ np.asarray(coef)


def calibrate(ds: Dataset, t0: int, t1: int, check: tuple[int, int] | None = None, light: bool = False) -> dict:
    """`check` is a later window used only to decide whether Hawkes earns a place in the alpha model.
    `light` skips models that only feed diagnostics (used inside walk-forward loops)."""
    ev = ds.window(t0, t1)
    apart = check is not None and hasattr(ds, "days")  # training and validation are different sessions
    hk = {} if light else hawkes.fit_all(ev, t0, t1, *check, later=ds.window(*check)) if apart else hawkes.fit_all(ds.window(t0, check[1]) if check else ev, t0, t1, *(check or (None, None)))
    feats = dict(windows=[10, 50, 100, 500])
    if hk:
        feats["hawkes"] = hawkes.engine_params(hk)
    tr = signals.panel(ds, t0, t1, feats, horizons_s=(0.5, *ALPHA_HORIZONS))
    alphas, hawkes_choice = {}, {}
    va = signals.panel(ds, *check, feats, horizons_s=(0.5, *ALPHA_HORIZONS)) if check and hk else None
    for h in ALPHA_HORIZONS:
        if va is not None:
            c = signals.hawkes_helps(tr, va, h)
            alphas[str(h)] = c["with_" if c["use"] else "without"]
            hawkes_choice[str(h)] = {k: c[k] for k in ("r2_without", "r2_with", "gain_ci", "use")}
        else:
            alphas[str(h)] = signals.fit_alpha(tr, h)
    # slope of the 1 s mid change on L1 imbalance: how much the market reacts to displayed size
    x, y = tr["x"][:, signals.NAMES.index("imb1")], tr["y"][1.0]
    ok = ~np.isnan(y)
    kappa = max(0.0, float((x[ok] * y[ok]).sum() / (x[ok] ** 2).sum()))
    out = dict(window=[int(t0), int(t1)], features=feats, alphas=alphas, hawkes_choice=hawkes_choice, signal_kappa=kappa,
               intensity=fill_intensity(ds, t0, t1), sigma=float(np.median(tr["x"][:, signals.NAMES.index("vol")])))
    out["price_step"] = out["intensity"]["price_step"]
    if not light:
        pr = probes.touch_probes(ds, t0, t1, every_s=1.0)
        out |= dict(hawkes=hk, fill_coef=fill_model(pr), markout_coef=markout_model(pr), phi=probes.calibrate_phi(ds, t0, t1)["phi"])
    return out


def apply(cfg: dict, cal: dict) -> dict:
    """Put calibrated values into a run configuration."""
    c = merge(cfg, {"features": cal["features"], "impact.signal_kappa": cal["signal_kappa"], "strategy.A": cal["intensity"]["A"],
                    "strategy.k": cal["intensity"]["k"]})
    if "fill_coef" in cal:
        c = merge(c, {"fill_coef": cal["fill_coef"], "queue.phi": cal["phi"]})
    return c


def signal_strategy(cal: dict, horizon: float, scale: float = 1.0, **kw) -> dict:
    w = cal["alphas"][str(float(horizon))]["weights"]
    return {"kind": STRATEGIES["signal"], "weights": {k: v * scale for k, v in w.items() if v}, **kw}
