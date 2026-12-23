"""The research universe: venues, instruments, sources, and what is installed on this computer.

The list comes from markets.toml. Everything about availability is read from data/ at the moment of asking, so a market is REAL,
DEMO or MISSING because of the files that exist, never because of a label.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from .dataset import Dataset, SEC
from .sessions import SessionSet, day_of

ROOT = Path(__file__).resolve().parents[3]
REAL, DEMO, MISSING = "real", "demo", "missing"
PREFIX = {"itch": "itch_{0}", "lobster": "lobster_{0}", "bitstamp": "bitstamp_{1}", "demo": "demo_SYNTH"}
LOBSTER_DAY = "2012-06-21"


@dataclass(frozen=True)
class Market:
    symbol: str
    name: str
    venue: str
    group: str
    sources: tuple[str, ...]

    @property
    def asset(self) -> str:
        return {"NASDAQ": "US equity", "BITSTAMP": "Crypto spot", "SANDBOX": "Synthetic"}.get(self.venue, "")

    def study_name(self, source: str) -> str:
        """Name under which the study of this source is stored, e.g. itch_MSFT, lobster_MSFT, bitstamp_btcusd."""
        return PREFIX[source].format(self.symbol, self.symbol.lower())


@dataclass(frozen=True)
class Session:
    market: str
    source: str
    day: str
    file: Path

    @property
    def info(self) -> dict:
        return Dataset.info(self.file)


class Universe:
    def __init__(self, path: Path | None = None, data: Path | None = None):
        t = tomllib.loads(Path(path or ROOT / "markets.toml").read_text())
        self.venues, self.source_info, self.data = t["venue"], t["source"], Path(data or ROOT / "data")
        self.markets = [Market(m["symbol"], m["name"], m["venue"], m["group"], tuple(m["sources"])) for m in t["market"]]
        names = [m.symbol for m in self.markets]
        if len(set(names)) != len(names):
            raise ValueError(f"markets.toml lists {next(n for n in names if names.count(n) > 1)} twice")
        for m in self.markets:
            if m.venue not in self.venues or any(s not in self.source_info for s in m.sources):
                raise ValueError(f"markets.toml: {m.symbol} names an unknown venue or source")

    def __getitem__(self, symbol: str) -> Market:
        for m in self.markets:
            if m.symbol == symbol:
                return m
        raise KeyError(f"unknown market {symbol}")

    def sessions(self, m: Market) -> list[Session]:
        """Installed sessions, oldest first."""
        out = []
        for s in m.sources:
            stem = m.study_name(s)
            for f in sorted((self.data / "normalized").glob(f"{stem}.npy" if s != "itch" else f"{stem}_????-??-??.npy")):
                day = f.stem.rsplit("_", 1)[1] if s == "itch" else LOBSTER_DAY if s == "lobster" else day_of(Dataset.info(f)["t0"]) if s == "bitstamp" else "synthetic"
                out.append(Session(m.symbol, s, day, f))
        return sorted(out, key=lambda x: (x.day, x.source))

    def status(self, m: Market) -> str:
        have = {s.source for s in self.sessions(m)}
        return DEMO if m.venue == "SANDBOX" else REAL if have - {"demo"} else MISSING

    def by_study(self, name: str) -> tuple[Market, str]:
        for m in self.markets:
            for s in m.sources:
                if m.study_name(s) == name:
                    return m, s
        raise KeyError(f"no market has a study named {name}")

    def session_set(self, name: str) -> SessionSet:
        m, source = self.by_study(name)
        return SessionSet(name, [s.file for s in self.sessions(m) if s.source == source])


def trading_window(sessions: SessionSet, i: int, margin_s: float = 900) -> tuple[int, int]:
    """The part of a session that is traded: without the first and last quarter of an hour, whatever the closing time was."""
    a, b = sessions.hours(i)
    return a + int(margin_s * SEC), b - int(margin_s * SEC)
