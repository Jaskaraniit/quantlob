"""Parameter grids for the four strategies that are compared."""
from __future__ import annotations

from ..config import STRATEGIES
from .calibration import signal_strategy
from .sweep import grid

S = STRATEGIES


def _strat(kind: str, p: dict, extra: dict | None = None) -> dict:
    return {"strategy": {"kind": S[kind], **p, **(extra or {})}}


def points(cal: dict, size: str = "full") -> list[tuple[str, dict, dict]]:
    """(label, reported parameters, config override). Half-spreads scale with the instrument's spread and volatility."""
    h0 = cal["price_step"] / 2 if cal["price_step"] > 1 else 0.5
    out = []
    for p in grid(dict(base_half_spread=[h0, h0 + max(0.5, 0.5 * h0), h0 + max(1.0, h0), h0 + max(2.0, 2 * h0)])):
        out.append(("fixed", p, _strat("fixed", p)))
    small = size == "small"
    # risk aversion is per tick and per quote of inventory, so it scales with 1/price step
    g = [x / cal["price_step"] for x in ([0.05, 0.3, 1.0] if small else [0.02, 0.1, 0.3, 1.0])]
    m = [0.25, 0.5, 1.0, 1.5]
    for p in grid(dict(gamma=g, spread_mult=m, horizon_s=[60] if small else [15, 60, 240])):
        out.append(("avellaneda_stoikov", p, _strat("avellaneda_stoikov", p)))
    for p in grid(dict(gamma=g, spread_mult=m, inv_penalty=[1.0] if small else [0.5, 1.0, 2.0])):
        out.append(("inventory_aware", p, _strat("inventory_aware", p)))
    for p in grid(dict(alpha_h=[5.0] if small else [1.0, 5.0, 10.0], alpha_scale=[1.0, 2.0] if small else [0.5, 1.0, 2.0], gamma=g,
                       spread_mult=m, hysteresis=[0.0] if small else [0.0, 0.25], size_coef=[0.0] if small else [0.0, 0.5])):
        q = {k: p[k] for k in ("gamma", "spread_mult", "hysteresis", "size_coef")}
        out.append(("signal", p, {"strategy": signal_strategy(cal, p["alpha_h"], p["alpha_scale"], inv_target_coef=0.5, inv_target_max=1.0, **q)}))
    return out
