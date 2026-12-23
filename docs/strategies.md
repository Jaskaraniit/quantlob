# Strategies

Four strategies exist. All of them reduce to the same three visible numbers: a reservation price *r*, a half spread *h* and sizes. So every quote can be explained from its record, which is what the screen Why This Quote does.

Notation: *s* mid price in ticks, *q* inventory in units of one quote, σ volatility in ticks per √second, γ risk aversion, *k* and *A* from the fill intensity λ(δ) = A·e^(−kδ) of quotes at distance δ.

| Strategy | Reservation price | Half spread |
|---|---|---|
| **Fixed spread** | s | constant |
| **Avellaneda-Stoikov** | s − q·γ·σ²·τ | ½·γ·σ²·τ + (1/γ)·ln(1 + γ/k) |
| **Inventory-aware**, asymptotic quotes of Guéant, Lehalle and Fernandez-Tapia | s − q·c₂ | (1/γ)·ln(1 + γ/k) + c₂/2 |
| **Signal-enhanced** | as inventory-aware, around s + α | the same |

with c₂ = √( σ²γ/(2kA) · (1 + γ/k)^(1 + k/γ) ) and τ the shorter of the remaining session and a rolling horizon. α is a weighted sum of features, capped at a few ticks: queue imbalance, order flow imbalance, trade imbalance, microprice, Hawkes intensities. Its weights are fitted on training data with control of false discoveries.

Quotes are rounded away from the mid, never cross the book, and are not placed further than a set number of ticks from it.

## Risk engine

It stands between strategy and exchange and cannot be switched off:

- hard position limit that counts orders in flight,
- loss limit that halts for the rest of the session,
- emergency level at which the position is flattened,
- for paper accounts also limits on order size, position value, open orders and message rate, and a kill switch.

## Your own strategy

In Python, a function is enough. It gets the book, all features and the known position, and returns the quote:

```python
def quote(m):                                   # prices in ticks
    r = m["mid"] - 0.5 * m["position"] / 100    # lean against the inventory
    return r, 1.0, 1.0, 100, 100                # reservation, half spreads, sizes

result = quantlob.sim.run(dataset, config, t0, t1, strategy=quote)
```

[examples/custom_strategy.py](https://github.com/Jaskaraniit/quantlob/blob/main/examples/custom_strategy.py) is a complete, running example. In C++, derive from `Strategy` in `strategy.hpp`; that is about fifty times as fast and works in parameter sweeps.

Does one of them make money? [No robust edge was found](results.md) on any of 22 sessions.
