"""Run configuration: plain nested dicts, so every experiment can be stored as JSON."""
from __future__ import annotations

import copy

from .data.dataset import SEC, Dataset

STRATEGIES = {"fixed": 0, "avellaneda_stoikov": 1, "inventory_aware": 2, "signal": 3}
QUEUE_MODELS = {"fifo": 0, "probabilistic": 1, "depletion": 2, "conservative": 3, "naive": 4}

# Positive = cost, negative = rebate. Per-share numbers in USD.
# MODEL ASSUMPTION: 2012 schedules are typical published levels, not a specific member's bill.
FEES = {
    "zero": {},
    # NASDAQ 2012: add ~$0.0020 rebate (base), take $0.0030; SEC section 31 and FINRA TAF on sells
    "nasdaq_base": dict(maker_per_unit=-0.0020, taker_per_unit=0.0030, sell_bps=0.224, sell_per_unit=0.000119),
    "nasdaq_top_tier": dict(maker_per_unit=-0.0029, taker_per_unit=0.0030, sell_bps=0.224, sell_per_unit=0.000119),
    "nasdaq_no_rebate": dict(maker_per_unit=0.0, taker_per_unit=0.0030, sell_bps=0.224, sell_per_unit=0.000119),
    # crypto spot, on notional
    "crypto_retail": dict(maker_bps=30.0, taker_bps=40.0),
    "crypto_mid": dict(maker_bps=8.0, taker_bps=12.0),
    "crypto_best": dict(maker_bps=0.0, taker_bps=3.0),
}


def latency(total_ms: float, jitter: float = 0.0) -> dict:
    """Split a tick-to-exchange latency over its legs: feed 40%, decision 10%, network 40%, exchange 10%."""
    ns = total_ms * 1e6
    return dict(feed_ns=int(0.4 * ns), decision_ns=int(0.1 * ns), network_ns=int(0.4 * ns), exchange_ns=int(0.1 * ns), jitter=jitter)


def base_config(ds: Dataset, **over) -> dict:
    ins = ds.instrument
    cfg = dict(
        tick=ins.tick, price_scale=ins.price_scale, qty_scale=ins.qty_scale, seed=1, equity_interval_ns=SEC,
        latency=latency(1.0), fees=dict(FEES["zero"]), impact=dict(eta=0.5, perm_frac=0.3, horizon_s=60.0, signal_kappa=0.0),
        queue=dict(kind=QUEUE_MODELS["fifo"], prob_power=1.0, phi=1.0),
        strategy=dict(kind=STRATEGIES["inventory_aware"], quote_qty=100, base_half_spread=0.5, gamma=0.05, k=1.0, A=1.0),
        risk=dict(max_pos=1000, emergency_pos=0, max_loss=0.0),
        features=dict(windows=[10, 50, 100, 500]),
    )
    return merge(cfg, over)


def merge(base: dict, over: dict) -> dict:
    """Recursive update that returns a new dict. Dotted keys address nested values."""
    out = copy.deepcopy(base)
    for k, v in over.items():
        if "." in k:
            head, rest = k.split(".", 1)
            out[head] = merge(out.get(head, {}), {rest: v})
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out
