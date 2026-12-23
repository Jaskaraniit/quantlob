"""Train / validation / test discipline, enforced by code rather than by good intentions."""
from __future__ import annotations

import fcntl
import hashlib
import json
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

import numpy as np

from ..data.dataset import SEC, Dataset


class TestSetLocked(RuntimeError):
    __test__ = False  # not a pytest class


@dataclass(frozen=True)
class Split:
    train: tuple[int, int]
    validation: tuple[int, int]
    test: tuple[int, int]

    def __post_init__(self):
        if not self.train[0] < self.train[1] <= self.validation[0] < self.validation[1] <= self.test[0] < self.test[1]:
            raise ValueError("windows must be ordered train < validation < test and must not overlap")

    @classmethod
    def by_fraction(cls, t0: int, t1: int, train: float = 0.42, validation: float = 0.25, gap_s: float = 60) -> "Split":
        n, g = t1 - t0, int(gap_s * SEC)
        a, b = t0 + int(n * train), t0 + int(n * (train + validation))
        return cls((t0, a), (a + g, b), (b + g, t1))

    @classmethod
    def by_session(cls, windows: list[tuple[int, int]]) -> "Split":
        """Train, validation and test are three whole sessions in a row."""
        if len(windows) != 3:
            raise ValueError("three sessions are needed: one to train, one to choose, one to test")
        return cls(*windows)

    def development(self, ds: Dataset) -> Dataset:
        """The dataset with everything from the test window onwards physically removed. Tuning code gets this one,
        so it cannot touch test data even by mistake."""
        if hasattr(ds, "before"):
            return ds.before(self.test[0])
        return replace(ds, events=ds.events[ds.events["ts"] < self.test[0]].copy(), t1=self.test[0], name=ds.name + "_dev")


def config_hash(cfg: dict) -> str:
    return hashlib.sha256(json.dumps(cfg, sort_keys=True, default=float).encode()).hexdigest()[:16]


class TestLock:
    """One test window, one configuration, one look.

    The first call to `open` runs the test and writes the result to a ledger. The same configuration then returns the stored
    result. Any other configuration on an overlapping window raises, because choosing between configurations after seeing
    test results would turn the test set into a second training set.
    """
    __test__ = False

    def __init__(self, path: Path):
        self.path = Path(path)
        self.ledger = json.loads(self.path.read_text()) if self.path.exists() else []

    def _overlap(self, ds: Dataset, t0: int, t1: int) -> list[dict]:
        return [e for e in self.openings(ds.sha, t0, t1, ds.name) if not e.get("void")]

    def void(self, ds_name: str, reason: str) -> int:
        """Withdraw results that were produced by faulty code. The entry stays in the ledger with its result and the
        reason, and every later opening of the same window counts how often it has been looked at."""
        n = 0
        for e in self.ledger:
            if e["dataset"] == ds_name and not e.get("void"):
                e["void"] = reason
                n += 1
        self.path.write_text(json.dumps(self.ledger, indent=1, default=float))
        return n

    def openings(self, sha: str, t0: int, t1: int, name: str = "") -> list[dict]:
        """Entries for the same stretch of the same market. Installing another day changes the hash of a market with several sessions,
        but not the test day; there the times count from 1970, so name and time are enough to recognize it."""
        same = lambda e: e["dataset_sha"] == sha or (name and e["dataset"] == name and e["t0"] >= 86400 * SEC)  # noqa: E731
        return [e for e in self.ledger if same(e) and e["t0"] < t1 and t0 < e["t1"]]

    def is_open(self, ds: Dataset, t0: int, t1: int) -> bool:
        return bool(self._overlap(ds, t0, t1))

    def open(self, ds: Dataset, cfg: dict, window: tuple[int, int], evaluate: Callable[[], dict], note: str = "") -> dict:
        h = config_hash(cfg)
        used = self._overlap(ds, *window)
        for e in used:
            if e["config_hash"] == h and (e["t0"], e["t1"]) == tuple(window):
                return e["result"]
        if used:
            raise TestSetLocked(f"{ds.name}: this test window was already used on {used[0]['opened']} with configuration "
                                f"{used[0]['config_hash']}. Choosing again after seeing test results is not out-of-sample. Use new data.")
        res = evaluate()
        entry = dict(dataset=ds.name, dataset_sha=ds.sha, t0=int(window[0]), t1=int(window[1]), config_hash=h, config=cfg,
                                opened=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), note=note, result=res)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_suffix(".lock"), "w") as guard:  # studies of several datasets run in parallel
            fcntl.flock(guard, fcntl.LOCK_EX)
            self.ledger = json.loads(self.path.read_text()) if self.path.exists() else []
            if self._overlap(ds, *window):
                raise TestSetLocked(f"{ds.name}: another process opened this test window first")
            self.path.write_text(json.dumps(self.ledger + [entry], indent=1, default=float))
            self.ledger.append(entry)
        return res


def rolling_windows(t0: int, t1: int, train_s: float, test_s: float, gap_s: float = 0) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Works for any scale: 30 days / 7 days on long data, minutes on a single session."""
    tr, te, g = (int(x * SEC) for x in (train_s, test_s, gap_s))
    out, a = [], t0
    while a + tr + g + te <= t1:
        out.append(((a, a + tr), (a + tr + g, a + tr + g + te)))
        a += te
    return out


def deflated_sharpe(pnl: np.ndarray, trial_sharpes: np.ndarray) -> dict:
    """Bailey & Lopez de Prado: probability that the Sharpe ratio is above what the best of N useless trials would show."""
    from scipy import stats
    x = np.asarray(pnl, float)
    T, N = len(x), max(2, len(trial_sharpes))
    if x.std(ddof=1) == 0:
        return dict(dsr=0.0, benchmark=0.0, trials=N)
    sr = x.mean() / x.std(ddof=1)
    v = np.var(np.asarray(trial_sharpes) / np.sqrt(T), ddof=1)
    e = 0.5772156649
    sr0 = np.sqrt(v) * ((1 - e) * stats.norm.ppf(1 - 1 / N) + e * stats.norm.ppf(1 - 1 / (N * np.e)))
    den = np.sqrt(max(1e-12, 1 - stats.skew(x) * sr + (stats.kurtosis(x, fisher=False) - 1) / 4 * sr**2))
    return dict(dsr=float(stats.norm.cdf((sr - sr0) * np.sqrt(T - 1) / den)), benchmark=float(sr0 * np.sqrt(T)), trials=N)
