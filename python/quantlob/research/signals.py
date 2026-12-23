"""Predictive power of microstructure signals, and the linear alpha used by the signal strategy."""
from __future__ import annotations

import numpy as np

from .. import _core
from ..data.dataset import SEC, Dataset
from .probes import asof, mid_path

NAMES = list(_core.feature_names)
CORE = ["imb1", "imb5", "micro_dev", "ofi_w0", "ofi_w1", "ofi_w2", "ofi_w3", "trade_imb_w0", "trade_imb_w1", "trade_imb_w2", "trade_imb_w3",
        "ret_fast", "ret_slow", "hawkes_imb"]
ALPHA_SET = ["imb1", "imb5", "micro_dev", "ofi_w1", "ofi_w2", "trade_imb_w1", "ret_fast", "ret_slow"]


def panel(ds: Dataset, t0: int, t1: int, features: dict, horizons_s=(0.1, 0.5, 1, 5, 10), every_s: float = 0.25) -> dict:
    """Features on a time grid and future mid changes in ticks."""
    ev = ds.window(t0, t1, tail_s=max(horizons_s) + 5)
    ts, mid, x = _core.feature_series(ev, features, ds.instrument.tick, t0, t1, int(every_s * SEC))
    mt, mm = mid_path(ev, ds.instrument.tick)
    y = {h: asof(mt, mm, ts + int(h * SEC)) - mid for h in horizons_s}
    return dict(ts=ts, mid=mid, x=x, y=y, t0=t0, every_s=every_s)


def _hac_t(x: np.ndarray, y: np.ndarray, lags: int) -> float:
    """Newey-West t-statistic of the slope of y on x. Overlapping returns make plain t-stats far too large."""
    x = x - x.mean()
    sxx = (x * x).sum()
    if sxx <= 0:
        return 0.0
    b = (x * (y - y.mean())).sum() / sxx
    u = x * (y - y.mean() - b * x)
    s = (u * u).sum()
    for L in range(1, lags + 1):
        s += 2 * (1 - L / (lags + 1)) * (u[L:] * u[:-L]).sum()
    return float(b / np.sqrt(max(s, 1e-300)) * sxx)


def predictive_table(p: dict, names=CORE) -> list[dict]:
    rows = []
    for n in names:
        x = p["x"][:, NAMES.index(n)]
        for h, y in p["y"].items():
            ok = ~np.isnan(y)
            if x[ok].std() == 0 or y[ok].std() == 0:
                continue
            rows.append(dict(feature=n, horizon_s=h, ic=float(np.corrcoef(x[ok], y[ok])[0, 1]),
                             t_hac=_hac_t(x[ok], y[ok], max(4, int(2 * h / p["every_s"]))), n=int(ok.sum())))
    # Benjamini-Hochberg over the whole table: many signals were tried
    from scipy import stats
    pv = np.array([2 * stats.norm.sf(abs(r["t_hac"])) for r in rows])
    order = np.argsort(pv)
    ok = pv[order] <= 0.05 * np.arange(1, len(pv) + 1) / len(pv)
    k = np.max(np.nonzero(ok)[0]) + 1 if ok.any() else 0
    keep = np.zeros(len(pv), bool)
    keep[order[:k]] = True
    for r, a, b in zip(rows, pv, keep):
        r["p"], r["significant_fdr5"] = float(a), bool(b)
    return rows


def fit_alpha(p: dict, h: float, names=ALPHA_SET, ridge: float = 1e-3) -> dict:
    """Ridge on standardized features, returned as weights on raw features (ticks per unit). No intercept: the
    strategy must not carry a drift view learned from one morning."""
    y = p["y"][h]
    ok = ~np.isnan(y)
    X = p["x"][ok][:, [NAMES.index(n) for n in names]]
    sd = X.std(0)
    use = sd > 1e-9
    Z = X[:, use] / sd[use]
    A = Z.T @ Z / len(Z) + ridge * np.eye(use.sum())
    w = np.zeros(len(names))
    w[use] = np.linalg.solve(A, Z.T @ y[ok] / len(Z)) / sd[use]
    return dict(horizon_s=h, weights=dict(zip(names, map(float, w))), r2_in=r2(p, dict(zip(names, w)), h))


def predict(p: dict, weights: dict) -> np.ndarray:
    return sum(w * p["x"][:, NAMES.index(n)] for n, w in weights.items())


def r2(p: dict, weights: dict, h: float) -> float:
    """Against a zero forecast, the honest benchmark for price changes."""
    y = p["y"][h]
    ok = ~np.isnan(y)
    e = y[ok] - predict(p, weights)[ok]
    return float(1 - (e**2).sum() / (y[ok] ** 2).sum())


def hawkes_helps(train: dict, val: dict, h: float) -> dict:
    """Does adding Hawkes intensity improve the forecast out of sample? If not, it stays out of the strategy."""
    a = fit_alpha(train, h)
    b = fit_alpha(train, h, ALPHA_SET + ["hawkes_imb"])
    ra, rb = r2(val, a["weights"], h), r2(val, b["weights"], h)
    y = val["y"][h]
    ok = ~np.isnan(y)
    d = (y - predict(val, a["weights"]))[ok] ** 2 - (y - predict(val, b["weights"]))[ok] ** 2  # Diebold-Mariano loss gap
    from ..metrics import block_bootstrap_mean
    boot = block_bootstrap_mean(d, block=max(4, int(4 * 60 / 1)), n=500)
    use = bool(rb > ra and np.percentile(boot, 5) > 0)
    return dict(r2_without=ra, r2_with=rb, gain_ci=[float(np.percentile(boot, 5)), float(np.percentile(boot, 95))], use=use, without=a, with_=b)
