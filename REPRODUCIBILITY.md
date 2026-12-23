# Reproducibility

Three levels, from what anybody can do in a minute to what needs the exchange data.

| Level | Needs | Command | Expected |
|---|---|---|---|
| 1. The synthetic study: every order, fill and P&L value | A clone | `python -m quantlob demo --rebuild --no-serve`, then `python -m pytest -q tests/test_public.py` | Orders, fills, positions and net P&L equal the digests in the test |
| 2. The statistics that are published | A clone | `python -m quantlob serve` | All 22 studies as statistics; their documents have the hashes below |
| 3. The studies on exchange data | The data ([data.md](docs/data.md)) | `python -m quantlob prove` | 198 stored experiments identical, 0 different |

## Environment

| | Used for the stored results |
|---|---|
| Operating system | Linux, x86-64 |
| Compiler | GCC 13, C++20, `-O3 -march=x86-64-v2 -ffp-contract=off -flto` |
| Python | 3.13; 3.11 and 3.12 are tested automatically |
| Packages | `requirements.txt`; the versions used are below |

`-ffp-contract=off` keeps the compiled code independent of the processor it was built for. Results are bit-identical between optimized and sanitized builds.

**What can differ between computers.** The engine calls `exp` and `log` of the C library, and the calibration uses NumPy and its linear algebra library. Both choose their code by processor. The synthetic study was made on three numerical set-ups (AVX-512, AVX2, neither AVX2 nor FMA) and compared field by field:

| Fields | Largest relative difference |
|---|---|
| Times, prices, sizes, status and fills of all orders, fees, positions, net P&L | none |
| Fitted parameters | 4 · 10⁻¹⁴ |
| Forecast of a fill, reservation price, half spread | 1 · 10⁻¹⁵ |
| Signal α | 2 · 10⁻¹⁰, where it is close to zero |

A digest over *all* fields is therefore only comparable on one kind of processor. That is what `reproduce` and `prove` use, on the computer where the experiments were made. The automatic tests compare what was ordered, filled and earned.


numpy 2.5.3, pandas 3.0.5, scipy 1.18.1, matplotlib 3.11.2, pybind11 3.1.0, websockets 17.4, pytest 9.1.1.

The engine hash covers every C++ source file. Line endings matter, so `.gitattributes` keeps them the same on every system.

| | |
|---|---|
| Engine version | `378cc1541d6d` |
| Published results | see "Data version" in the terminal, or `python -c "from quantlob.about import data_version; print(data_version())"` |

## Datasets

| Study | Data | Hash |
|---|---|---|
| `itch_MSFT` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `46fc1299db5de875` |
| `lobster_MSFT` | LOBSTER, 2012-06-21, ten levels | `810117b26507ddd6` |
| `itch_AAPL` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `37f65fadf8c0c19d` |
| `lobster_AAPL` | LOBSTER, 2012-06-21, ten levels | `57f32515915fe7f4` |
| `itch_AMZN` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `f411d090bb5b7bd5` |
| `lobster_AMZN` | LOBSTER, 2012-06-21, ten levels | `24726d87e51ad0cf` |
| `itch_GOOG` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `b365923f72802eb3` |
| `lobster_GOOG` | LOBSTER, 2012-06-21, ten levels | `17440fbc96f11f79` |
| `itch_META` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `829e6b30efa1f087` |
| `itch_NVDA` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `4d31f9c07b5f2ada` |
| `itch_TSLA` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `d54ead346dbce32d` |
| `itch_AVGO` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `924514e853c0d0be` |
| `itch_INTC` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `19e325be6709b440` |
| `lobster_INTC` | LOBSTER, 2012-06-21, ten levels | `81469beee6a8d91a` |
| `itch_AMD` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `20077862c4c58b54` |
| `itch_QCOM` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `2a1888d939492188` |
| `itch_MU` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `8d7bf724c0e0f7d9` |
| `itch_AMAT` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `df6601e1106d5011` |
| `itch_CSCO` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `09eefc86f6ecd6b3` |
| `itch_NFLX` | Nasdaq TotalView-ITCH, 2025-12-08 to 2025-12-12 | `6806598db34f2725` |
| `bitstamp_btcusd` | Bitstamp, 2026-12-22 | `047aa4aba6cd9ae3` |
| `bitstamp_ethusd` | Bitstamp, 2026-12-22 | `de4359f594f861df` |
| `demo_SYNTH` | synthetic, seed in the code | `703fe9d9b3990e6e` |

A study over several days has one hash over all of them; the hash of every single day is in `results/published/index.json`. Equal hash, equal data. The Bitstamp recordings of 22 December 2026 cannot be made again by anybody else, so these two studies can be checked only against their published statistics.

The Nasdaq parser verifies the checksum at the end of each day file. If your hash differs from the one here, the file, the symbol or the parser differs, and the program will say that an experiment ran on other data.

## Configuration and seeds

Every run stores its complete configuration, so nothing depends on defaults that may change.

- `experiments/MM-2026-NNNN/experiment.json`: configuration, data hash, engine hash, seed, results, and digests of orders, fills and equity.
- `experiments/test_lock.json`: every opening of a locked test window with the configuration that opened it.
- Randomness exists in four places, all seeded: jitter of the delay (off by default), the probabilistic queue model, block bootstraps, Monte Carlo runs. The seed of a run is `config.seed`, by default 1.
- The synthetic market comes from seed and parameters in `python/quantlob/data/adapters.py`. The synthetic exchange messages for the tests come from `python/quantlob/live/synthetic.py`.

## One experiment again

```bash
python -m quantlob reproduce MM-2026-0138
```

runs the locked test of MSFT on 12 December 2025 again and compares every fill. Without the data it says what to install. On the synthetic market it works at once:

```bash
python -m quantlob reproduce DEMO-2026-0006
```

## Expected outputs

| Experiment | Market | Strategy | Net P&L | Passive fills |
|---|---|---|---|---|
| DEMO-2026-0003 | synthetic | Fixed spread | +1,130.27 | 1,361 |
| DEMO-2026-0006 | synthetic | Signal-enhanced | +1,171.92 | 2,618 |
| MM-2026-0138 | MSFT, 2025-12-12 | Signal-enhanced | −45.44 | 186 |

The synthetic market has predictable patterns built in. Its profit only shows that the pipeline can find one.

## The whole study of a market

```bash
python -m quantlob study itch_MSFT --dry-run
```

rehearses on development data without touching the locked window or the registry. Without `--dry-run` it opens the test window, and the ledger refuses that a second time for another configuration. `lab` runs robustness, capacity and Monte Carlo, `cross` compares the markets, `validate` holds the models against the validation session, `report` writes the documents.

One study takes minutes; all of them with the largest days take hours and up to 7 GB of memory.

## Live sessions

A recorded session has to give the same tape, orders, fills and P&L when it is replayed:

```bash
python -m quantlob live-report
```

lists the sessions on your computer and what their comparison said. What was measured in the moment, such as delays, is stored but not compared.

## Benchmark methodology

See [BENCHMARKS.md](BENCHMARKS.md). Timings are not part of any result hash.
