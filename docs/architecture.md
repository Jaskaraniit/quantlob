# Architecture

```mermaid
flowchart TB
    subgraph IN[Market data]
      H[Recorded days<br/>ITCH, LOBSTER, Bitstamp, synthetic]
      L[Live feeds<br/>Bitstamp L3, Binance.US L2]
    end
    H --> A[Adapters]
    L --> S[Sequence checks<br/>and resynchronization]
    A --> N[Normalized events<br/>ADD CANCEL MODIFY EXECUTE TRADE CLEAR]
    S --> N
    N --> B[Limit order book<br/>orders in FIFO queues]
    B --> F[Features<br/>OFI, microprice, imbalance, intensity]
    F --> Q[Strategy<br/>reservation price and spread]
    Q --> R[Risk engine]
    R --> LA[Latency] --> O[Virtual orders in the recorded queues]
    B --> O
    O --> P[Fills, fees, impact] --> M[P&L attribution, markouts]
    M --> T[Terminal and reports]
    L --> REC[Recorder] --> H
```

## The four ways to run it

| | Input | What decides about a fill | Output |
|---|---|---|---|
| **REPLAY** | A recorded or synthetic day | Recorded trades that reach our place in the queue | Orders, fills, P&L, the same every time |
| **LIVE** | Public feeds, now | Nothing: analytics only | Book, features, health of the feed |
| **PAPER** | Public feeds, now | The same rules as in replay, on the running book | Simulated orders, fills and P&L |
| **RESEARCH** | Many replays | | Calibration, selection, one locked test, robustness, report |

Live and replay are one engine. A live session can be recorded, and its replay gives the same tape, orders, fills and P&L, byte for byte.

## Layers

**C++20 engine** (`cpp/`, extension module `quantlob._core`). Order book, matching engine, queue models, fill rules, features, strategies, risk engine, simulator. Prices and sizes are integers. One thread per run; many runs share one compiled market tape.

| Component | File |
|---|---|
| Order book | `cpp/include/quantlob/order_book.hpp`, `cpp/src/order_book.cpp` |
| Matching engine | `matching_engine.hpp` |
| Queue models | `queue_model.hpp` |
| Fill rules on recorded data | `overlay.hpp` |
| Latency, fees, impact | `costs.hpp` |
| Features | `features.hpp` |
| Strategies, risk engine | `strategy.hpp` |
| Simulator, replay and streaming | `simulator.hpp`, `live.hpp` |
| Compiled market tape | `market_tape.hpp` |
| ITCH 5.0 parser | `itch.hpp`, `cpp/src/itch.cpp` |

**Python** (`python/quantlob/`). `data/`: adapters, quality checks, registry of markets. `research/`: calibration, sweeps, locked tests, walk-forward, Monte Carlo, capacity, model validation, cross-market study, reports. `live/`: connections, sequence checks, paper accounts, recorder, alerts, deployment. `terminal/`: data packs, local server, public server. `metrics.py`: exact P&L attribution. `reference.py`: a second, independent implementation of the simulator that tests compare with. `safety.py`: the search for order entry.

**Browser** (`python/quantlob/terminal/static/`). Plain JavaScript with type comments, no build step, no dependencies. It rebuilds the order book itself and is compared with the C++ engine at random moments.

## What is stored

```
experiments/MM-2026-0138/experiment.json   configuration, hashes, seed, results, digest of every order and fill
experiments/test_lock.json                 which locked window was opened when, with which configuration
results/published/                         statistics of the studies on exchange data, without the data
results/*.json                             test record, benchmarks, safety report, model validation
demo/                                      the synthetic study, made by `python -m quantlob demo`
data/                                      market data, never in the repository
```

A run is identified by data hash, engine hash, configuration and seed. `python -m quantlob reproduce ID` runs it again and compares every fill.

## Deployment

The terminal itself is static: the public site is a build with the synthetic market and the published statistics. Live data, paper trading and new simulations need the process with the C++ engine. See [deployment.md](deployment.md).
