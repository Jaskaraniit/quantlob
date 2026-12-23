# Execution

## The life of an order

Decision → risk check → delay → arrival → resting in the queue → filled, partly filled, cancelled or rejected.

- **Post-only.** A quote that would trade on arrival is rejected, as exchanges do.
- **Requoting.** A quote is replaced when the target price moves by more than the hysteresis. The new order goes to the back of its queue.
- **Late cancels.** A cancel on its way does not protect the order. These fills are counted separately.
- **Aggressive orders** happen only to flatten a position. They walk the visible book level by level.

## Costs

| | Model |
|---|---|
| Fees | A published schedule, per share or in basis points, with regulatory fees on sells. Not the bill of a particular member |
| Impact of aggressive orders | Beyond the visible book: η · σ · √(Q/V) ticks, of which a part stays. Coefficients are chosen, not estimated |
| Impact of passive orders | Off by default. Optional cost for the imbalance that our own size displays |

## Where the P&L comes from

Every fill is split so that the parts add up to the cash account. If they do not, the run fails.

| Part | Definition |
|---|---|
| Spread capture | Distance of the fill from the mid at that moment |
| Adverse selection | Move of the mid against the position in the first second after a passive fill |
| Inventory | What the position earned or lost after that second |
| Slippage | Cost of aggressive orders against the mid |
| Impact, fees | As above |

**Markouts** follow the mid for 1 ms to 30 s after each fill. They answer the question of a market maker directly: was the fill worth having? Intervals come from a block bootstrap over time, because fills cluster.

## What is not modelled

Nobody reacts to our orders. That is least believable for quotes that improve the price and for large size, so the share of such quotes is reported with every result. Other venues, hidden queue positions and exchange-specific order types are not modelled.
