# Data

**The repository contains no market data of any exchange.** It contains statistics of the studies ([results/published](https://github.com/Jaskaraniit/quantlob/tree/main/results/published)) and a generator of synthetic markets. [data/README.md](https://github.com/Jaskaraniit/quantlob/blob/main/data/README.md) lists what is left out and why.

QUANTLOB works on order-level data only: every new order, cancel, change and execution with its time stamp. This page says where each market comes from, how to install it, what may be passed on, and how it is checked.

## Sources

| Source | Markets | What it is | May be passed on |
|---|---|---|---|
| Nasdaq TotalView-ITCH 5.0 sample days | 15 NASDAQ stocks, 8 to 12 December 2025 | The complete feed of one exchange day, all price levels | No license to redistribute was found, so no |
| LOBSTER samples | AAPL, AMZN, GOOG, INTC, MSFT, 21 June 2012 | Messages and book, ten price levels | No |
| Bitstamp public order feed | BTCUSD, ETHUSD | Recorded by this project | Unclear, so no. The API documentation speaks of redistribution under a data license agreement |
| Synthetic order flow | DEMO | Generated. Shown as DEMO everywhere and left out of every comparison | Yes |

Whether a market is REAL, DEMO or NOT INSTALLED is read from the files in `data/normalized/` each time. No label can make a market look installed.

## Installing a market

A Nasdaq day, for as many stocks as you like. The day file has 5 to 18 GB; it is streamed, filtered and never stored. Nothing is kept unless the checksum at the end of the file is right. One day took 13 to 20 minutes here.

```bash
python -m quantlob.data.itch 2025-12-08 MSFT NVDA
```

The published days are listed at https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/. A file you already have is read with `--file`.

LOBSTER samples: download the sample files of 21 June 2012 with ten levels from https://lobsterdata.com, accept their terms there, and put the CSV files into `data/raw/lobster/`. The script checks what is there and says what is missing:

```bash
./scripts/download_lobster.sh
```

Record a coin yourself (public feed, no key):

```bash
python python/quantlob/data/record_bitstamp.py --pairs btcusd --seconds 14400
```

## Adding a market

1. Add a block to `markets.toml`. Nothing in the code names a stock.
2. Install at least one session. For a study with a roll-forward, five sessions are needed; three are the minimum.
3. Run `python -m quantlob catalog`, then `study`, `lab` and `cross`.

## From the vendor's file to a fill

```
RAW ─► PARSER ─► NORMALIZER ─► DATA QA ─► CANONICAL SESSION ─► MARKET TAPE ─► SHARED REPLAY ─► BOOK ─► MATCHING
       itch.cpp    one event      26 checks   one file per day     book and       C++ engine and
       adapters    format         with counts                      features once  browser
```

Only the first step knows the vendor.

**Sessions are never joined.** Each day is a file of its own with its own opening book. A window that would cross two days raises an error, so no order, position or markout can reach from one day into the next. Development code receives an object that does not know the later files.

**Times** are nanoseconds since 1970 on the clock of the exchange, without daylight saving, so that the date and the time of day are plain arithmetic.

**ITCH in particular.** Executions that the exchange marks as not printed leave the book without counting as trades. Trades against hidden orders carry no usable side in this feed; the side is inferred from the quotes, and the share that fell exactly on the mid is reported. Orders entered before 09:20 become the opening book.

## Quality checks

`python -m quantlob catalog` checks every installed session and stores the counts. The Data Center in the terminal shows them.

| Group | Checks |
|---|---|
| Time | time order, longest silence, session boundaries, trading halts |
| Identity | duplicate and invalid order numbers, orders that came back |
| Order of events | cancel before add, modify before add, orphan executions, messages after the end of an order, missing events |
| Sizes and prices | negative or zero sizes, invalid prices, impossible executions, quantity inconsistencies, off-grid prices, contradicting messages |
| Book | crossed, locked, invariants, executions behind the best price, and for LOBSTER a comparison with the vendor's own book |
| File | checksum of the day file |

A count above zero is a WARN while it stays below a fixed share of all events, and a FAIL above it.
