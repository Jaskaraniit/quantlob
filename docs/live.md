# Live data and paper trading

QUANTLOB works in three modes. The switch is in the header, and the line below it always says what kind of data you see and what happens to orders.

| Mode | Data | Orders |
|---|---|---|
| REPLAY | recorded sessions, also your own live recordings | simulated |
| LIVE | a running market | none: strategies only decide |
| PAPER | a running market | simulated, never sent |

**There is no real trading in this version, and no switch that turns it on.** The live package reads no key, no account and no password. It only knows public market data, by `GET` and by subscription. The list of requests the page can make has no order entry in it, and a test fails if one appears (`test_nothing_can_send_an_order_to_an_exchange`).

`python -m quantlob safety` searches the complete source code, Python, C++, JavaScript and tests, for four things: addresses that are not public market data, network calls in the wrong place or with a body, the words of order entry, and keys. Its answer is `REAL ORDER SUBMISSION = IMPOSSIBLE` or a list of files and lines. The search itself is tested with files that must be found. Another test runs strategies and orders by hand on a connection that writes down every byte that leaves: subscriptions to public channels, nothing else. The result is on the Checks screen.

## Start

```bash
python -m quantlob serve
```

Open http://127.0.0.1:8765 and choose LIVE or PAPER. The published copy of the terminal cannot do this; live data need the local server.

| Exchange | Markets | What it shows |
|---|---|---|
| Bitstamp | BTCUSD, ETHUSD | every order, with a chained sequence number. Queue places follow from the arrival order |
| Binance.US | BTCUSDT, ETHUSDT | the size per price in steps of 100 ms, and every trade. Queue places are ESTIMATED |
| Nasdaq TotalView-ITCH | the 15 stocks | nothing: `DATA SOURCE NOT CONFIGURED`. The feed needs a license. The interface exists, and it refuses to start instead of showing invented data |

Binance decides by location who may use which of its sites. Where Binance.com serves you, set `QUANTLOB_BINANCE=com` before you start the server.

## What happens to a message

```
WebSocket ─► connection manager ─► decoder ─► sequence check ─► normalizer ─► order book ─► features, flow windows ─► strategy ─► paper orders
             ping, silence,         bad text    gap, duplicate,   canonical                    (C++, the engine of the studies)        queue, latency,
             back-off, resubscribe  is counted  stale, late       events                                                               fees, limits, P&L
                    └────────────── raw messages, with their receive time ──────────────► recorder
```

The order book, features, strategies and the simulator are the same C++ code that runs the historical studies. That code only learned to take the market in pieces. All 198 stored experiments and the golden record give the same bytes as before (`python -m quantlob prove`).

One connection per exchange carries all its markets. One thread does all the work. A market needs no process of its own.

## When something is wrong

A strategy only acts on a book that is known to be right.

| What happens | What the system does |
|---|---|
| Message missing (Bitstamp: the chain breaks; Binance: update numbers do not continue) | `RESYNC REQUIRED` |
| Message cannot be read, or has broken fields | `RESYNC REQUIRED`: it may have been a change of the book |
| Message arrives twice | ignored and counted |
| No message for 5 s (Binance: 10 s) | `STALE MARKET DATA`. When data return, the book is taken again, because nobody knows what was missed |
| Line lost, no answer to a ping, no message for 30 s | reconnect after 0.5, 1, 2, 4 ... 30 s, subscribe again, take the book again |
| Exchange announces a restart | reconnect at once |

| Paper loss limit reached | `HALTED`: orders cancelled, position closed, a new start is needed |

Each of the problems of the feed does the same to a strategy: **stop, cancel all simulated orders, wait.** Then: new snapshot, book valid, feed healthy. Only then may the strategy go on, and only by itself if "Resume after a resync" was chosen. What a person stopped stays stopped.

**Taking the book again.** Messages are buffered first. Then a complete book is requested over HTTPS. It is only accepted if it fits to the buffer without a hole: Bitstamp's book must be newer than the first buffered message, and Binance's `lastUpdateId` must lie inside the buffered updates. Buffered messages from before the snapshot are dropped, the others are applied. A CLEAR event marks the place on the tape. A snapshot that does not fit is refused and asked for again, slower each time.

**Audits.** 30 seconds after the start, and then every 10 minutes, the exchange is asked for its complete book. The two are compared order by order. The result is on the Feed Health screen.

## Alerts and health

The server looks at every market once a second, also when no page is open. What it sees is kept as one row per second: messages, events, age of the newest message, delay beyond the fastest message, processing, gaps, duplicates, unreadable messages, resyncs, silence, connection. Feed Health draws it as lanes on one time axis; a click shows the market of that moment.

An alert is one episode, not one line per second. It opens when a condition has lasted, keeps its worst value, and closes when the condition is over. If it returns soon, it is the same alert, counted.

| Alert | Condition | What the system does |
|---|---|---|
| Connection lost, stale data, book uncertain | see the table above | stops strategies, cancels simulated orders, takes the book again |
| Book differs from the exchange | an audit found a difference | records it; nothing is stopped |
| Feed delay spike | 400 ms beyond the fastest message of the last ten minutes, for 2 s | nothing: paper orders keep the delay they were started with |
| Processing spike | 250 ms from receipt to done | nothing |
| Abnormal spread, abnormal volatility | 6 and 4 times the usual value of the last 20 minutes, and 1.5 times its 99% quantile, for some seconds | nothing: strategies quote by their own rules |
| Inventory near its limit, paper loss | 95% of the position limit, 50% of the loss limit | the engine itself refuses orders at the limit, and halts at the loss limit |
| Strategy halted | loss limit reached | orders cancelled, position closed |
| Queue anomaly | an order behind more than the level holds, or behind less than nothing | nothing: this should be impossible |
| Fill model off | 15 points between forecast and outcome, beyond chance | nothing: the model stays as the study fitted it |

The rules stand in `live/alerts.py` and `live/monitor.py`. None of this enters the tape: a test runs a session with and without it and gets the same bytes.

## Is the paper account what was validated?

A strategy that starts with "frozen in the study" gets a deployment record: study, experiment, data hash, engine, both configurations, and every value that is different with the reason why it may be. Only circumstances may differ: delay, fees, queue model, limits, the size of an order. **Any other difference stops the start.** The Deployment screen shows the chain and sets the result of the locked test next to what the account does now. With fewer than 30 fills it says that an average describes single trades. Settings measured on the running session are called NOT A VALIDATED CONFIGURATION.

Once a minute the models of the study are held against the last ten minutes of the market: probability of a fill, value of a fill, volatility, queue, signals, spread. Nothing is fitted there. On price-level data only spread, volatility and signals can be judged, because nobody can see there whether an order would have been filled.

## Clocks

The exchange's clock and the computer's clock are never mixed. Books, features, strategies and paper orders run on exchange time only. Receive times are stored next to the events and used for delays.

The difference of the clocks cannot be measured exactly from outside. It is given as an interval: a message cannot arrive before it was sent (lower bound), and an answer to a time request cannot be older than the request (upper bound). Bitstamp answers no time requests, so its upper bound is unknown, and the estimate rests on half a round trip.

## Delays

| Delay | How it is known |
|---|---|
| Exchange stamp to receipt | MEASURED, contains the difference of the clocks |
| Exchange to us | ESTIMATED: the same, corrected with the estimated offset |
| Decoding, waiting, normalizing, book, analytics, strategy, recording | MEASURED per message or batch |
| Server to page, drawing | MEASURED in the page |
| Our orders to the exchange | **MODELED.** No order was ever sent, so no round trip of an order was ever measured |

A paper strategy started with "from this connection" uses the measured feed delay and processing time, half a ping for the way to the exchange, and 1 ms for the matching engine.

## Paper trading

- **Fills** follow the rules of the studies: price-time priority, orders ahead must trade or leave first, partial fills, late cancels, rejected post-only orders, fees, impact of aggressive orders.
- **Queue models.** FIFO needs order-level data and is only offered on Bitstamp. On Binance the choice is depletion, conservative or probabilistic, all marked ESTIMATED.
- **Fill chance and waiting time** are ESTIMATED everywhere: from the size ahead and the recent rate of trades and cancels.
- **Settings.** "Frozen in the study" uses what the historical study of that market chose before its locked test. "Measured on this session" uses the untuned baseline of all studies, with units measured on the last minutes. It needs two minutes of data. Neither is a promise: the studies found no robust edge on any market.
- **Limits:** inventory, order size, position value, open orders, daily loss, quotes per second, messages per second. The loss limit ends in `PAPER STRATEGY HALTED`, which cannot be resumed.
- **■ STOP STRATEGY** is in the header of every screen (key `K`). It cancels every simulated order on every market and ends all decisions. Market data, analytics and recordings go on.
- **Orders by hand** go into the same simulator and obey the same limits.

If the strategy decides on prices far from the market, it sends no orders. The table then shows a × next to the price. That is a rule of the studies, not a fault: at a volatility far above that of the study, the calibrated spread becomes very wide.

## Recording, replay, comparison

"Record session" writes to `data/live/<exchange>_<market>_<time>/`:

| File | Content |
|---|---|
| `raw.jsonl.gz` | every message exactly as received, with receive time, plus snapshots, openings and closings |
| `events.npy`, `events.json` | the normalized market tape, in the format of all historical data |
| `meta.npy` | receive time and sequence position of every event |
| `samples.npz` | what the live engine showed at every full second |
| `paper.json`, `paper.npz` | commands, settings, orders, fills and P&L of every paper account |
| `session.json` | times, data quality, delays, incidents, hashes |

When a recording ends, the session is run again and compared:

1. The raw messages go through the normalizer again. The tape must be the same, byte for byte.
2. The tape goes through the historical engine. Mid, spread, depth, imbalance, microprice, OFI, trades and volatility must be the numbers shown live.
3. Each paper account runs again as a plain simulation with the same commands. Orders, fills and P&L must be the same, byte for byte.

The answer is `REPLAY REPRODUCES THE SESSION` or `REPLAY DIFFERS`, with every metric that differs and its first difference: the moment, the field, the value shown live and the value replayed. Delays are not compared: they belong to the moment in which they were measured.

"Replay" opens a recording in all normal screens. The session report (PDF, JSON, CSV) and the complete data set are on the Sessions screen, or:

```bash
python -m quantlob live-report <session>
```

Without a name the command lists all sessions and rescues recordings that a crash cut off; the server does the same when it starts. A rescued session has the market data up to about five seconds before the crash: the tape is made again from the raw messages and checked against what had been written. Its paper accounts are lost.

**Put aside, not erased.** Sessions can be taken out of the list after typing their name. The folder moves to `data/live/.trash` and comes back with one click. Only folders of finished recordings can be moved; the data of the studies are out of reach.

## Speed

`python -m quantlob live-bench` gives 75 recorded seconds of two Bitstamp markets to the real chain, faster and faster. MEASURED on x86_64, 4 cores, Python 3.13.18, 2026-12-23 18:31 UTC:

| Speed | Messages per second | Delay, median / 99%, ms | CPU, one core = 100% | Lasts | |
|---|---|---|---|---|---|
| 1 times real time | 447 | 0.5 / 1.3 | 11% | 8.0 s | keeps up |
| 10 times real time | 4,042 | 0.6 / 1.9 | 61% | 7.2 s | keeps up |
| 30 times real time | 12,127 | 1.2 / 4.8 | 106% | 2.4 s | keeps up |
| 60 times real time | 24,255 | 2.2 / 6.8 | 111% | 1.2 s | keeps up |
| 100 times real time | 40,425 | 6.0 / 19.6 | 112% | 0.7 s | keeps up |
| 150 times real time | 60,637 | 31.7 / 64.1 | 115% | 0.5 s | falls behind |

| Without pause | Messages per second | Decisions per second | Peak memory |
|---|---|---|---|
| one message at a time, no paper accounts per market | 11,719 | 0 | 76 MB |
| one message at a time, 1 paper account per market | 10,895 | 8,177 | 76 MB |
| one message at a time, 4 paper accounts per market | 9,648 | 28,963 | 83 MB |
| one message at a time, 4 paper accounts per market, recorded | 4,266 | 12,808 | 92 MB |
| 64 messages at a time, 4 paper accounts per market, recorded | 32,076 | 96,295 | 91 MB |

These numbers contain health, alerts and queue counting. The limit lies between 40,000 and 60,000 messages per second on this computer; the real feeds send about 500.

"Keeps up" means that there is no backlog at the end. The fast runs are short, because the recording is: they show how a burst is handled, not hours of such a load. One paper account per market runs in them, and everything is recorded.

A page needs 1.6 ms from the server, 0.3 ms to update its order book and 1.4 ms to draw, ten times a second. In nine minutes on the real exchanges, four markets with twelve paper accounts used 17% of one core.

## Validation on the real exchanges

**Version 5**, 23 December 2026, 18:33 to 18:44 UTC, four markets, twelve paper accounts, recorded, with alerts, health and model checks running.

| | BTCUSD, Bitstamp | ETHUSD, Bitstamp | BTCUSDT, Binance.US | ETHUSDT, Binance.US |
|---|---|---|---|---|
| Minutes recorded | 11.4 | 11.4 | 8.3 | 8.3 |
| Messages / market events | 194,578 / 211,758 | 116,832 / 122,365 | 3,667 / 31,360 | 3,106 / 23,537 |
| Gaps, duplicates, broken messages | 0 | 0 | 0 | 0 |
| Our book against the exchange's | 7,663 of 7,663; 7,682 of 7,682 | 1,889 of 1,889; 1,903 of 1,903 | 1,910 of 1,910 | 1,164 of 1,164 |
| Receipt to done, median / 99% | 1.0 / 21 ms | 5.7 / 88 ms | 84.8 / 110 ms | 85.4 / 110 ms |
| Paper orders / fills | 3,325 / 24 | 5,324 / 5 | 3,209 / 228 | 2,726 / 258 |
| Paper P&L, best and worst account | 0.00 / -18.29 | 0.00 / -1.92 | -4.64 / -35.08 | -3.01 / -26.54 |
| Fill within 10 s, said / observed | 65% / 65% | 77% / 73% | not observable | not observable |
| Value of a fill after 1 s, ticks | -482 / -399 | -14.6 / -12.8 | not observable | not observable |
| Volatility, ticks per root second | 229 / 333 | 9.3 / 14.0 | n/a | n/a |
| Live against replay | identical | identical | identical | identical |

**A real failure.** After three minutes the Bitstamp line broke by itself, without a closing message. The strategies stopped and their simulated orders were cancelled, two critical alerts opened with their cause, the line was back after 1.1 seconds and a valid book 1.6 seconds later. The strategies stayed stopped, because nobody had chosen "Resume after a resync". The recording contains the break, and its replay is identical.

**A real difference.** The first comparison of BTCUSDT said `REPLAY DIFFERS: Trades`, 158 live against 157. A buy and a sell had carried the same millisecond. Live, they were two orders; the comparison counted time stamps and found one. The tape, the volumes, every paper order and every fill had been identical. The counting was corrected and has a test.

**The models, live:** fills came about as often as the study of the day before had said. On both Bitstamp markets prices moved more than the volatility estimate, as in the validation session of the coins. No account made money; the best ones did not trade. Binance.US sends its updates in groups of 100 ms, and that wait is part of its 85 ms.

**Version 4**, 23 December 2026, 12:52 to 13:02 UTC, four markets on two exchanges, twelve paper accounts, everything recorded. After six minutes the Bitstamp line was cut on purpose.

| | BTCUSD, Bitstamp | ETHUSD, Bitstamp | BTCUSDT, Binance.US | ETHUSDT, Binance.US |
|---|---|---|---|---|
| Market events | 154,625 | 70,903 | 29,424 | 18,749 |
| Sequence gaps, broken or impossible messages | 0 | 0 | 0 | 0 |
| Our book against the exchange's | 7,589 of 7,589 orders | 1,893 of 1,893 orders | 1,514 of 1,515 levels (1) | 1,171 of 1,171 levels |
| Paper orders / fills | 5,720 / 110 | 11,618 / 5 | 1,228 / 304 | 1,828 / 187 |
| Paper P&L, best and worst account, USD | 0.00 / -77.61 | 0.00 / -2.96 | 0.00 / -42.88 | 0.00 / -27.70 |
| Live against replay | identical | identical | identical | identical |

(1) An order at 91,593, twice the market price. Binance's snapshot ended after 1,000 prices and never showed it. Since then the largest snapshot (5,000 prices) is used and audits only compare prices that the snapshot could show: 14 of 14 later audits were identical.

**The cut line:** strategies stopped at once and their orders were cancelled. A new line and a new book were ready and valid after 2.5 seconds, and only then did the strategies go on, because that was configured. The replay contains the interruption and reproduces it.

**A crash:** the server was killed with `kill -9` while it recorded the real feed. On the next start the recording was rescued up to the last seconds, and its replay gave the same tape as the one on the disk.

**No account made money.** The best ones did not trade. That fits the studies: with the assumed fees, no strategy has an edge on these markets. Nine minutes prove nothing either way.

## Adding an exchange

Subclass `MarketDataAdapter` in `python/quantlob/live/venues.py` (address, subscription texts, routing of a message to a market, address of the snapshot) and write a `Normalizer` in `normalize.py`. A normalizer must not look at a clock: it is a function of what it is told, or a recording could not be reproduced. Everything behind it is the same for all exchanges.

If a later version should ever send real orders, that needs its own decision and its own design: credentials outside the code, the browser and the logs, and a separate permission. Nothing here prepares for it silently.
