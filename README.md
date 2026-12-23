# QUANTLOB

**Quantitative Limit Order Book & Market-Making Research Engine**

A high-performance market microstructure research and paper-trading platform for limit-order-book simulation, queue modeling, latency analysis, execution research, live market observation, and reproducible strategy evaluation.

[![tests](https://github.com/Jaskaraniit/quantlob/actions/workflows/test.yml/badge.svg)](https://github.com/Jaskaraniit/quantlob/actions/workflows/test.yml)
[![build](https://github.com/Jaskaraniit/quantlob/actions/workflows/build.yml/badge.svg)](https://github.com/Jaskaraniit/quantlob/actions/workflows/build.yml)
[![release](https://img.shields.io/github/v/release/Jaskaraniit/quantlob)](https://github.com/Jaskaraniit/quantlob/releases)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![C++20](https://img.shields.io/badge/C%2B%2B-20-blue)

**[Live demo](https://jaskaraniit.github.io/quantlob/)** · **[Terminal](https://jaskaraniit.github.io/quantlob/terminal/)** · **[Documentation](https://jaskaraniit.github.io/quantlob/docs/)** · **[Research report](https://jaskaraniit.github.io/quantlob/research.html)**

`REPLAY` `LIVE DATA` `PAPER TRADING` `MICROSTRUCTURE` `QUEUE MODELING` `LATENCY` `EXECUTION` `MODEL VALIDATION` `RESEARCH`

![Command Center of the terminal, on the synthetic demo market](docs/screenshots/command-center.webp)

> **Research and simulation only.** QUANTLOB found no robust market-making edge and does not claim one. Paper execution is not real execution. No real order can be sent: there is no code for it. [What to keep in mind](#limitations)

## Overview

Most backtests fill an order as soon as somebody trades at its price. Here an order waits behind the orders that were really there, and it is filled only by volume that would have reached it.

QUANTLOB replays order-level market data through a C++20 engine, places simulated orders at exact positions in the recorded queues, delays every message, and splits each fill into spread, adverse selection, inventory, slippage, impact and fees. The same engine runs on live public feeds with paper orders. A terminal in the browser shows all of it, message by message.

Two questions drive it:

1. Does a market-making strategy still earn money once queue position, latency, adverse selection, inventory and fees are counted?
2. Does what is found on one market hold on the next?

## What the research found

**The mechanics generalize more strongly than the trading results. No robust, universal market-making edge was established.**

- 22 studies on 17 markets: 15 Nasdaq stocks over five days in December 2025, five of them also on a day in 2012, and two Bitstamp pairs. 82 sessions, 271 million messages.
- Of 88 locked tests, one shows a profit that can be told apart from zero, and that one is inventory drift. 19 show a loss.
- Trained on one day, chosen on the next and traded on the third, 5 of 45 unseen market days made money.
- Six of nine tested behaviors repeat on at least 80% of the sessions: after a passive fill the price moves against the maker, the captured spread does not pay for that, the front of the queue is worth more than the back, and so on.
- 58% of the differences in net P&L between markets are more than noise. A profitable backtest on one market says little about the next.

![Session Sharpe ratio of the chosen strategy on 22 locked tests, with 95% intervals. No interval lies above zero.](docs/figures/locked_tests.svg)

The sample is one week, one day and one evening per coin, and the answer about generalization sits close to the limit of its own rule. Method, tables and doubts: [research report](docs/research.md), [all results](docs/results.md).

## Architecture

```
 Market data ───► Normalizer ───► Limit order book ───► Microstructure ───► Strategy
                      ▲                                                        │
                      │ replay                                                 ▼
                  Recording                                                   Risk
                      ▲                                                        │
                      │ live session                                           ▼
             Research and terminal ◄─────────── P&L ◄─────────────── Paper execution
```

| | Input | What it gives |
|---|---|---|
| **REPLAY** | Historical or synthetic market events | A deterministic engine: orders, fills and P&L, the same in every run |
| **LIVE** | Real public feeds | A local order book with every sequence checked, analytics, health of the feed |
| **PAPER** | Real public feeds | Strategy, simulated orders, delay, queue, fills, P&L, limits |
| **RESEARCH** | Many replays | Calibration, one locked test, robustness, model validation, reports |

Live and replay are one engine. A recorded live session, replayed, gives the same tape, orders, fills and P&L, byte for byte. [Components, files and tests](docs/architecture.md)

## Features

**Market microstructure.** Limit order book of single orders in price-time priority · order flow and order flow imbalance · microprice · queue and trade imbalance · trade intensity (Hawkes) · spread and depth · regimes with the rule that decided them.

**Execution.** Queue position under [five models](docs/queue-model.md), from exact to naive · partial fills · late cancels · [latency on four legs](docs/latency-model.md) · markouts from 1 ms to 30 s · adverse selection · [exact P&L attribution](docs/execution.md).

**[Strategies](docs/strategies.md).** Fixed spread · Avellaneda-Stoikov · inventory-aware (Guéant-Lehalle-Fernandez-Tapia) · signal-enhanced · your own, in Python or C++.

**Research.** Train, validation and locked test · walk-forward · parameter sweeps · robustness grids · Monte Carlo · capacity · calibration and [validation of every forecast](docs/audit.md) · comparison across markets · deflated Sharpe ratio, block bootstrap, false-discovery control.

**[Live](docs/live.md).** WebSocket feeds of Bitstamp (order by order) and Binance.US (sizes per price) · book checked against the exchange · gap, silence and disconnect handling · alerts · recording and replay. Nasdaq live is an interface without a source: `DATA SOURCE NOT CONFIGURED`.

**[Paper](docs/paper.md).** Simulated orders on live books · several accounts per market · limits on inventory, value, loss and message rate · kill switch · a record of every difference from the validated configuration.

## Terminal

47 entries in nine groups; each screen answers one question. Pictures marked DEMO DATA show the synthetic market. The live and paper desks were connected to Bitstamp when the pictures were taken.

| | |
|---|---|
| ![Market View](docs/screenshots/market-view.webp) **Market View.** Price, book and trades with our orders in them | ![Order Book](docs/screenshots/order-book.webp) **Order Book.** Every order in its queue, and our place among them |
| ![Depth heatmap](docs/screenshots/heatmap.webp) **Heatmap.** Where size rests, and how it moves | ![Event Timeline](docs/screenshots/event-timeline.webp) **Event Timeline.** From the market event to the P&L, on one axis |
| ![Order Inspector](docs/screenshots/order-inspector.webp) **Order Inspector.** One order from decision to P&L | ![Why This Quote](docs/screenshots/why-this-quote.webp) **Why This Quote.** The terms that add up to a price |
| ![P&L attribution](docs/screenshots/attribution.webp) **P&L attribution.** Which part of trading made or lost it | ![Model Validation](docs/screenshots/model-validation.webp) **Model Validation.** Forecasts against what happened, on 22 sessions |
| ![Live Desk](docs/screenshots/live-desk.webp) **Live Desk.** Bitstamp BTC/USD, order by order | ![Paper Desk](docs/screenshots/paper-desk.webp) **Paper Desk.** Paper strategies with their limits, and their losses |
| ![Observatory](docs/screenshots/observatory.webp) **Observatory.** Is every part of the system working? | ![Command Center](docs/screenshots/command-center.webp) **Command Center.** What is going on, and is anything wrong? |

## Installation

Linux, macOS or WSL 2, with Python 3.11 or newer, a C++20 compiler and `make`. No account, no key and no market data are needed.

```bash
git clone https://github.com/Jaskaraniit/quantlob.git
cd quantlob
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
make -j4
export PYTHONPATH=python
```

**See it run.** Makes a synthetic market and its complete study in about half a minute, then opens the terminal at http://127.0.0.1:8765, marked DEMO DATA. `make demo` does the same:

```bash
python -m quantlob demo
```

**Everything else**

```bash
python -m quantlob serve    # the same terminal; LIVE and PAPER are in the header
python -m quantlob check    # all test suites; what needs missing data is skipped and counted
python -m quantlob safety   # search the source for any way to send a real order
python examples/first_simulation.py
```

**Windows.** Install WSL 2 (`wsl --install -d Ubuntu`) and use the commands above, or use Docker Desktop with `docker compose up --build` and open http://localhost:8080. A native MSVC build is not supported. More in [getting started](docs/getting-started.md).

## Data

**This repository contains no market data of any exchange.** It contains the generator of a synthetic market and the statistics of the studies in [`results/published/`](results/published), without messages, books, trades, quotes or price series. Which datasets the studies used, where to get them legally and where to put them: [data/README.md](data/README.md).

## Benchmarks

Engine only, one thread, shared cloud computer (Xeon 2.30 GHz):

| | MSFT 2012, 676 thousand messages | NVDA 2025, 16 million messages |
|---|---|---|
| Order book alone | 33.9 million messages/s | 8.3 million/s |
| Full simulation | 9.7 million/s | 4.5 million/s |
| Full simulation, compiled tape | 13.7 million/s | |

Full system: the live chain, with books, features, paper accounts and recording, keeps up with 40,000 messages per second and needs 0.5 ms (median) per message at real-time speed. The two kinds of numbers must not be mixed, and neither is the latency of a trading system. [BENCHMARKS.md](BENCHMARKS.md)

## Reproducibility

Every run stores configuration, data hash, engine hash, seed and digests of all orders and fills. The synthetic study gives the same orders, fills and P&L on every computer tried, which the automatic tests check on each push; fitted parameters can differ in the 14th digit between processors. With the exchange data installed, `python -m quantlob prove` runs 198 stored experiments again and compares them bit by bit. [REPRODUCIBILITY.md](REPRODUCIBILITY.md)

## Tests

| | |
|---|---|
| Complete run with all exchange data, 23 December 2026 | 954 passed, 0 failed, 0 skipped (`results/tests.json`) |
| Stored experiments run again | 198 of 198 bit-identical |
| A fresh clone, on every push, Python 3.11 and 3.13 | 417 passed, 22 skipped because they need exchange data; plus sanitizers, types, browser, container and a secret scan |

What the suites check, and what stands behind each claim: [docs/verification.md](docs/verification.md)

## Deployment

The [public site](https://jaskaraniit.github.io/quantlob/) is static: landing page, documentation, and the terminal with synthetic data and published statistics. It is read-only by construction and says that live data run locally. The backend with the C++ engine, live feeds and paper trading is one long-running process and comes as a container; its public mode refuses every request that would change something. [docs/deployment.md](docs/deployment.md)

```bash
docker compose up --build
```

`render.yaml` describes the same container for [Render](https://render.com/deploy?repo=https://github.com/Jaskaraniit/quantlob); any host that runs a Dockerfile will do.

## Limitations

QUANTLOB is a research and simulation platform.

- Paper execution is not real execution. Nobody reacts to simulated orders.
- Model assumptions are not exchange reality. Queue, impact, fee and delay assumptions are modeled and labeled so.
- Historical performance does not imply future profitability, and here even the historical performance is negative.
- Live market-data support differs by venue: single orders on Bitstamp, sizes per price on Binance.US with **estimated** queue places, nothing for Nasdaq.
- Small sample: one week, one day in 2012, one evening per coin.

The complete list is in [docs/limitations.md](docs/limitations.md). Nothing here is investment advice.

## Repository

```
cpp/            C++20 engine: order book, matching, queue, latency, strategies, risk, simulator; bench/
python/quantlob data adapters, research, live chain, terminal (terminal/static is the front end)
tests/          Python, C++ through Python, browser
docs/           documentation, screenshots, figures
site/           templates of the website; scripts/build_site.py builds it
examples/       first simulation, own strategy
experiments/    registry: configuration, hashes and digests of every run
results/        published statistics, benchmarks, test record
data/           empty except for its README
docker/         start script of the container
```

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md)

## License

[MIT](LICENSE) for the code, the documentation and the statistics made by this project. Market data are not covered, because none are included; their owners' terms apply to whatever you download.

## Citation

```bibtex
@software{singh_quantlob_2026,
  author  = {Singh, Jaskaran},
  title   = {QUANTLOB: Quantitative Limit Order Book and Market-Making Research Engine},
  year    = {2026},
  version = {1.0.0},
  url     = {https://github.com/Jaskaraniit/quantlob}
}
```

[CITATION.cff](CITATION.cff) has the same for GitHub's citation button.
