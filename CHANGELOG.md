# Changelog

Versions follow [semantic versioning](https://semver.org). A change that alters research results is always named here.

## 1.0.0

First public release. The project went through five internal versions before; what they brought is listed below. Engine `378cc1541d6d`, the same as in the last internal version: all 198 stored experiments are bit-identical.

**For the public**
- Statistics of all 22 studies in `results/published/`, without any market data of an exchange. The terminal shows them and says what is missing.
- `python -m quantlob demo`: from a clone to a running terminal on a synthetic market in about half a minute.
- Synthetic exchange messages in the formats of Bitstamp and Binance.US, so that the live chain is tested without recordings.
- Read-only server for visitors (`serve --public`), container, health check, website with documentation and research report.
- Version, commit, build, data and engine in the footer of the terminal.

**Fixed while preparing the release**
- On Python 3.11 a live connection with a busy feed could ignore the request to close, because `asyncio.wait_for` can lose a cancellation there. Python 3.12 and newer were not affected.
- The comparison of a rebuilt study between computers looked at forecasts whose last digits depend on the processor. It now compares what was ordered, filled and earned.

**Known limitations**
- No robust edge was found on any studied market. This is a result, not a defect.
- Exchange data are not included. Most browser suites and the proof of the stored experiments need them.
- The static website has no live data and no paper trading.
- See [docs/limitations.md](docs/limitations.md) for the complete list.

## Internal versions

- **V5:** 64 menu entries became 47, each for one question. Command Center, Event Timeline, Order Inspector, Market State, Strategy State, Model Validation, Observatory, Provenance, deployment check, alerts. Server memory with the largest day halved.
- **V4:** live market data from Bitstamp and Binance.US, paper trading, recording, and replay that is identical byte for byte. Search for any way to send a real order.
- **V3:** 15 Nasdaq stocks over five days, 22 studies, comparison across markets, cross-market report.
- **V2:** the terminal, faster engine with proof of identical results, robustness laboratory, synthetic market.
- **V1:** engine, queue models, attribution, locked tests. A simulator error that produced Sharpe ratios up to 4.48 was found and corrected; the withdrawn runs are still in the registry.
