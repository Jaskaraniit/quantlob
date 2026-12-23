# Benchmarks

All numbers were measured on one shared cloud computer (Intel Xeon at 2.30 GHz, 4 cores, Linux, Python 3.13, GCC) and are stored in `results/`. Repeated runs differ by up to a third, so the numbers are good for orders of magnitude and not for decimals.

Nothing here is the latency of a trading system. No order was ever sent to an exchange.

## Engine benchmark

One thread, data in memory, no Python in the loop. `python -m quantlob bench`, stored in `results/benchmark.json`.

| Measure | MSFT, 21 June 2012, 676,130 messages | NVDA, 12 December 2025, 16,217,771 messages | Synthetic, 1,067,819 messages |
|---|---|---|---|
| Order book alone, messages per second | 33.9 million | 8.3 million | 23.7 million |
| Full simulation, one run, messages per second | 9.7 million | 4.5 million | 5.5 million |
| Full simulation from a compiled tape | 13.7 million | | |
| Strategy decisions per second | 10.8 million | | |
| Matching engine, commands per second | | | 9.2 million |

- "Order book alone" applies every message to the book and does nothing else.
- "Full simulation" adds features, strategy, risk checks, delays, queue positions, fills and accounting.
- A compiled tape holds book and features of a window once, so that many configurations share the work.
- The largest day is slower per message because its book is larger than the processor's cache.
- The independent reference engine in Python is 28 to 50 times slower. It exists to check the C++ engine.

The matching engine is a component of the simulator that builds synthetic markets. Its throughput says nothing about an exchange.

## Full system benchmark

These numbers contain Python, the server, the network stack of the same computer, and the browser.

**Terminal, replay** (`results/comparison.json`, medians, fresh server)

| Measure | |
|---|---|
| Page load until everything is drawn, Market View | 695 ms |
| Page load, Command Center | 617 ms |
| Jump to another moment and redraw | 30 to 103 ms, by screen |
| First look at our orders, MSFT day of 2025 | 0.8 s |
| First look at our orders, NVDA day, 16 million messages | 8.2 s |
| Server memory with the NVDA day open, at most | 3.4 GB |
| Building the complete terminal for 23 studies | 160 s, at most 4.6 GB in one process |
| Building the public terminal | about 2 s |

**Live chain** (`python -m quantlob live-bench`, `results/livebench.json`): recorded messages of two Bitstamp markets, given to the real chain faster and faster, with a paper account per market and recording.

| Speed | Messages per second | Receipt to done, median / 99% | |
|---|---|---|---|
| 1 × real time | 447 | 0.5 / 1.3 ms | keeps up |
| 30 × | 12,127 | 1.2 / 4.8 ms | keeps up |
| 100 × | 40,425 | 6.0 / 19.6 ms | keeps up |
| 150 × | 60,637 | 31.7 / 64.1 ms | falls behind |

"Receipt to done" is our own processing: decoding, sequence check, book, features, strategy, accounts. It does not contain the way from the exchange, and it is not an order round trip.

On the real feeds the median was 1.0 ms for BTCUSD and 5.7 ms for ETHUSD on Bitstamp. On Binance.US it was 85 ms, because that exchange sends its updates in groups of 100 ms.

## Deployed site

Measured on 23 December 2026 against https://jaskaraniit.github.io/quantlob/ (GitHub Pages) with Chromium on a cloud computer with a fast connection, median of five loads. A home connection is slower; 2.6 MB is what the terminal has to fetch.

| | First visit | Again, from the cache | Transferred at first |
|---|---|---|---|
| Landing page loaded | 0.32 s | 0.12 s | 0.9 MB |
| Terminal: Command Center drawn with book and orders | 0.66 s | 0.31 s | 2.6 MB |
| Documentation page loaded | 0.31 s | | 9 kB with fonts and styles cached |

| | |
|---|---|
| Opening another study in the terminal (NVDA, statistics) | 0.22 s |
| `health.json`, time to first byte | 0.05 to 0.13 s |
| Browser while replaying at normal speed, Market View | 44% of one core |
| WebSocket, live updates | none: the static site has no live data |

### Backend

The container is not on a public address. These numbers come from the same computer as the server, so they contain no way through the internet.

| | |
|---|---|
| Container after the start, live data off | 72 MB of memory, 0.02% CPU |
| Server start until it answers | 0.6 s |
| Server start until both Bitstamp books are complete and checked | 3.2 s |
| Memory, two live markets and six paper accounts | 155 MB |
| CPU, the same, 560 events per second | 13% of one core |
| Page opened until the live book is drawn | 0.43 s |
| Exchange stamp to receipt, median (contains the difference of two clocks) | 65 ms |
| Receipt to done, median / 99% | 0.8 / 24 ms |
| `/health` | 1.2 ms |
| One simulation of 20 synthetic minutes, answer included | 16 ms |
| Clean stop after SIGTERM | 0.2 s |

## Method

- Engine: best of several runs after a warm-up, wall clock, one thread, window already in memory.
- Versions are only compared when they alternate on the same computer. Results have to be bit-identical, or the comparison is void.
- Browser: Chromium, median of seven loads against a fresh server on the same computer.
- `tests/test_performance.py` fails when the engine becomes several times slower or a view starts to depend on the length of the day.

## Run them

```bash
make bench
```

is the native benchmark on synthetic data. It needs no data and no Python.

```bash
python -m quantlob live-bench
```

uses the recorded messages if they are installed and synthetic ones otherwise. `python -m quantlob bench` needs the LOBSTER sample of MSFT.
