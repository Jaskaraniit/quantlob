# Market data

**No market data of an exchange are in this repository.** This folder is where the programs look for them on your computer; everything in it except this file is ignored by git.

| Dataset | Used for | In the repository | Why |
|---|---|---|---|
| Synthetic market DEMO | Demo, tests | Its generator. `python -m quantlob demo` makes it in half a minute, always the same | Made here |
| Synthetic exchange messages | Tests of the live chain | Its generator, `python/quantlob/live/synthetic.py` | Made here |
| Nasdaq TotalView-ITCH 5.0, sample days 8 to 12 December 2025 | 15 studies | No | Nasdaq offers the files for download. No license to pass them on was found |
| LOBSTER samples, 21 June 2012, ten levels | 5 studies | No | They belong to LOBSTER, whose terms apply |
| Bitstamp BTCUSD and ETHUSD, 22 December 2026 | 2 studies | No | Recorded by this project from the public feed. Bitstamp's API documentation speaks of redistribution under a data license agreement; there is none |
| Recorded live sessions, Bitstamp and Binance.US | Validation of LIVE and PAPER | No | As above. For Binance.US no terms on redistribution could be found |

What **is** here are results: [`results/published/`](../results/published) holds the statistics of all 22 studies (configurations, hashes, test results, robustness runs, calibration), and [`experiments/`](../experiments) the registry of every run. They contain no messages, books, trades, quotes or series of prices. `tests/test_public.py` checks that.

## Getting the data

**Nasdaq.** The published days are listed at https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/. A day has 5 to 18 GB. It is streamed, filtered for the symbols you name, and checked at its end; the day file itself is not kept.

```bash
python -m quantlob.data.itch 2025-12-12 MSFT NVDA
```

The studies need the five days from 2025-12-08 to 2025-12-12.

**LOBSTER.** Download the sample files with ten levels of 21 June 2012 at https://lobsterdata.com, accept the terms there, and put the CSV files into `data/raw/lobster/`. `./scripts/download_lobster.sh` says which files are missing.

**Bitstamp.** The recorded evening cannot be downloaded again. You can record your own; its results will differ from the published ones.

```bash
python python/quantlob/data/record_bitstamp.py --pairs btcusd --seconds 14400
```

Check the terms of each source for what you intend to do. This page is not legal advice.

## Folders

```
data/
├── README.md
├── raw/
│   ├── lobster/      AAPL_2012-06-21_34200000_57600000_message_10.csv, ..._orderbook_10.csv, and four more stocks
│   └── bitstamp/     what the recorder writes
├── normalized/       one .npy of events and one .json per session, made by the adapters
│   ├── itch_MSFT_2025-12-12.npy
│   ├── lobster_MSFT.npy
│   ├── bitstamp_btcusd.npy
│   └── demo_SYNTH.npy
└── live/             recorded live sessions, one folder each
```

After installing, `python -m quantlob catalog` checks every session. Each file has a hash; experiments name the hash of the data they ran on, so you can see at once whether you have the same data. The hashes are in `results/published/index.json` and in REPRODUCIBILITY.md.
