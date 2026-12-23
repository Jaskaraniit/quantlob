"""Metrics and exact P&L attribution."""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from .sim import HORIZONS_MS, RunResult

AS_HORIZON_MS = 1000  # where "adverse selection" ends and "inventory P&L" begins
REASONS = {0: "queue", 1: "trade_through", 2: "crossing_order", 3: "hidden", 4: "taker"}


def attribution(r: RunResult, horizon_ms: int = AS_HORIZON_MS) -> dict:
    """Split net P&L into parts that add up exactly.

    For a fill with side s, price p, mid m0 just before it, mid mh after `horizon` and final mid M:
        s*q*(M-p) = s*q*(m0-p)   spread capture (maker) or slippage (taker)
                  + s*q*(mh-m0)  adverse selection (maker only)
                  + s*q*(M-mh)   inventory P&L
    Fees and modelled impact are then subtracted. The total must equal the simulator's
    own cash accounting; a mismatch raises.
    """
    f, ins = r.fills, r.instrument
    e = r.equity[-1]
    tv, last = ins.tick_value, float(e["mid"])
    out = dict.fromkeys(("spread_capture", "adverse_selection", "inventory", "slippage", "impact", "fees"), 0.0)
    if len(f):
        v = f["side"] * (f["qty"] / ins.qty_scale) * tv
        mk = f["maker"] == 1
        mh = r.mids_after[:, HORIZONS_MS.index(horizon_ms)]
        mh = np.where(np.isnan(mh), last, mh)
        edge = v * (f["mid_pre"] - f["price"])
        out["spread_capture"] = float(edge[mk].sum())
        out["slippage"] = float(edge[~mk].sum())
        out["adverse_selection"] = float((v * (mh - f["mid_pre"]))[mk].sum())
        out["inventory"] = float((v * (last - np.where(mk, mh, f["mid_pre"]))).sum())
        out["fees"] = -float(f["fee"].sum())
        out["impact"] = -float(f["impact"].sum())
    out["gross"] = out["spread_capture"] + out["adverse_selection"] + out["inventory"] + out["slippage"]
    out["net"] = out["gross"] + out["fees"] + out["impact"]
    book = float(e["cash"] + e["pos"] / ins.qty_scale * e["mid"] * tv - e["fees"] - e["impact"])
    scale = max(1.0, abs(book), float(np.abs(f["fee"]).sum()) if len(f) else 0, abs(out["spread_capture"]))
    if abs(book - out["net"]) > 1e-6 * scale:
        raise AssertionError(f"attribution {out['net']} does not match accounting {book}")
    return out


def markouts(r: RunResult, mask: np.ndarray | None = None, block_s: float = 60, n_boot: int = 400, seed: int = 0) -> dict:
    """Quantity-weighted markouts per horizon, in bps and ticks.

    vs_price: s*(mid_h - fill price), what a fill is worth after h. Spread included.
    vs_mid:   s*(mid_h - mid before the fill), pure adverse selection.
    Confidence intervals come from a bootstrap over time blocks: fills arrive in bursts
    and are not independent.
    """
    f = r.fills
    sel = np.ones(len(f), bool) if mask is None else mask
    f, mids = f[sel], r.mids_after[sel]
    out = {"n": int(len(f)), "horizons_ms": list(HORIZONS_MS)}
    if len(f) == 0:
        return out
    q = f["qty"].astype(float)
    blk = ((f["ts"] - r.t0) // int(block_s * 1e9)).astype(np.int64)
    _, blk = np.unique(blk, return_inverse=True)
    nb = blk.max() + 1
    rng = np.random.default_rng(seed)
    draw = rng.multinomial(nb, np.full(nb, 1 / nb), size=n_boot).astype(float) if nb > 1 else None
    for name, ref in (("vs_price", f["price"]), ("vs_mid", f["mid_pre"])):
        rows = {"ticks": [], "bps": [], "lo_ticks": [], "hi_ticks": []}
        for j in range(mids.shape[1]):
            m = mids[:, j]
            ok = ~np.isnan(m)
            x = f["side"][ok] * (m[ok] - ref[ok])
            w = q[ok]
            if w.sum() == 0:
                for k in rows:
                    rows[k].append(None)
                continue
            mean = float((x * w).sum() / w.sum())
            rows["ticks"].append(mean)
            rows["bps"].append(float((x / ref[ok] * w).sum() / w.sum() * 1e4))
            if draw is None:
                rows["lo_ticks"].append(None), rows["hi_ticks"].append(None)
            else:
                num, den = np.bincount(blk[ok], x * w, nb), np.bincount(blk[ok], w, nb)
                b = (draw @ num) / np.maximum(draw @ den, 1e-12)
                lo, hi = np.percentile(b, [2.5, 97.5])
                rows["lo_ticks"].append(float(lo)), rows["hi_ticks"].append(float(hi))
        out[name] = rows
    return out


def net_curve(r: RunResult) -> tuple[np.ndarray, np.ndarray]:
    e, ins = r.equity, r.instrument
    return e["ts"], e["cash"] + e["pos"] / ins.qty_scale * e["mid"] * ins.tick_value - e["fees"] - e["impact"]


def bucket_pnl(r: RunResult, seconds: float = 60) -> np.ndarray:
    """Net P&L per time bucket (the last bucket also holds the final flattening)."""
    ts, net = net_curve(r)
    n = max(1, int(round((r.t1 - r.t0) / (seconds * 1e9))))
    edges = r.t0 + (np.arange(1, n + 1) * seconds * 1e9).astype(np.int64)
    i = np.searchsorted(ts, edges, side="right") - 1
    v = np.where(i >= 0, net[np.maximum(i, 0)], 0.0)
    v[-1] = net[-1]
    return np.diff(np.concatenate([[0.0], v]))


@lru_cache(maxsize=16)
def _block_index(m: int, block: int, n: int, seed: int) -> np.ndarray:
    """Which observations each resample uses. The same for every run with the same number of minutes, so it is kept."""
    k = int(np.ceil(m / block))
    start = np.random.default_rng(seed).integers(0, m, (n, k))
    idx = ((start[:, :, None] + np.arange(block)).reshape(n, -1)[:, :m] % m).astype(np.intp)
    idx.flags.writeable = False
    return idx


def block_bootstrap_mean(x: np.ndarray, block: int = 5, n: int = 2000, seed: int = 0) -> np.ndarray:
    """Circular block bootstrap of the mean; keeps short-range dependence."""
    x = np.asarray(x, float)
    return x[_block_index(len(x), block, n, seed)].mean(axis=1)


def sharpe_stats(pnl: np.ndarray, seed: int = 0) -> dict:
    """Session Sharpe = mean/std*sqrt(#buckets): the t-statistic of one session's P&L if buckets were independent."""
    n = len(pnl)
    sd = float(pnl.std(ddof=1)) if n > 1 else 0.0
    if sd == 0:
        return dict(sharpe_session=0.0, sharpe_lo=0.0, sharpe_hi=0.0, p_value=1.0, buckets=n)
    boot = block_bootstrap_mean(pnl, seed=seed)
    s = np.sqrt(n) / sd
    # one-sided p-value for "mean P&L > 0", bootstrap centred on the null
    p = float((boot - pnl.mean() >= pnl.mean()).mean()) if pnl.mean() > 0 else 1.0
    return dict(sharpe_session=float(pnl.mean() * s), sharpe_lo=float(np.percentile(boot, 2.5) * s),
                sharpe_hi=float(np.percentile(boot, 97.5) * s), p_value=max(p, 1 / len(boot)), buckets=n)


def max_drawdown(net: np.ndarray) -> float:
    peak = np.maximum.accumulate(np.concatenate([[0.0], net]))
    return float((peak - np.concatenate([[0.0], net])).max())


def compute_metrics(r: RunResult) -> dict:
    ins, f, o, e, s = r.instrument, r.fills, r.orders, r.equity, r.stats
    at = attribution(r)
    pnl = bucket_pnl(r)
    _, net = net_curve(r)
    mk = f["maker"] == 1
    units = f["qty"] / ins.qty_scale
    vol, mvol = float(units.sum()), float(units[mk].sum())
    m = {f"pnl_{k}": v for k, v in at.items()} | sharpe_stats(pnl)
    m["max_drawdown"] = max_drawdown(net)
    # --- orders
    p = o[(o["aggressive"] == 0) & (o["status"] != 3) & (o["ts_arrive"] > 0)]
    nq = max(1, len(p))
    hit, full = p["filled"] > 0, p["filled"] >= p["qty"]
    life = (p["ts_end"] - p["ts_arrive"]) / 1e9
    ttf = (p["ts_first_fill"][hit] - p["ts_arrive"][hit]) / 1e9
    med = lambda x: float(np.median(x)) if len(x) else None  # noqa: E731
    m |= dict(quotes=int(len(p)), fills=int(len(f)), maker_fills=int(mk.sum()), taker_fills=int((~mk).sum()),
              fill_rate=float(hit.sum() / nq), partial_fill_rate=float((hit & ~full).sum() / nq),
              cancel_rate=float((p["status"] == 2).sum() / nq), reject_rate=float(s["rejects"] / max(1, len(o))),
              late_cancels=int(s["late_cancels"]), quote_life_median_s=med(life), time_to_fill_median_s=med(ttf),
              queue_ahead_all=med(p["ahead0"] / ins.qty_scale), queue_ahead_filled=med(p["ahead0"][hit] / ins.qty_scale),
              volume=vol, maker_volume=mvol, participation=mvol / max(r.market_volume, 1e-12), market_volume=r.market_volume)
    # --- spreads per unit, ticks
    if mvol > 0:
        w = f["qty"][mk] / f["qty"][mk].sum()
        cap = f["side"][mk] * (f["mid_pre"][mk] - f["price"][mk])
        mh = r.mids_after[mk][:, HORIZONS_MS.index(AS_HORIZON_MS)]
        mh = np.where(np.isnan(mh), e["mid"][-1], mh)
        m |= dict(half_spread_captured_ticks=float((cap * w).sum()), effective_spread_ticks=float(2 * (cap * w).sum()),
                  adverse_selection_ticks=float((f["side"][mk] * (mh - f["mid_pre"][mk]) * w).sum()),
                  realized_half_spread_ticks=float((f["side"][mk] * (mh - f["price"][mk]) * w).sum()),
                  net_per_unit_ticks=at["net"] / vol / ins.tick_value,
                  improving_quote_share=float(np.sum(w * (o["joined_touch"][f["order"][mk]] == 2))),
                  fill_reasons={REASONS[i]: float(w[f["reason"][mk] == i].sum()) for i in range(4)})
    else:
        m |= dict.fromkeys(("half_spread_captured_ticks", "effective_spread_ticks", "adverse_selection_ticks", "realized_half_spread_ticks",
                            "net_per_unit_ticks", "improving_quote_share")) | {"fill_reasons": {}}
    # --- latency cost: how far the mid moved against us between decision and arrival
    ok = (o["ts_arrive"] > 0) & (o["mid_arrive"] > 0) & (o["filled"] > 0)
    m["latency_cost"] = float((-(o["side"][ok] * (o["mid_arrive"][ok] - o["mid_decision"][ok])) * o["filled"][ok]).sum() / ins.qty_scale * ins.tick_value
                              ) if ok.any() else 0.0
    # --- inventory
    in_session = (e["ts"] >= r.t0) & (e["ts"] <= r.t1)
    pos = e["pos"][in_session] / ins.qty_scale
    cap_ = r.config["risk"]["max_pos"] / ins.qty_scale
    m |= dict(inventory_mean=float(pos.mean()) if len(pos) else 0.0, inventory_std=float(pos.std()) if len(pos) else 0.0,
              inventory_max=float(np.abs(f["pos_after"]).max() / ins.qty_scale) if len(f) else 0.0,
              time_outside_half_limit=float((np.abs(pos) > 0.5 * cap_).mean()) if len(pos) else 0.0,
              final_position=float(e["pos"][-1] / ins.qty_scale))
    # --- predicted against realized fill probability
    g = p[~np.isnan(p["p_fill"])]
    if len(g):
        m["fill_prob_mean_predicted"] = float(g["p_fill"].mean())
    return m
