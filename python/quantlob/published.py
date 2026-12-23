"""The public edition of the studies on exchange data: statistics only.

The repository holds no market data of an exchange (data/README.md says why). What it holds of each study is in results/published/: its
configuration, hashes, test results, robustness runs and calibration. The terminal shows them wherever the market data themselves are not
installed, and says so. A study that was made on this computer always takes precedence.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

HOME = Path(__file__).resolve().parents[2] / "results" / "published"
NOT_PUBLIC = "messages, orders, books, trades, quotes and series of prices"
PRICES = {"mid", "reservation", "curve_mid"}  # fields that hold a price per moment


def without(x):
    """A copy without the fields that hold a price per moment."""
    if isinstance(x, dict):
        return {k: None if k in PRICES and isinstance(v, (list, dict)) else without(v) for k, v in x.items()}
    return [without(v) for v in x] if isinstance(x, list) else x


def series_of_prices(x, price: float, tick: float, at: str = "") -> list[str]:
    """Places that hold several numbers in a row close to the price of the market, in currency or in ticks. Counts and sizes can be close
    to it by chance, so a hit needs at least eight numbers that also lie close to each other, as prices of one day do."""
    if isinstance(x, dict):
        return [y for k, v in x.items() for y in series_of_prices(v, price, tick, f"{at}.{k}")]
    if not isinstance(x, list):
        return []
    n = [v for v in x if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if len(n) >= 8 and any(sum(abs(v / p - 1) < 0.1 for v in n) > 0.9 * len(n) for p in (price, price / tick)):
        return [at]
    return [y for v in x for y in series_of_prices(v, price, tick, at + "[]") if isinstance(v, (dict, list))]


@lru_cache(maxsize=1)
def index() -> dict:
    f = HOME / "index.json"
    return json.loads(f.read_text()) if f.exists() else dict(datasets=[], markets=[], catalog={})


def names() -> list[str]:
    return [m["name"] for m in index()["datasets"]]


def study_file(name: str) -> Path:
    """The study of a market: the one made here, else the published one."""
    mine = HOME.parent / f"{name}.json"
    return mine if mine.exists() else HOME / f"{name}.json"


def document(name: str) -> dict:
    if name not in [*names(), "cross"]:
        raise FileNotFoundError(f"no published results of {name}")
    return json.loads((HOME / f"{name}.json").read_text())


__all__ = ["HOME", "NOT_PUBLIC", "without", "series_of_prices", "index", "names", "study_file", "document"]
