# Research report

**Question.** Does a market maker's edge survive queue position, latency, adverse selection, inventory and fees? And does what is found on one market hold on the next?

**Answer.** No robust edge was found: none of 22 studied sessions passes the checks. The mechanics of market making repeat across markets, the trading results do not.

This page is the short form. [results.md](results.md) is generated from the stored experiments and holds every table. The [report of all markets](multi_market_report.pdf) has the figures.

## Data

| Source | Markets | Sessions | Content |
|---|---|---|---|
| Nasdaq TotalView-ITCH 5.0, sample days 8 to 12 December 2025 | 15 stocks | 75 | Complete order-level feed, all price levels |
| LOBSTER samples, 21 June 2012 | AAPL, AMZN, GOOG, INTC, MSFT | 5 | Messages and book, ten price levels |
| Bitstamp, recorded by this project | BTCUSD, ETHUSD | 2 | Public order-level feed |

82 sessions, 17 markets, 271 million messages. Five of the stocks were studied on two occasions, which gives 22 studies. The data are not in the repository ([data.md](data.md)); what is there are the statistics of every study.

The sample is small in time: one week, one day in 2012, one evening per coin. Markets of the same day share its news.

## Method

1. **Calibrate** on the training session: fill intensity, queue depletion, signal weights, Hawkes intensities, volatility scale.
2. **Search** parameters on the training session, a few hundred configurations per market.
3. **Choose** on the validation session. The ranking blends Sharpe, stability, drawdown, adverse selection, fill quality and inventory. Runs that hardly trade are not ranked.
4. **Freeze** the configurations of all four strategies, plus an untuned baseline that is the same on every market.
5. **Open the locked test session once.** The program refuses a second look with another configuration. All four strategies are reported, not only the best one.

Sessions are never joined. Code that tunes gets a data object without the test period. Every opening of a test window stands in a ledger, also the ones that were withdrawn.

The rule that turns the comparison of markets into an answer, its behaviors and its thresholds were written down before the December 2025 data were opened.

## Assumptions

Everything here is a model, and every report lists it:

- Others do not react to our orders.
- 1 ms from market event to our order in the book, constant, split over four legs. Repeated from 0 to 250 ms.
- Fees of a typical published schedule. The 2012 schedule is used for the 2025 days too.
- Impact beyond the visible book by a square-root law with chosen coefficients.
- One venue. Orders on other exchanges are invisible.

## Results

<!-- chart: locked_tests -->

**Locked tests.** 88 tests: four strategies on 22 sessions. One shows a profit that can be told apart from zero, 19 a loss, 60 neither, 8 traded too little to say. With 88 tests about four would look significant by chance, and the one profit is inventory drift.

**Unseen days.** Train on one day, choose on the next, trade the third, and move on: 5 of 45 unseen market days made money.

<!-- chart: behaviors -->

**Behaviors.** Six of nine tested behaviors repeat on at least 80% of the sessions:

| Behavior | Holds on | |
|---|---|---|
| After a passive fill the price moves against the market maker within a second | 22 of 22 | general |
| The front of the queue is worth more than the back | 22 of 22 | general |
| Leaning against inventory narrows the spread of positions | 18 of 18 | general |
| The untuned fixed quoter loses money after costs | 21 of 22 | general |
| The captured spread does not cover that move | 19 of 22 | general |
| 250 ms of delay earn less than none | 18 of 22 | general |
| Resting orders of others lose to the aggressor as well | 16 of 22 | mixed |
| Reading order flow reduces adverse selection | 12 of 19 | mixed |
| A backtest that ignores the queue reports more profit | 9 of 22 | depends on the market |

58% of the differences in net P&L between markets are more than noise. The answer "the mechanics generalize, the results do not" sits close to the limit of its own rule, which asks for two thirds of the behaviors. On the 15 stocks of December 2025 alone the same rule would say that it generalizes. That check was added after the answer was known.

## Robustness

Each chosen strategy is run again with other delays, queue models, fees, spreads, quote sizes, position limits and impact coefficients, 500 times in a Monte Carlo of the model's own uncertainty, and with growing size. The verdict needs all of: profit under every queue model, profit at every delay up to 5 ms, value of a fill above zero, profit under every fee schedule, profit that is not mostly inventory drift, stability out of sample, a deflated Sharpe ratio above 0.95 for the number of configurations tried, and at least 100 fills. No session passes more than four of the eight.

## Are the models right?

Every forecast that the strategies use is held against later, unseen time ([audit.md](audit.md)):

- The fill model is well calibrated on stocks and hardly separates one order from another (Brier score 0.215 against 0.220 for the plain average).
- A fill earns less than half the spread on every market. The price has often moved before the fill.
- The signals are unbiased and almost worthless: they explain about half a percent of the next second.
- Volatility and queue depletion are useful but biased.

## A mistake worth telling

The first run showed Sharpe ratios up to 4.48. They were wrong: the simulator had credited fills when the exchange executed an order behind us while real orders were still ahead. The rule is now that a trade which real orders ahead of us did not get is never ours. The withdrawn runs are still in the registry, with the reason. [Numbers](results.md).

## Conclusion

On these data, with these assumptions, quoting around the mid does not earn enough to pay for being picked off. Results differ between markets by more than noise, so a profitable backtest on one market says little about the next. What carries over are the mechanics: queue priority has a price, delay costs, fills arrive when they are least wanted.

Nothing here says that market making cannot be profitable. Real market makers have rebates, queue positions, hedges and information that this simulator does not have.
