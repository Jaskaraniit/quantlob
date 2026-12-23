# Getting started

QUANTLOB needs Python 3.11 or newer, a C++20 compiler and `make`. Nothing else: no database, no API key, no market data.

## Linux and macOS

```bash
git clone https://github.com/Jaskaraniit/quantlob.git
```

```bash
cd quantlob && python3 -m venv .venv && source .venv/bin/activate
```

```bash
pip install -r requirements.txt && make -j4
```

```bash
export PYTHONPATH=python
```

```bash
python -m quantlob demo
```

The last command makes a synthetic market and its complete study, which takes about half a minute the first time, and opens the terminal at http://127.0.0.1:8765. Everything of that market is marked DEMO DATA, SYNTHETIC. The studies of the real markets are in the same terminal as published statistics.

On macOS the compiler comes with `xcode-select --install`. The engine is developed and tested on Linux; the macOS build is not part of the automatic tests.

## Windows

Use WSL 2, where the Linux commands above work unchanged:

```powershell
wsl --install -d Ubuntu
```

or the container, which needs Docker Desktop:

```powershell
docker compose up --build
```

A native build with MSVC is not supported: the Makefile expects GCC or Clang, and results are only guaranteed to be bit-identical with the compiler flags it sets.

## What to try first

| | |
|---|---|
| `python -m quantlob demo` | The terminal on the synthetic market |
| `python -m quantlob serve` | The same, starting with real data where they are installed. LIVE and PAPER are in the header |
| `python -m quantlob check` | Every test suite. What needs data that are not installed is skipped and counted |
| `python -m quantlob safety` | The search through the source code for any way to send a real order |
| `python examples/first_simulation.py` | One simulation in twenty lines |

For studies on real data, get the data first: [data.md](data.md). For what every screen answers: [audit.md](audit.md).

## All commands

| Command (`python -m quantlob ...`) | What it does |
|---|---|
| `serve` | Terminal with the engine behind it, on this computer only. `--public` is the read-only server for visitors ([deployment.md](deployment.md)) |
| `study <dataset>` | Calibrate, select, freeze, then open the locked test window **once**. `--dry-run` rehearses on development data |
| `lab <dataset>` | Robustness, capacity, Monte Carlo and cross-excitation runs on development data |
| `demo` | Open the terminal on the synthetic market. Makes that market and its study first if they are not there; `--rebuild` makes them again |
| `report` | Reports of all experiments, `docs/results.md` and the terminal |
| `cross [--fresh]` | Compare all studied markets: baselines, latency, queues, fees, transfer, generalization |
| `catalog` | Check the quality of every installed session |
| `terminal` | Build the terminal from what is installed. With exchange data it contains short excerpts of them, so keep that build to yourself; the public one is made by `scripts/build_site.py` |
| `reproduce <id>` | Re-run an experiment and compare every fill |
| `compare` | List experiments side by side |
| `live-report [session]` | List recorded live sessions, or compare one with its replay and write its report |
| `live-bench` | Speed and stress test of the live chain |
| `prove` | Show that the present engine gives every stored result bit by bit |
| `validate [dataset]` | Hold the forecasts of the models against the validation session: fills, markouts, volatility, queue, signals, spread |
| `safety` | Search the complete source code for any way to send an order to an exchange |
| `check` | Run every test suite and record the result |
| `bench` | Benchmark |

`study`, `lab`, `cross`, `validate` and `prove` need market data.

## When something does not work

- `No module named quantlob`: `PYTHONPATH` has to point to the folder `python`.
- `cannot import name '_core'`: the engine is not built. Run `make -j4` with the same Python that you start later.
- The browser tests need Node 20 or newer and `npm install playwright@1`, then `npx playwright install chromium`. Without them these suites are skipped.
- The Live Desk says "no data": the network has to allow `ws.bitstamp.net` and `www.bitstamp.net`. Binance.US answers from some locations only.
