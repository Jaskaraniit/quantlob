"""Why did the strategy place this quote? Rebuilds every term of the quoting formula from the features at the decision.

    fair value  = mid + signal
    reservation = fair value - skew * (inventory - target)
    half spread = base + volatility part + flow part
The rebuilt numbers are checked against what the engine recorded; a mismatch is an error, not a rounding note.
"""
from __future__ import annotations

import numpy as np

from .. import _core
from ..sim import RunResult

NAMES = list(_core.feature_names)


def explain(r: RunResult, ts: np.ndarray, x: np.ndarray) -> dict[str, np.ndarray]:
    """`ts`, `x`: batch end times and features of the window. One row per order of `r`; terms in ticks."""
    o, c = r.orders, r.config
    s = c["strategy"]
    kind, g, k = s["kind"], max(s.get("gamma", 0.05), 1e-9), max(s.get("k", 1.0), 1e-9)
    f = x[np.searchsorted(ts, o["ts_decision"])]
    col = lambda n: f[:, NAMES.index(n)]  # noqa: E731
    sigma = np.maximum(col("vol"), 1e-4)
    n = len(o)
    signal, target, shift = np.zeros(n), np.full(n, s.get("inv_target", 0.0)), np.zeros(n)
    base, vol, flow = np.full(n, float(s.get("base_half_spread", 0.5))), np.zeros(n), np.zeros(n)
    contrib = {}
    if kind == 3:
        w = {m: v for m, v in s.get("weights", {}).items() if v}
        contrib = {m: v * col(m) for m, v in w.items()}
        cap = s.get("alpha_cap", 3.0)
        signal = np.clip(sum(contrib.values(), np.zeros(n)), -cap, cap)
        m = s.get("inv_target_max", 0.0)
        target = target + np.clip(signal * s.get("inv_target_coef", 0.0), -m, m)
    mult, l1 = s.get("spread_mult", 1.0), np.log1p(g / k)
    if kind == 1:
        tau = np.clip((c["t_end"] - o["ts_decision"]) * 1e-9, 0, s.get("horizon_s", 60))
        shift = g * sigma**2 * tau * s.get("inv_penalty", 1.0)
        base, vol = np.full(n, l1 / g * mult), 0.5 * g * sigma**2 * tau * mult
    elif kind >= 2:
        c2 = np.sqrt(sigma**2 * g / (2 * k * max(s.get("A", 1.0), 1e-9)) * np.exp((1 + k / g) * l1))
        shift = c2 * s.get("inv_penalty", 1.0)
        base = np.full(n, l1 / g * mult)
        vol = 0.5 * c2 * mult + s.get("vol_coef", 0.0) * sigma
        flow = s.get("flow_coef", 0.0) * np.abs(col("trade_imb_w1"))
    inv = o["pos_known"] / s["quote_qty"]
    skew = -shift * (inv - target)
    # Aggressive orders close a position when quoting has stopped, and an operator can place orders by hand. Both only repeat the
    # last quote and are not explained by the formula.
    q = (o["aggressive"] == 0) & (o["manual"] == 0 if "manual" in o.dtype.names else True)
    err = np.abs(o["mid_decision"] + signal + skew - o["reservation"])[q], np.abs(base + vol + flow - o["half_spread"])[q]
    worst = max((float(e.max()) for e in err if len(e)), default=0.0)
    if worst > 1e-6 * max(1.0, float(np.abs(o["reservation"][q]).max(initial=1))):
        raise AssertionError(f"quote explanation differs from the engine by {worst} ticks")
    return dict(signal=signal, skew=skew, base=base, vol=vol, flow=flow, target=target, contrib=contrib, inv=inv,
                hawkes=np.stack([col(m) for m in ("hawkes_buy", "hawkes_sell", "hawkes_cancel", "hawkes_add")], 1), micro=col("micro_dev"), imb5=col("imb5"), ofi=col("ofi_w1"), timb=col("trade_imb_w1"))
