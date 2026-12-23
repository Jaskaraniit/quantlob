"""Self-exciting order flow: lambda(t) = mu + sum alpha*exp(-beta*(t - t_i))."""
from __future__ import annotations

import numpy as np
from scipy import stats
from scipy.optimize import minimize

from .. import _core
from ..data.dataset import ADD, ASK, BID, CANCEL, EXECUTE, F_SNAPSHOT, F_SYNTH, SEC, TRADE

STREAMS = ("market_buy", "market_sell", "cancel", "limit_add")


FASTEST = 14  # log of the largest decay rate that a fit may find: a memory of 0.8 microseconds, near the clock of the feed


def streams(ev: np.ndarray, t0: int, t1: int) -> dict[str, np.ndarray]:
    """Event times in seconds since t0. Fills with one timestamp are one market order."""
    e = ev[(ev["ts"] >= t0) & (ev["ts"] < t1) & ((ev["flags"] & (F_SYNTH | F_SNAPSHOT)) == 0)]
    trade = (e["type"] == EXECUTE) | (e["type"] == TRADE)
    pick = {"market_buy": trade & (e["side"] == ASK), "market_sell": trade & (e["side"] == BID), "cancel": e["type"] == CANCEL, "limit_add": e["type"] == ADD}

    def distinct(t: np.ndarray) -> np.ndarray:  # events are sorted by time, so equal times are neighbors
        return t[np.r_[True, np.diff(t) > 0]] if len(t) else t
    return {k: distinct(e["ts"][m] - t0) / SEC for k, m in pick.items()}


def fit(t: np.ndarray, T: float) -> dict:
    """Maximum likelihood with exact gradients, several starting points."""
    n = len(t)
    if n < 20:
        return dict(n=n, mu=n / T, alpha=0.0, beta=1.0, branching=0.0, loglik=None, converged=False)
    rate = n / T

    def nll(z):
        mu, a, b = np.exp(z)
        ll, g = _core.hawkes_loglik(t, T, mu, a, b)
        return -ll / n, -np.array(g) * np.array([mu, a, b]) / n

    best = None
    for b0 in (0.5, 10.0, 200.0):
        z0 = np.log([rate * 0.5, 0.4 * b0, b0])
        r = minimize(nll, z0, jac=True, method="L-BFGS-B", bounds=[(-12, 10), (-12, 14), (-6, FASTEST)])
        if best is None or r.fun < best.fun:
            best = r
    mu, a, b = np.exp(best.x)
    ll = -best.fun * n
    ll0 = n * np.log(rate) - n
    return dict(n=n, mu=float(mu), alpha=float(a), beta=float(b), branching=float(a / b), loglik=float(ll), loglik_poisson=float(ll0),
                lr_stat=float(2 * (ll - ll0)), p_value=float(stats.chi2.sf(2 * (ll - ll0), 2)), converged=bool(best.success))


def evaluate(t: np.ndarray, T: float, p: dict) -> dict:
    """Out-of-sample: log-likelihood gain per event over a Poisson process with the TRAINING rate, and residual test."""
    if len(t) < 20 or p.get("loglik") is None:
        return dict(n=len(t))
    ll, _ = _core.hawkes_loglik(t, T, p["mu"], p["alpha"], p["beta"])
    r = p["n"] / p["T"] if "T" in p else len(t) / T
    ll0 = len(t) * np.log(r) - r * T
    u = _core.hawkes_compensator(t, p["mu"], p["alpha"], p["beta"])
    ks = stats.kstest(u, "expon")
    return dict(n=len(t), gain_per_event=float((ll - ll0) / len(t)), ks_stat=float(ks.statistic), ks_p=float(ks.pvalue))


def fit_all(ev: np.ndarray, t0: int, t1: int, v0: int | None = None, v1: int | None = None, later: np.ndarray | None = None) -> dict:
    T = (t1 - t0) / SEC
    out = {}
    tr = streams(ev, t0, t1)
    va = streams(ev if later is None else later, v0, v1) if v0 is not None else None
    for k in STREAMS:
        p = fit(tr[k], T) | {"T": T}
        if va is not None:
            p["out_of_sample"] = evaluate(va[k], (v1 - v0) / SEC, p)
        out[k] = p
    return out


def engine_params(h: dict) -> list[list[float]]:
    return [[h[k]["mu"], h[k]["alpha"], h[k]["beta"]] for k in STREAMS]


def fit_cross(ds, train: tuple[int, int], validation: tuple[int, int]) -> dict:
    """Multivariate Hawkes: which kind of event makes which other kind more likely?

    Row i is lambda_i = mu_i + sum_j alpha_ij * sum exp(-beta_i * age). branching[i][j] = alpha_ij / beta_i is the expected
    number of events of kind i triggered directly by one event of kind j. Fitted on `train`; `gain` compares the log-likelihood per
    event on `validation` with a Poisson process and with the self-exciting-only model.
    """
    (a, b), (c, d) = train, validation
    tr, va = streams(ds.window(a, b), a, b), streams(ds.window(c, d), c, d)
    X, V = [tr[k] for k in STREAMS], [va[k] for k in STREAMS]
    T, U, D = (b - a) / SEC, (d - c) / SEC, len(STREAMS)
    rows = []
    for i, name in enumerate(STREAMS):
        n, own = len(X[i]), fit(X[i], T)
        if n < 50 or len(V[i]) < 20:
            rows.append(dict(name=name, n=n, mu=None))
            continue

        def nll(z):
            p = np.exp(z)
            ll, g = _core.hawkes_row_loglik(X, i, T, p[0], p[1], p[2:].tolist())
            return -ll / n, -np.asarray(g) * p / n

        # The self-exciting model is the special case alpha_ij = 0 for i != j, so its solution is one of the starting points
        # and the fit can never end up worse than it.
        best = None
        for b0, share in ((own["beta"], 1e-4), (own["beta"], 0.05), (20.0, 0.05), (1.0, 0.05)):
            a0 = np.full(D, share * b0)
            a0[i] = max(own["alpha"] / own["beta"], 0.05) * b0
            z0 = np.log(np.r_[max(own["mu"] * (1 - share), 1e-6), b0, a0])
            lo, hi = z0 - 12, z0 + 12  # wide enough for any plausible answer, narrow enough to stop a runaway line search
            lo[1], hi[1] = -6, FASTEST
            r = minimize(nll, z0, jac=True, method="L-BFGS-B", bounds=list(zip(lo, hi)), options=dict(maxiter=150))
            best = r if best is None or r.fun < best.fun else best
        if own["loglik"] is not None and -best.fun * n < own["loglik"] - 1e-3 * n:
            raise RuntimeError(f"cross-excitation fit of {name} is worse than the model it contains")
        p = np.exp(best.x)
        m, rate = len(V[i]), n / T
        poisson = m * np.log(rate) - rate * U
        cross = _core.hawkes_row_loglik(V, i, U, p[0], p[1], p[2:].tolist())[0]
        alone = _core.hawkes_loglik(V[i], U, own["mu"], own["alpha"], own["beta"])[0]
        rows.append(dict(name=name, n=n, mu=float(p[0]), beta=float(p[1]), alpha=p[2:].tolist(), branching=(p[2:] / p[1]).tolist(), rate=rate,
                         gain_poisson=float((cross - poisson) / m), gain_self=float((cross - alone) / m), converged=bool(best.success), capped=bool(best.x[1] > FASTEST - 0.01)))
    ok = [r for r in rows if r["mu"] is not None]
    G = np.array([r["branching"] for r in ok]) if len(ok) == D else None
    return dict(streams=list(STREAMS), rows=rows, spectral_radius=float(np.abs(np.linalg.eigvals(G)).max()) if G is not None else None)
