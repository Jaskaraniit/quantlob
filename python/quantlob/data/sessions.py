"""Several trading days of one instrument, kept apart.

Every session is its own Dataset with its own file, opening book and quality record. Nothing is ever concatenated: a window lies
inside one session or it is an error, so no order, position or markout can reach from one day into the next.
"""
from __future__ import annotations

import datetime as dt
import hashlib
from functools import cached_property
from pathlib import Path

import numpy as np

from .dataset import SEC, Dataset, Instrument

DAY = 86400 * SEC


def day_of(ts: int) -> str:
    return str(dt.date(1970, 1, 1) + dt.timedelta(days=int(ts // DAY)))


class SessionSet:
    """The interface of Dataset for research code: name, instrument, window(), sha. `before(ts)` drops later sessions for good."""

    def __init__(self, name: str, files: list[Path], suffix: str = ""):
        if not files:
            raise FileNotFoundError(f"{name}: no sessions installed")
        self.name, self._files, self._open = name + suffix, sorted(files), {}
        self._info = [Dataset.info(f) for f in self._files]
        ends = [(i["t0"], i["t1"]) for i in self._info]
        if any(a[1] >= b[0] for a, b in zip(ends, ends[1:])):
            raise ValueError(f"{name}: sessions overlap in time")
        self.instrument = Instrument(**self._info[0]["instrument"])
        if any(Instrument(**i["instrument"]) != self.instrument for i in self._info):
            raise ValueError(f"{name}: tick or units differ between sessions")
        self.source = "; ".join(dict.fromkeys(i["source"] for i in self._info))
        self.synthetic = False
        self.t0, self.t1 = ends[0][0], ends[-1][1]

    # ------------------------------------------------------------- sessions
    @property
    def days(self) -> list[str]:
        return [day_of(i["t0"]) for i in self._info]

    def day(self, i: int | str) -> Dataset:
        """One session, loaded on first use. The events stay on disk and are paged in by the reader."""
        k = self.days.index(i) if isinstance(i, str) else range(len(self._files))[i]
        if k not in self._open:
            self._open[k] = Dataset.load(self._files[k], mmap=True)
        return self._open[k]

    def hours(self, i: int) -> tuple[int, int]:
        """Opening and closing time of a session as the exchange announced them."""
        m = self._info[i]["meta"]
        return int(m.get("market_open") or self._info[i]["t0"]), int(m.get("market_close") or self._info[i]["t1"])

    def _at(self, t0: int, t1: int) -> int:
        for k, i in enumerate(self._info):
            if i["t0"] <= t0 and t1 <= i["t1"]:
                return k
        raise ValueError(f"{self.name}: no single session covers {day_of(t0)} to {day_of(t1)}. Windows may not cross sessions.")

    # ------------------------------------------------------ Dataset interface
    def window(self, t0: int, t1: int, warmup_s: float = 300, tail_s: float = 90) -> np.ndarray:
        return self.day(self._at(t0, t1)).window(t0, t1, warmup_s, tail_s)

    def before(self, ts: int) -> "SessionSet":
        """Only sessions that end before `ts`: what tuning code gets. The later files are not even known to it."""
        keep = [f for f, i in zip(self._files, self._info) if i["t1"] < ts]
        return SessionSet(self.name, keep, "_dev")

    def __len__(self) -> int:
        return sum(int(i["events_n"]) for i in self._info)

    @property
    def meta(self) -> dict:
        return dict(sessions=[{k: v for k, v in i["meta"].items() if k != "halts"} | dict(day=d, events=int(i["events_n"]), sha=i["sha"], t0=i["t0"], t1=i["t1"]) for d, i in zip(self.days, self._info)])

    @cached_property
    def sha(self) -> str:
        return hashlib.sha256("".join(i["sha"] for i in self._info).encode()).hexdigest()[:16]

    @property
    def events(self):
        raise AttributeError(f"{self.name} has {len(self._files)} separate sessions; use window() or day()")
