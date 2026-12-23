"""A strategy written in Python. PYTHONPATH=python python examples/custom_strategy.py

It quotes one tick around the microprice and leans against its inventory. The engine calls it with what has already reached us, puts
the quotes on the tick grid, checks them against the risk limits, delays them and lets them wait in the queue.
"""
from quantlob import sim
from quantlob.config import FEES, base_config, latency
from quantlob.data.adapters import load_dataset
from quantlob.data.dataset import SEC

SIZE = 100


def quote(m: dict):
    """`m`: ts, bid, ask, bid_qty, ask_qty, mid (ticks), position, features. Returns reservation price, half spreads, sizes."""
    fair = m["mid"] + m["features"]["micro_dev"]
    skew = 0.3 * m["position"] / SIZE
    return fair - skew, 1.0, 1.0, SIZE, SIZE


if __name__ == "__main__":
    ds = load_dataset("demo_SYNTH")
    t0, t1 = ds.t0 + 60 * SEC, ds.t0 + 360 * SEC
    cfg = base_config(ds, latency=latency(1.0), fees=FEES["nasdaq_base"])
    r = sim.run(ds, cfg, t0, t1, strategy=quote)
    m = r.metrics
    for k in ("quotes", "maker_fills", "fill_rate", "pnl_net", "pnl_spread_capture", "pnl_adverse_selection", "pnl_inventory", "pnl_fees"):
        print(f"{k:24s} {m[k]:12.4f}")
    parts = sum(m[k] for k in ("pnl_spread_capture", "pnl_adverse_selection", "pnl_inventory", "pnl_slippage", "pnl_impact", "pnl_fees"))
    print(f"{'sum of the parts':24s} {parts:12.4f}   equal to the cash account, or the run fails")
