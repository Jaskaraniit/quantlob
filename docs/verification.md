# Verification

A simulator is only as good as the reasons to believe it. This page lists the claims and what stands behind each of them. What is assumed rather than known is in [limitations.md](limitations.md).

## Claims and evidence

| Claim | Evidence |
|---|---|
| The book is right | Best quotes equal LOBSTER's own book on at least 99.99% of rows. The live Bitstamp book equalled independent exchange snapshots on 7,858 of 7,858 orders, and on 7,983 of 7,983 after 100 minutes and two repaired connection drops |
| Queue order is right | 97.6% to 99.5% of recorded executions hit the first order in the rebuilt queue |
| Fill logic is right | For about 2,000 random orders, the first fill is identical to that of a real matching engine that contained the order |
| The C++ is right | An independent Python engine produces the same fills to the share, on synthetic data and on real MSFT data |
| Adverse selection is realistic | Virtual orders lose about as much after a fill as the real orders directly in front of them |
| No look-ahead | Deleting all data after time T changes nothing before T |
| The faster engine is the same engine | 60 synthetic runs and 36 stored experiments are bit-identical to version 1, on both engine paths |
| Live is the same as replay | A recorded live session, sent through the normalizer and the engine again, gives the same tape, the same numbers per second and the same paper orders and fills, byte for byte. Tests cut the line, lose, repeat and damage messages, and the book must be right again |
| No real order can be sent | A search through every source file finds no address, call, word or key of order entry, and a connection that writes down every byte sees only subscriptions to public channels |
| The models are checked | Fill probability, markouts, volatility, queue and signals are held against later, unseen time on 22 sessions. The findings, good and bad, are in [audit.md](audit.md) |
| The browser shows the truth | Book, queue positions, live orders and P&L equal the C++ engine at random moments of every session |
| The tests work | 14 bugs planted on purpose in version 1 were all caught |

## Rules of the research

- **Train, validation, test** in time order. Tuning code receives a dataset with the test period physically removed.
- **Whole sessions** where several are installed: train on one day, choose on the next, test on a later, locked one. Sessions are never joined, and the procedure is also rolled forward over the earlier days.
- **Baseline and calibrated never mix.** The baseline has the same settings on every market, fixed before any was looked at, and is frozen together with the calibrated ones before the locked day is opened.
- **Every studied market is in the comparison,** the losing ones too. A test fails if one is missing. The rule that turns the comparison into an answer was written before the 2025 data were opened.
- **Locked test.** A window can be opened by one frozen configuration. Anything else raises `TestSetLocked`. Withdrawn results stay in the ledger with the reason.
- **Ranking** blends Sharpe, stability, drawdown, adverse selection, fill quality and inventory. Runs that hardly trade are not ranked.
- **Statistics:** block bootstrap intervals, Newey-West t-statistics, false-discovery control for signals, deflated Sharpe for the number of configurations tried.
- **Reproducible:** every experiment stores its configuration, data hash, engine hash and seed. `reproduce` checks that every fill is identical.

## Tests

| Suite | What it holds against what |
|---|---|
| Book, queue, equivalence | The engine against rules, invariants and a real matching engine |
| Reference | The engine against an independent implementation in Python |
| P&L, latency, inventory | Attribution against the cash account, limits, late cancels |
| Tape, replay, stream | Fast path, replay and live pieces against the plain simulation, bit by bit |
| Features, data, markets | No look-ahead; every kind of damage in a file has to be found |
| Research, cross, integrity | Statistics on known cases; no result hidden, no locked window opened twice, published numbers equal the registry |
| Live, hub, monitor | Lost, repeated, late and broken messages, silence, lost lines; the replay has to be identical |
| Safety | The search for order entry, also on files that must be found |
| Public | Nothing of an exchange in the repository, digests of the synthetic study, and everything a visitor must not be able to do |
| Browser | Every screen at several sizes; the book in the browser against the engine |
| Sanitizers | The engine with address and undefined-behavior checks |

`results/tests.json` is the record of the last complete run with all data installed. The badge on the front page shows the automatic tests, which run without exchange data.
