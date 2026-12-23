"""The untuned strategies. One set of settings for every market, fixed before any market was looked at.

Only measured units differ between markets: the usual spread, the fill intensity and the signal weights estimated on training data.
No setting is chosen by profit, so differences between markets are differences between markets.
"""
from __future__ import annotations

from ..config import merge
from .calibration import signal_strategy

LABEL = "same settings on every market, nothing tuned"


def baseline(cal: dict) -> dict[str, dict]:
    """Config overrides per strategy, in the middle of the range that calibration may choose from."""
    step = cal["price_step"]
    g = 0.3 / step
    return dict(fixed={"strategy": dict(kind=0, base_half_spread=step / 2 if step > 1 else 0.5)},
                avellaneda_stoikov={"strategy": dict(kind=1, gamma=g, spread_mult=1.0, horizon_s=60)},
                inventory_aware={"strategy": dict(kind=2, gamma=g, spread_mult=1.0, inv_penalty=1.0)},
                signal={"strategy": signal_strategy(cal, 5.0, 1.0, inv_target_coef=0.5, inv_target_max=1.0, gamma=g, spread_mult=1.0, hysteresis=0.0, size_coef=0.0)})


def baseline_configs(base: dict, cal: dict) -> dict[str, dict]:
    return {f: merge(base, o) for f, o in baseline(cal).items()}
