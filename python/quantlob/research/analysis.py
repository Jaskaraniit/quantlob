"""Sensitivity studies around one frozen configuration."""
from __future__ import annotations

import numpy as np

from .. import _core
from ..config import QUEUE_MODELS, latency, merge
from ..data.dataset import SEC, Dataset
from ..metrics import attribution, block_bootstrap_mean, bucket_pnl
from ..sim import RunResult, run_many

LATENCIES_MS = (0, 0.1, 0.25, 0.5, 1, 2, 5, 10, 25, 50, 100, 250)
CAPITAL = (1e3, 1e4, 5e4, 1e5, 5e5, 1e6, 5e6)


def _pick(r: RunResult) -> dict:
    m = r.metrics
    keys = ("pnl_net", "pnl_gross", "pnl_spread_capture", "pnl_adverse_selection", "pnl_inventory", "pnl_slippage", "pnl_impact", "pnl_fees",
            "sharpe_session", "sharpe_lo", "sharpe_hi", "p_value", "max_drawdown", "fill_rate", "reject_rate", "maker_fills", "volume", "participation",
            "adverse_selection_ticks", "half_spread_captured_ticks", "realized_half_spread_ticks", "net_per_unit_ticks", "time_to_fill_median_s",
            "inventory_std", "inventory_max", "latency_cost")
    return {k: m[k] for k in keys}


def _sign_changes(y) -> int:
    s = [v > 0 for v in y]
    return sum(a != b for a, b in zip(s, s[1:]))


def latency_note(rows: list[dict]) -> tuple[float | None, str]:
    """A threshold is only reported when a profit that stands out from noise turns into a loss once, between two delays the feed can tell apart."""
    x, y = [r["latency_ms"] for r in rows], [r["pnl_net"] for r in rows]
    n = _sign_changes(y)
    if n > 1:
        return None, f"no clean threshold: the sign of net P&L flips {n} times along the grid, so differences are within noise"
    if y[0] <= 0:
        return None, "no profit even at zero latency" if n == 0 else "loses when fast and profits when slow: not a latency edge"
    if n == 0:
        return None, f"net P&L stays positive up to {x[-1]:g} ms, so latency is not what limits this strategy"
    i = next(i for i in range(1, len(y)) if y[i] <= 0)
    if i > 1 and len(set(y[:i])) == 1:
        return None, f"a loss from {x[i]:g} ms on; the feed's clock cannot tell shorter delays apart"
    t = float(x[i - 1] + (x[i] - x[i - 1]) * y[i - 1] / (y[i - 1] - y[i]))
    if rows[0]["sharpe_lo"] <= 0:
        return None, f"no reliable threshold: the profit at zero latency is within noise (it turns into a loss near {t:.2g} ms)"
    return t, f"net P&L falls to zero at about {t:.2g} ms"


def queue_flags(rows: list[dict]) -> list[str]:
    by = {r["model"]: r["pnl_net"] for r in rows}
    real = [by[k] for k in ("fifo", "depletion", "probabilistic", "conservative")]
    pos = sum(v > 0 for v in real)
    if by["naive"] > 0 and pos == 0:
        return ["FLAG: profitable only if queue position is ignored. A naive backtest would report a false edge."]
    if 0 < pos < 4:
        return [f"FLAG: the sign of net P&L depends on the queue model ({pos} of 4 positive). The result rests on an assumption, not on an edge."]
    if pos == 4:
        return ["Net P&L is positive under all four queue models, the conservative one included."]
    return ["Unprofitable under every queue model, including the naive one."]


def capacity_note(rows: list[dict]) -> tuple[float | None, str]:
    net, sh, cap = [r["pnl_net"] for r in rows], [r["sharpe_session"] for r in rows], [r["capital"] for r in rows]
    if max(net) <= 0:
        return 0.0, "unprofitable at every capital level tested"
    if _sign_changes(net) > 1:
        return None, "no clean capacity limit: profit and loss alternate across capital levels, so there is no stable edge to scale"
    if net[0] <= 0:
        return None, "loses at small size: there is no edge to scale"
    best = int(np.argmax(sh))
    for i in range(best, len(rows)):
        if net[i] <= 0 or sh[i] < 0.5 * sh[best]:
            return float(cap[i]), f"degrades at about ${cap[i]:,.0f}: Sharpe {sh[i]:.2f} against {sh[best]:.2f} at ${cap[best]:,.0f}"
    return None, "no breakdown inside the tested range"


def latency_sensitivity(ds: Dataset, cfg: dict, t0: int, t1: int, grid=LATENCIES_MS) -> dict:
    rows = [{"latency_ms": L, **m} for L, m in zip(grid, run_many(ds, [merge(cfg, {"latency": latency(L)}) for L in grid], t0, t1, keep=_pick))]
    for r in rows:
        r["cost_vs_fastest"] = float(rows[0]["pnl_net"] - r["pnl_net"])
    t, note = latency_note(rows)
    return dict(rows=rows, threshold_ms=t, note=note)


def queue_comparison(ds: Dataset, cfg: dict, t0: int, t1: int) -> dict:
    names = ("naive", "fifo", "depletion", "probabilistic", "conservative")
    rows = [{"model": n, **m} for n, m in zip(names, run_many(ds, [merge(cfg, {"queue.kind": QUEUE_MODELS[n]}) for n in names], t0, t1, keep=_pick))]
    return dict(rows=rows, flags=queue_flags(rows))


def capacity(ds: Dataset, cfg: dict, t0: int, t1: int, capital=CAPITAL, quote_share: float = 0.1) -> dict:
    """Scale quote size and position limit with capital (no leverage): limit = capital/price, quote = quote_share of it."""
    ins = ds.instrument
    ev = ds.window(t0, t1)
    ts, px, q = _core.book_series(ev, 1, SEC)
    price = float(np.median(px[:, 0])) / ins.price_scale
    depth = float(np.median(q)) / ins.qty_scale
    cfgs, meta = [], []
    for c in capital:
        lim = max(1, int(c / price * ins.qty_scale))
        qq = max(1, int(lim * quote_share))
        cfgs.append(merge(cfg, {"strategy.quote_qty": qq, "risk.max_pos": lim, "risk.emergency_pos": 0}))
        meta.append(dict(capital=c, quote_size=qq / ins.qty_scale, position_limit=lim / ins.qty_scale, quote_vs_touch_depth=qq / ins.qty_scale / depth))
    rows = [m | r for m, r in zip(meta, run_many(ds, cfgs, t0, t1, keep=_pick))]
    for r in rows:
        r["return_on_capital_bps"] = r["pnl_net"] / r["capital"] * 1e4
    lim, note = capacity_note(rows)
    return dict(rows=rows, limit=lim, note=note, price=price, touch_depth=depth)


# ------------------------------------------------------------------ regimes
def minute_state(ds: Dataset, t0: int, t1: int) -> dict:
    """State of each minute measured over the PREVIOUS five minutes, so the label is known before the minute starts."""
    ev = ds.window(t0, t1, warmup_s=600)
    ts, px, q = _core.book_series(ev, 5, SEC)
    tick = ds.instrument.tick
    mid = (px[:, 0] + px[:, 5]) / 2 / tick
    spread, depth = (px[:, 5] - px[:, 0]) / tick, q.sum(1) / ds.instrument.qty_scale
    n = int((t1 - t0) // (60 * SEC))
    out = {k: np.full(n, np.nan) for k in ("vol", "trend", "depth", "spread")}
    for i in range(n):
        a = t0 + i * 60 * SEC
        w = slice(*np.searchsorted(ts, [a - 300 * SEC, a]))
        m = mid[w]
        if len(m) < 30:
            continue
        d = np.diff(m)
        c = np.diff(m[::10])  # efficiency ratio on 10 s steps: 1 = straight line, ~0 = back and forth
        out["vol"][i] = d.std()
        out["trend"][i] = abs(c.sum()) / max(np.abs(c).sum(), 1e-9)
        out["depth"][i], out["spread"][i] = depth[w].mean(), spread[w].mean()
    return out


REGIMES = {"high volatility": ("vol", 1), "low volatility": ("vol", -1), "trending": ("trend", 1), "mean reverting": ("trend", -1),
           "high liquidity": ("depth", 1), "low liquidity": ("depth", -1), "wide spread": ("spread", 1), "tight spread": ("spread", -1)}


MIN_FILLS = 20  # below this, averages describe single trades and are not shown as findings


def readable_regimes(rows: list[dict], fills: int) -> list[dict]:
    """Regime rows without the P&L columns when there were too few fills to compare regimes."""
    return rows if fills >= MIN_FILLS else [{"regime": r["regime"], "minutes": r["minutes"], "pnl_per_min": None} for r in rows]


def regime_thresholds(ds: Dataset, t0: int, t1: int) -> dict:
    """Medians on the training window; later windows are labelled with these fixed numbers."""
    return {k: float(np.nanmedian(v)) for k, v in minute_state(ds, t0, t1).items()}


def regimes(ds: Dataset, r: RunResult, thr: dict) -> list[dict]:
    st = minute_state(ds, r.t0, r.t1)
    pnl = bucket_pnl(r, 60)
    n = min(len(pnl), len(st["vol"]))
    pnl = pnl[:n]
    f = r.fills[r.fills["maker"] == 1]
    minute = (f["ts"] - r.t0) // (60 * SEC)
    j = 6  # 1 s markout column
    mark = f["side"] * (r.mids_after[r.fills["maker"] == 1][:, j] - f["mid_pre"])
    rows = []
    for name, (k, s) in REGIMES.items():
        x = st[k][:n]
        m = (x > thr[k]) if s > 0 else (x <= thr[k])
        if m.sum() < 5:
            rows.append(dict(regime=name, minutes=int(m.sum()), pnl_per_min=None))
            continue
        b = block_bootstrap_mean(pnl[m], block=3, n=1000)
        g = np.isin(minute, np.nonzero(m)[0]) & ~np.isnan(mark)
        rows.append(dict(regime=name, minutes=int(m.sum()), pnl=float(pnl[m].sum()), pnl_per_min=float(pnl[m].mean()),
                         lo=float(np.percentile(b, 2.5)), hi=float(np.percentile(b, 97.5)), fills=int(g.sum()),
                         adverse_selection_ticks=float(np.average(mark[g], weights=f["qty"][g])) if g.any() else None))
    return rows


# -------------------------------------------------------------- Monte Carlo
def _path_stats(paths: np.ndarray) -> dict:
    tot = paths.sum(1)
    cum = np.concatenate([np.zeros((len(paths), 1)), paths.cumsum(1)], 1)
    dd = (np.maximum.accumulate(cum, 1) - cum).max(1)
    var = float(np.percentile(tot, 5))
    pct = lambda x: {str(p): float(np.percentile(x, p)) for p in (5, 25, 50, 75, 95)}  # noqa: E731
    h, e = np.histogram(tot, 40)
    return dict(pnl=pct(tot), mean=float(tot.mean()), drawdown=pct(dd), prob_loss=float((tot < 0).mean()), var95=var,
                cvar95=float(tot[tot <= var].mean()), hist=h.tolist(), edges=e.tolist())


def _block_paths(x: np.ndarray, n: int, block: int, rng, p: np.ndarray | None = None) -> np.ndarray:
    m = len(x)
    k = int(np.ceil(m / block))
    start = rng.choice(m, (n, k), p=p)
    return x[(start[:, :, None] + np.arange(block)).reshape(n, -1)[:, :m] % m]


def monte_carlo(ds: Dataset, r: RunResult, n_paths: int = 4000, n_seeds: int = 40, seed: int = 0) -> dict:
    """Four sources of randomness, kept apart so it is clear which one matters.

    trade sequence   block bootstrap of one-minute P&L
    fills + latency  full engine re-runs: random queue model, 50% latency jitter, new seed each time
    spread / flow    bootstrap that draws stressed minutes (wide spread, high volatility) three times as often
    inventory        end-of-minute positions over all engine re-runs
    """
    rng = np.random.default_rng(seed)
    pnl = bucket_pnl(r, 60)
    out = {"trade_sequence": _path_stats(_block_paths(pnl, n_paths, 5, rng))}
    cfgs = [merge(r.config, {"seed": 1000 + i, "queue.kind": QUEUE_MODELS["probabilistic"], "latency.jitter": 0.5}) for i in range(n_seeds)]
    runs = run_many(ds, cfgs, r.t0, r.t1, keep=lambda x: (bucket_pnl(x, 60), x.equity["pos"] / ds.instrument.qty_scale))
    tot = np.array([p.sum() for p, _ in runs])
    out["fills_and_latency"] = dict(mean=float(tot.mean()), sd=float(tot.std()), min=float(tot.min()), max=float(tot.max()),
                                    prob_loss=float((tot < 0).mean()), runs=tot.tolist())
    pool = [_block_paths(p, max(1, n_paths // n_seeds), 5, rng) for p, _ in runs]
    out["combined"] = _path_stats(np.concatenate(pool))
    st = minute_state(ds, r.t0, r.t1)
    n = min(len(pnl), len(st["vol"]))
    for name, k in (("wide_spread_stress", "spread"), ("high_volatility_stress", "vol")):
        x = np.nan_to_num(st[k][:n], nan=np.nanmedian(st[k][:n]))
        w = np.where(x > np.percentile(x, 67), 3.0, 1.0)
        out[name] = _path_stats(_block_paths(pnl[:n], n_paths, 5, rng, w / w.sum()))
    pos = np.concatenate([p for _, p in runs])
    h, e = np.histogram(pos, 41)
    out["inventory"] = dict(hist=h.tolist(), edges=e.tolist(), std=float(pos.std()), p99_abs=float(np.percentile(np.abs(pos), 99)))
    return out


def fee_scenarios(r: RunResult, schedules: dict) -> list[dict]:
    """Same fills, different fee schedules (quotes do not depend on fees)."""
    ins, f = r.instrument, r.fills
    g = attribution(r)
    u = f["qty"] / ins.qty_scale
    px = f["price"] * ins.tick_value
    mk, sell = f["maker"] == 1, f["side"] < 0
    out = []
    for name, s in schedules.items():
        c = np.where(mk, s.get("maker_per_unit", 0) * u + s.get("maker_bps", 0) * 1e-4 * u * px, s.get("taker_per_unit", 0) * u + s.get("taker_bps", 0) * 1e-4 * u * px)
        c = c + sell * (s.get("sell_per_unit", 0) * u + s.get("sell_bps", 0) * 1e-4 * u * px)
        out.append(dict(schedule=name, fees=-float(c.sum()), gross=g["gross"] + g["impact"], net=g["gross"] + g["impact"] - float(c.sum())))
    return out
