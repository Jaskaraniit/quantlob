"""What kind of market is this? Descriptive statistics of one session, measured from its events. No strategy is involved."""
from __future__ import annotations

import numpy as np

from .. import _core
from ..data.dataset import SEC, Instrument

HORIZONS_MS = (1, 5, 10, 50, 100, 500, 1000)
SPREAD_BINS = (1, 2, 3, 5, 10, 20)  # ticks, upper edges; the last class is open
PCT = (10, 25, 50, 75, 90)


def _corr(x: np.ndarray, y: np.ndarray) -> float | None:
    ok = np.isfinite(x) & np.isfinite(y)
    return float(np.corrcoef(x[ok], y[ok])[0, 1]) if ok.sum() > 30 and x[ok].std() > 0 and y[ok].std() > 0 else None


def trades_of(ev: np.ndarray, t0: int, t1: int) -> dict[str, np.ndarray]:
    """Aggressive orders: executions with one timestamp and side are one order, however many resting orders it met."""
    e = ev[((ev["type"] == 4) | (ev["type"] == 5)) & (ev["ts"] >= t0) & (ev["ts"] < t1)]
    if not len(e):
        return dict(ts=np.zeros(0, np.int64), buy=np.zeros(0, bool), qty=np.zeros(0), px=np.zeros(0), hidden=np.zeros(0, bool))
    first = np.r_[True, (np.diff(e["ts"]) > 0) | (np.diff(e["side"]) != 0)]
    g = np.cumsum(first) - 1
    q = np.bincount(g, e["qty"])
    return dict(ts=e["ts"][first], buy=e["side"][first] < 0, qty=q, px=np.bincount(g, e["qty"].astype(float) * e["price"]) / q, hidden=e["type"][first] == 5)


def adverse_map(ev: np.ndarray, ins: Instrument, t0: int, t1: int) -> dict:
    """What happened to the REAL resting orders that traded: signed mid move after each aggressive order, in the aggressor's direction."""
    ts, px, _ = _core.book_series(ev, 1, 0)
    ok = (px[:, 0] > 0) & (px[:, 1] > px[:, 0])
    ts, mid = ts[ok], (px[ok, 0] + px[ok, 1]) / 2
    x = trades_of(ev, t0, t1)
    n = len(x["ts"])
    if n < 50:
        return dict(n=n)
    s = np.where(x["buy"], 1.0, -1.0)
    before = mid[np.maximum(np.searchsorted(ts, x["ts"], side="left") - 1, 0)]
    eff = 2 * s * (x["px"] - before) / ins.tick
    bps = 1e4 / before * ins.tick
    rows = []
    for h in HORIZONS_MS:
        m = s * (mid[np.searchsorted(ts, x["ts"] + h * 1_000_000, side="right") - 1] - before) / ins.tick
        rows.append(dict(ms=h, mean=float(m.mean()), mean_bps=float((m * bps).mean()), buy=float(m[x["buy"]].mean()) if x["buy"].any() else None, sell=float(m[~x["buy"]].mean()) if (~x["buy"]).any() else None,
                         pct=[float(v) for v in np.percentile(m, PCT)], realized_spread=float((eff - 2 * m).mean()), toxic=float((m > eff / 2 + 1e-9).mean())))
    lim = max(2.0, float(np.percentile(np.abs(m), 97)))
    hist, edges = np.histogram(np.clip(m, -lim, lim), 31, (-lim, lim))
    return dict(n=n, effective_spread=float(eff.mean()), effective_spread_bps=float((eff * bps).mean()), rows=rows, hist=dict(count=hist.tolist(), lo=-lim, hi=lim), horizon_ms=HORIZONS_MS[-1])


def fingerprint(ev: np.ndarray, ins: Instrument, t0: int, t1: int) -> dict:
    q, tick = ins.qty_scale, ins.tick
    secs = (t1 - t0) / SEC
    ts, px, qty = _core.book_series(ev, 5, SEC)
    k = (ts >= t0) & (ts <= t1) & (px[:, 0] > 0) & (px[:, 5] > px[:, 0])
    ts, px, qty = ts[k], px[k], qty[k] / q
    mid, spread = (px[:, 0] + px[:, 5]) / 2, (px[:, 5] - px[:, 0]) / tick
    price = float(np.median(mid)) / ins.price_scale
    e = ev[(ev["ts"] >= t0) & (ev["ts"] < t1) & ((ev["flags"] & 3) == 0)]
    n = {k: int((e["type"] == t).sum()) for k, t in (("add", 1), ("cancel", 2), ("modify", 3), ("execute", 4), ("hidden", 5))}
    x = trades_of(ev, t0, t1)
    vol = float(x["qty"].sum()) / q
    # one-minute returns
    at = np.arange(t0, t1, 60 * SEC)
    m1 = mid[np.maximum(np.searchsorted(ts, at, side="right") - 1, 0)]
    r1 = np.diff(np.log(m1))
    # order flow imbalance at the touch (Cont, Kukanov, Stoikov) in ten-second buckets against the mid change of the same bucket
    bt, bp, bq = _core.book_series(ev, 1, 0)
    w = (bt >= t0) & (bt < t1) & (bp[:, 0] > 0) & (bp[:, 1] > bp[:, 0])
    bt, bp, bq = bt[w], bp[w], bq[w] / q
    b, a, qb, qa = bp[:, 0], bp[:, 1], bq[:, 0], bq[:, 1]
    flow = np.r_[0.0, (b[1:] >= b[:-1]) * qb[1:] - (b[1:] <= b[:-1]) * qb[:-1] - (a[1:] <= a[:-1]) * qa[1:] + (a[1:] >= a[:-1]) * qa[:-1]]
    cell = ((bt - t0) // (10 * SEC)).astype(int)
    N = int(secs // 10)
    ofi = np.bincount(cell, flow, N)[:N]
    ends = (b + a) / 2 / tick
    last = np.maximum(np.searchsorted(bt, t0 + np.arange(1, N + 1) * 10 * SEC) - 1, 0)
    move = np.diff(np.r_[ends[0], ends[last]])
    imb = (qty[:, 0] - qty[:, 5]) / np.maximum(qty[:, 0] + qty[:, 5], 1e-12)
    nxt = np.r_[np.diff(mid / tick), np.nan]
    signed = np.bincount(np.minimum(((x["ts"] - t0) // (10 * SEC)).astype(int), N - 1), np.where(x["buy"], 1, -1) * x["qty"] / q, N)[:N] if len(x["ts"]) else np.zeros(N)
    changes = np.count_nonzero(np.diff(ends))
    size = e["qty"][e["type"] == 1] / q
    edges = (0.5, *[v + 0.5 for v in SPREAD_BINS], np.inf)
    five = np.arange(t0, t1 - 299 * SEC, 300 * SEC)
    lo, hi = np.searchsorted(ts, five), np.searchsorted(ts, five + 300 * SEC)
    tv = np.searchsorted(x["ts"], np.r_[five, five[-1] + 300 * SEC])
    cum = np.r_[0.0, np.cumsum(x["qty"] / q)]
    avg = lambda v: [float(v[i:j].mean()) if j > i else None for i, j in zip(lo, hi)]  # noqa: E731
    return dict(
        price=price, minutes=secs / 60, spread_ticks=float(spread.mean()), spread_median=float(np.median(spread)), spread_bps=float((spread * tick / mid).mean() * 1e4),
        spread_hist=(np.histogram(spread, edges)[0] / len(spread)).tolist(), one_tick_share=float((spread < 1.5).mean()),
        depth_touch=float((qty[:, 0] + qty[:, 5]).mean() / 2), depth_touch_usd=float((qty[:, 0] + qty[:, 5]).mean() / 2 * price), depth5_usd=float(qty.sum(1).mean() / 2 * price),
        vol_1m_bps=float(r1.std() * 1e4), vol_day_pct=float(np.sqrt((r1**2).sum()) * 100), vol_1s_ticks=float(np.diff(mid / tick).std()), mid_changes_per_s=changes / secs,
        trades_per_min=len(x["ts"]) / secs * 60, volume=vol, volume_usd=vol * price, trade_size=float(np.mean(x["qty"]) / q) if len(x["ts"]) else None, hidden_share=float(x["qty"][x["hidden"]].sum() / max(x["qty"].sum(), 1)),
        adds_per_s=n["add"] / secs, cancels_per_s=n["cancel"] / secs, executions_per_s=(n["execute"] + n["hidden"]) / secs, events_per_s=len(e) / secs, order_size=float(np.median(size)) if len(size) else None,
        cancel_add=n["cancel"] / max(n["add"], 1), orders_per_trade=n["add"] / max(len(x["ts"]), 1),
        ofi_r2=(lambda c: None if c is None else c * c)(_corr(ofi, move)), ofi_std=float(ofi.std()), ofi_impact=float(np.polyfit(ofi / max(ofi.std(), 1e-9), move, 1)[0]) if ofi.std() > 0 else None,
        flow_r2=(lambda c: None if c is None else c * c)(_corr(signed, move)), imbalance_abs=float(np.abs(imb).mean()), imbalance_predicts=_corr(imb, nxt), counts=n,
        profile=dict(spread=avg(spread), depth=avg((qty[:, 0] + qty[:, 5]) / 2 * price), mid=avg(mid / ins.price_scale), volume=[float(cum[j] - cum[i]) for i, j in zip(tv, tv[1:])]))


SCORE = (("spread_bps", -1), ("depth5_usd", 1), ("volume_usd", 1), ("vol_1m_bps", -1))


def liquidity_scores(prints: dict[str, dict]) -> dict[str, float]:
    """0 to 100 inside the compared group: mean rank of tight spread, deep book, high turnover and low volatility."""
    names = list(prints)
    if len(names) < 2:
        return {n: None for n in names}
    tot = np.zeros(len(names))
    for key, sign in SCORE:
        v = sign * np.array([prints[n][key] for n in names])
        tot += np.argsort(np.argsort(v)) / (len(names) - 1)
    return dict(zip(names, (100 * tot / len(SCORE)).round(1).tolist()))
