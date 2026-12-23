# Contributing

Bug reports, reproductions of a result and corrections of a model are the most useful contributions. A new screen has to answer a question that no other screen answers.

## Setup

```bash
git clone https://github.com/Jaskaraniit/quantlob.git && cd quantlob
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && make -j4
export PYTHONPATH=python
python -m quantlob demo --no-serve
```

## Tests

| | |
|---|---|
| `make test` | Python and C++ through Python |
| `make asan` | The engine with address and undefined-behavior sanitizers |
| `python -m quantlob check` | Everything, including the browser suites, with a record in `results/tests.json` |
| `python -m quantlob safety` | No way to send an order |
| `python scripts/build_site.py --static && node tests/public.test.js` | The public site |

Tests that need exchange data are skipped without them. The browser suites `terminal`, `v5`, `live_ui`, `v5_live` and `market` are written for a complete installation with data; `public` runs anywhere.

Do not commit `results/tests.json` from an installation without the data: it would replace the record of the complete run.

## Rules that are not negotiable

1. **No real orders.** Nothing that could send one, and no credentials in code, logs, browser or environment variables of the program. `safety.py` fails the build.
2. **No market data of an exchange,** not in tests, pictures or issues. `tests/test_public.py` looks for it.
3. **Results do not change by accident.** After a change of C++ code, `python -m quantlob prove` has to report identical experiments (it needs the data; say so in the pull request if you do not have them, and we run it). A change that is meant to alter results needs a reason, new experiments, and an entry in the changelog.
4. **The locked tests stay locked.** Nothing may be tuned on them, and every opening stays in the ledger.
5. **Say what is measured, modeled and estimated.** The words have fixed meanings, listed on the screen Assumptions.

## Style

- C++20, no exceptions in hot paths, integers for prices and sizes. Every parameter of a model is in a config struct with a comment that says what it means.
- Python 3.11, type hints, wide lines where they help reading. No new dependency without a reason.
- JavaScript without a build step and without dependencies, checked by `tsc --checkJs`.
- Comments say why. Names say what.

## Adding a strategy

1. In Python, write a function as in `examples/custom_strategy.py`. This is enough to try an idea.
2. In C++, add a case to `StratKind` and `QuotingStrategy::quote_into`, or derive from `Strategy`. It has to reduce to reservation price, half spreads and sizes, so that the terminal can explain it.
3. Register the name in `python/quantlob/config.py`, `research/strategies.py` and `terminal/explain.py`.
4. Test it against the Python reference in `reference.py`.

## Adding a data source

- **History:** subclass `DataAdapter` in `python/quantlob/data/adapters.py`, decorate it with `@register`, return normalized events. Add the market and the license of the source to `markets.toml`. Quality checks run on their own.
- **Live:** subclass `MarketDataAdapter` in `live/venues.py` and write a `Normalizer`. It must not look at a clock, or recordings cannot be reproduced. New addresses have to be added to `safety.py`, and only public market-data addresses are accepted. Add its wire format to `live/synthetic.py`, so that it is tested without recordings.

## Adding an experiment

Runs go through `Registry.record`, which stores configuration, hashes, seed and digests. State the hypothesis and the rule for the answer before you open a locked window. Numbers in documents come from stored results, never from the keyboard.

## Changing the terminal

A panel is an entry in `QL.panels` with a title, the state it depends on and a `draw` or `chart` function. Screens are layouts in `views.js` and `nav.js`, each with the one question it answers. Look at it at 390, 820, 1440 and 1920 pixels.

## Benchmarks

A claim about speed needs two versions measured alternately on the same computer, bit-identical results, and the numbers in the pull request. See [BENCHMARKS.md](BENCHMARKS.md).

## Releases

`main` has to be green, and `python -m quantlob check` and `prove` have to pass on an installation with the data. Then set the version in `python/quantlob/__init__.py` and `CITATION.cff`, write the changelog, and push a tag `vX.Y.Z`. The release workflow repeats tests and builds and writes the notes.

## Pull requests

Small, with one purpose. Say what changed, how you checked it, and what you could not check.
