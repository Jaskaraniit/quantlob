"""One simulation from start to end, on the synthetic market. PYTHONPATH=python python examples/first_simulation.py"""
from quantlob import sim
from quantlob.config import FEES, base_config, latency
from quantlob.data.adapters import load_dataset
from quantlob.data.dataset import SEC

ds = load_dataset("demo_SYNTH")  # DEMO DATA: order flow made from a seed
t0, t1 = ds.t0 + 60 * SEC, ds.t0 + 1260 * SEC

print(f"{ds.name}: {len(ds):,} messages, 20 minutes simulated\n")
print(f"{'delay':>8} {'queue model':>14} {'fills':>7} {'net P&L':>10} {'adverse selection':>18}")
for ms in (0, 1, 10, 100):
    for queue in ("fifo", "naive"):
        cfg = base_config(ds, **{"latency": latency(ms), "fees": FEES["nasdaq_base"], "queue.kind": {"fifo": 0, "naive": 4}[queue], "strategy": dict(kind=0, base_half_spread=1.0, quote_qty=100)})
        m = sim.run(ds, cfg, t0, t1).metrics
        print(f"{ms:>5} ms {queue:>14} {m['maker_fills']:>7} {m['pnl_net']:>10.2f} {m['adverse_selection_ticks']:>12.2f} ticks")
print("\nThe naive model fills on the first trade at our price. The difference between its rows and the others is what a backtest without a queue makes up.")
