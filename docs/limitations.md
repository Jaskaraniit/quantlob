# Limitations

QUANTLOB is a platform for research and simulation. Read a result with this list next to it.

## Of the simulation

- **Nobody reacts to us.** History is replayed as it was. Least believable for quotes inside the spread and for large size.
- **Impact is assumed.** Coefficients of the square-root law are chosen, not estimated.
- **Delay is assumed.** Constant per leg by default. The delay of an order to an exchange was never measured, because no order was ever sent. QUANTLOB does not claim exchange-level latency.
- **Fees are published schedules,** not the bill of a member. Data, connectivity and clearing costs are left out. The schedule of 2012 is used for 2025 as well.
- **One venue.** No consolidated quote, no other exchanges, no hedging.
- **Queue places on price-level data are estimates.** On Binance.US neither a place in the queue nor a fill can be verified.
- LOBSTER shows ten price levels. Orders placed out of view are inferred from their later messages. This restores who stood in a queue, never prices, sizes or trades.

## Of the evidence

- One week in December 2025, one day in June 2012, one evening per coin. Nothing here speaks about other times.
- Markets of one day share its news, so 22 sessions are fewer than 22 independent observations.
- The answer about generalization is close to the limit of its own rule.
- **No edge was found,** and the search was not exhaustive.
- Live sessions lasted 8 to 11 minutes. That validates the plumbing, not a strategy.
- The fill model hardly separates one order from another, and half the spread is more than a fill earns on every market.

## Of the public copy

- Exchange data are not included, so screens that need messages, books or prices of a real market are only complete with the [synthetic market](getting-started.md) or after [installing the data](data.md).
- The static site has no live data and no paper trading. Both need the server process.
- The synthetic market has predictable patterns built in. A profit there shows that the pipeline can find one, nothing else.
- Tests that need exchange data are skipped in a fresh clone and in the automatic tests. The complete run is recorded in `results/tests.json`.

## Of the software

- The largest day (NVDA, 16 million messages) needs up to 4.6 GB of memory for a moment.
- Heavy replay work in the same server process delays live processing. Alerts report it.
- Built and tested on Linux with GCC. macOS should work, Windows needs WSL 2 or Docker.
- Results are bit-identical on one kind of processor. Between processors, forecasts and fitted parameters can differ in the last digits; orders, fills and P&L of the synthetic study did not ([Reproducibility](../REPRODUCIBILITY.md)).

## What it is not

Not investment advice, not a trading system, and not evidence of future profit. There is no way to send a real order, and adding one is outside this project.
