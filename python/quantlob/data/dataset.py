"""Normalized dataset container."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from functools import cached_property
from pathlib import Path

import numpy as np

from .. import _core

ADD, CANCEL, MODIFY, EXECUTE, TRADE, CLEAR = 1, 2, 3, 4, 5, 6
TYPE_NAMES = {1: "ADD", 2: "CANCEL", 3: "MODIFY", 4: "EXECUTE", 5: "TRADE", 6: "CLEAR"}
BID, ASK = 1, -1
F_SYNTH, F_SNAPSHOT, F_BY_ID = 1, 2, 4
SEC = 1_000_000_000
EVENT_DTYPE = _core.event_dtype


@dataclass(frozen=True)
class Instrument:
    symbol: str
    tick: int  # price units
    price_scale: float  # price units per currency unit
    qty_scale: float = 1.0  # quantity units per share/coin
    lot: int = 1  # smallest order size, quantity units
    currency: str = "USD"
    unit: str = "shares"

    @property
    def tick_value(self) -> float:
        """Currency value of one tick for one share/coin."""
        return self.tick / self.price_scale


@dataclass
class Dataset:
    name: str
    events: np.ndarray
    instrument: Instrument
    t0: int  # first and last usable timestamps, ns
    t1: int
    source: str = ""
    synthetic: bool = False
    meta: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.events.dtype != EVENT_DTYPE:
            self.events = self.events.astype(EVENT_DTYPE)
        if len(self.events) and np.any(np.diff(self.events["ts"]) < 0):
            raise ValueError(f"{self.name}: events are not sorted by time")

    def __len__(self) -> int:
        return len(self.events)

    @cached_property
    def sha(self) -> str:
        return hashlib.sha256(np.ascontiguousarray(self.events).tobytes()).hexdigest()[:16]

    def window(self, t0: int, t1: int, warmup_s: float = 300, tail_s: float = 90) -> np.ndarray:
        """Events for trading in [t0, t1]: book snapshot, warm-up, session and a tail for markouts."""
        a = max(self.t0, t0 - int(warmup_s * SEC))
        return _core.slice_events(self.events, a, t1 + int(tail_s * SEC))

    def save(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{self.name}.npy"
        np.save(path, self.events)
        info = {k: v for k, v in asdict(self).items() if k != "events"} | dict(sha=self.sha, events_n=len(self))
        path.with_suffix(".json").write_text(json.dumps(info, indent=1, default=float))
        return path

    @staticmethod
    def info(path: Path) -> dict:
        """What is known about a prepared file without opening it. Files of earlier versions lack hash and size: added once."""
        side = Path(path).with_suffix(".json")
        info = json.loads(side.read_text())
        if "sha" not in info or "events_n" not in info:
            ev = np.load(path)
            info |= dict(sha=hashlib.sha256(np.ascontiguousarray(ev).tobytes()).hexdigest()[:16], events_n=len(ev))
            side.write_text(json.dumps(info, indent=1, default=float))
        return info

    @classmethod
    def load(cls, path: Path, mmap: bool = False) -> "Dataset":
        info = json.loads(Path(path).with_suffix(".json").read_text())
        info["instrument"] = Instrument(**info["instrument"])
        info = {k: v for k, v in info.items() if k not in ("sha", "events_n")}
        return cls(events=np.load(path, mmap_mode="r" if mmap else None), **info)


class Cut:
    """Events of one window in the shape in which the study tools want them."""

    def __init__(self, ev: np.ndarray, ins: Instrument):
        self.events, self.instrument = ev, ins

    def window(self, *_a, **_k) -> np.ndarray:
        return self.events


def make_events(n: int) -> np.ndarray:
    return np.zeros(n, dtype=EVENT_DTYPE)
