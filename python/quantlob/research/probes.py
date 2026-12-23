"""What-if orders on recorded data: fill probability, value of queue position, checks against real orders."""
from __future__ import annotations

import numpy as np

from .. import _core
from ..data.dataset import ASK, BID, SEC, Dataset

MARK_S = (0.1, 1.0, 10.0)


def mid_path(ev: np.ndarray, tick: int) -> tuple[np.ndarray, np.ndarray]:
    """Mid price (ticks) after every timestamp with a two-sided book."""
    ts, px, _ = _core.book_series(ev, 1, 0)
    ok = (px[:, 0] > 0) & (px[:, 1] > px[:, 0])
    return ts[ok], (px[ok, 0] + px[ok, 1]) / 2 / tick


def asof(ts: np.ndarray, x: np.ndarray, at: np.ndarray) -> np.ndarray:
    i = np.searchsorted(ts, at, side="right") - 1
    return np.where((i >= 0) & (at <= ts[-1]), x[np.maximum(i, 0)], np.nan)


def touch_probes(ds: Dataset, t0: int, t1: int, every_s: float = 1.0, qty: int = 100, horizon_s: float = 10.0, kind: int = 0,
                 place: float | None = None, seed: int = 1, **qkw) -> dict:
    """Join the touch on both sides on a fixed time grid and hold every order for `horizon_s`."""
    ev = ds.window(t0, t1, tail_s=horizon_s + 60)
    grid = np.arange(t0, t1, int(every_s * SEC), dtype=np.int64)
    ts = np.repeat(grid, 2)
    side = np.tile(np.array([BID, ASK], np.int8), len(grid))
    n = len(ts)
    kw = dict(qkw) | ({} if place is None else {"place": np.full(n, place)})
    r = _core.run_probes(ev, ts, side, np.zeros(n, np.int64), np.full(n, qty), int(horizon_s * SEC), ds.instrument.tick, kind=kind, seed=seed, **kw)
    r |= {"ts": ts, "side": side.astype(float), "qty": np.full(n, float(qty)), "filled_any": r["ts_first"] > 0, "filled_full": r["ts_full"] > 0}
    mt, mm = mid_path(ev, ds.instrument.tick)
    px = r["price"] / ds.instrument.tick
    for h in MARK_S:
        after = asof(mt, mm, r["ts_first"] + int(h * SEC))
        r[f"edge_{h}"] = np.where(r["filled_any"], r["side"] * (after - px), np.nan)  # ticks per share, spread included
    keep = r["price"] > 0
    return {k: v[keep] for k, v in r.items()}


def _block_ci(x: np.ndarray, blk: np.ndarray, n: int = 500, seed: int = 0) -> tuple[float, float, float]:
    if len(x) == 0:
        return (np.nan, np.nan, np.nan)
    _, b = np.unique(blk, return_inverse=True)
    k = b.max() + 1
    w = np.random.default_rng(seed).multinomial(k, np.full(k, 1 / k), n).astype(float)
    m = (w @ np.bincount(b, x, k)) / np.maximum(w @ np.bincount(b, minlength=k), 1e-12)
    return float(x.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def queue_position_value(ds: Dataset, t0: int, t1: int, rebate_ticks: float, places=(0.0, 0.1, 0.25, 0.5, 0.75, 1.0), every_s: float = 1.0,
                         horizon_s: float = 60.0, mark_s: float = 10.0) -> dict:
    """Same moments, same prices, different places in line: the causal value of queue position."""
    rows = []
    for p in places:
        r = touch_probes(ds, t0, t1, every_s, horizon_s=horizon_s, place=p)
        f = r["filled_any"]
        e = r[f"edge_{mark_s}"][f]
        ok = ~np.isnan(e)
        m, lo, hi = _block_ci(e[ok], (r["ts"][f][ok] - t0) // (60 * SEC))
        ttf = (r["ts_first"][f] - r["ts"][f]) / SEC
        rows.append(dict(place=p, ahead_median=float(np.median(r["ahead0"])), fill_prob=float(f.mean()), time_to_fill_s=float(np.median(ttf)),
                         edge_ticks=m, lo=lo, hi=hi, net_ticks=m + rebate_ticks, net_lo=lo + rebate_ticks, net_hi=hi + rebate_ticks, n=int(ok.sum()),
                         value_per_order_ticks=float((m + rebate_ticks) * f.mean())))
    x, y = np.array([r["place"] for r in rows]), np.array([r["net_ticks"] for r in rows])
    if (y <= 0).all():
        need, note = None, "no queue position is profitable, not even the front"
    elif (y > 0).all():
        need, note = 1.0, "every queue position is profitable"
    else:
        i = int(np.argmax(y <= 0))
        need = float(np.interp(0, [y[i], y[i - 1]], [x[i], x[i - 1]])) if i > 0 else None
        note = f"break-even with about {need:.0%} of the queue ahead" if need is not None else "not monotone; read the table"
    sure = [r["place"] for r in rows if r["net_lo"] > 0]
    note += "; not significantly positive anywhere" if not sure else "; significantly positive only at the very front" if max(sure) == 0 else f"; significantly positive only up to {max(sure):.0%} of the queue ahead"
    return dict(rows=rows, breakeven_place=need, significant_up_to=max(sure) if sure else None, note=note, mark_s=mark_s, horizon_s=horizon_s, rebate_ticks=rebate_ticks)


def fill_curve(r: dict, horizons_s=(0.1, 0.5, 1, 2, 5, 10, 30, 60)) -> list[dict]:
    dt = np.where(r["filled_any"], (r["ts_first"] - r["ts"]) / SEC, np.inf)
    return [dict(horizon_s=h, fill_prob=float((dt <= h).mean())) for h in horizons_s]


def compare_with_real_orders(ds: Dataset, t0: int, t1: int, max_orders: int = 6000, seed: int = 0) -> dict:
    """Check the fill model against what happened to REAL orders in the data.

    For real orders that joined the touch, put a virtual order of the same size directly
    behind each one. Price-time priority then gives two testable predictions:
      1. while the real order rests, the virtual one must not be filled from the queue;
      2. when the real order trades, the virtual one should trade soon after or not at all.
    """
    ev = ds.window(t0, t1, warmup_s=60, tail_s=120)
    o = _core.order_outcomes(ev, t0, t1)
    n = len(o["ts"])
    if n == 0:
        return {"n": 0}
    pick = np.sort(np.random.default_rng(seed).permutation(n)[:max_orders])
    o = {k: v[pick] for k, v in o.items()}
    p = _core.run_probes(ev, o["ts"], o["side"], o["price"], o["qty"], 120 * SEC, ds.instrument.tick)
    placed = p["price"] > 0
    executed = (o["executed"] >= o["qty"]) & placed
    cancelled = (o["executed"] == 0) & (o["ts_end"] > 0) & placed
    end = np.where(o["ts_end"] > 0, o["ts_end"], np.iinfo(np.int64).max)
    early = placed & (p["ts_first"] > 0) & (p["ts_first"] < end)
    delay = (p["ts_first"] - o["ts_end"])[executed & (p["ts_first"] > 0)] / SEC
    # Adverse selection of real maker orders against the virtual order right behind them, in ticks, spread included
    mt, mm = mid_path(ev, ds.instrument.tick)
    px = o["price"] / ds.instrument.tick
    pair = executed & (p["ts_first"] > 0)
    edge = {}
    for h in (1, 10):
        a = o["side"] * (asof(mt, mm, o["ts_exec"] + h * SEC) - px)
        b = o["side"] * (asof(mt, mm, p["ts_first"] + h * SEC) - px)
        blk = (o["ts"] - t0) // (60 * SEC)
        edge[f"{h}s"] = dict(real=_block_ci(a[executed & ~np.isnan(a)], blk[executed & ~np.isnan(a)]), virtual=_block_ci(b[pair & ~np.isnan(b)], blk[pair & ~np.isnan(b)]))
    fill_after = lambda s: float(((p["ts_first"] > 0) & (p["ts_first"] - o["ts_end"] <= s * SEC))[executed].mean()) if executed.any() else None  # noqa: E731
    return dict(n=int(placed.sum()), real_executed=int(executed.sum()), real_cancelled=int(cancelled.sum()),
                real_execution_rate=float(executed.sum() / placed.sum()),
                filled_before_order_ahead=int(early.sum()),
                filled_before_order_ahead_by_queue=int((early & (p["reason"] == 0)).sum()),
                probe_filled_within_0ms=fill_after(0.0), probe_filled_within_1s=fill_after(1), probe_filled_within_10s=fill_after(10),
                delay_median_s=float(np.median(delay)) if len(delay) else None, edge=edge)


def calibrate_phi(ds: Dataset, t0: int, t1: int, every_s: float = 2.0) -> dict:
    """phi for the depletion model: how much of the cancelled size was ahead of us, relative to uniform cancellation."""
    base = touch_probes(ds, t0, t1, every_s, horizon_s=30, kind=0)
    truth = base["cancel_ahead"].sum()
    lo, hi = 0.0, 1.5
    f = lambda phi: touch_probes(ds, t0, t1, every_s, horizon_s=30, kind=2, phi=phi)["cancel_ahead"].sum()  # noqa: E731
    for _ in range(9):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) < truth else (lo, mid)
    return dict(phi=(lo + hi) / 2, cancelled_ahead_true=float(truth))
