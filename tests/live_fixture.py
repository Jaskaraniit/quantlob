"""75 seconds of messages from two exchanges, and an exchange that plays them back. No test needs the internet.

tests/fixtures/live_bitstamp.jsonl.gz   BTC/USD and ETH/USD, order by order, on one connection, with two full books of each
tests/fixtures/live_binance.jsonl.gz    BTC/USDT and ETH/USDT, sizes per price, on one connection, with two full books of each
A line is [receive time ns, "WS" | "REST", symbol or "", request time ns, text exactly as received].

These are recordings of real exchanges and are not part of the public repository (data/README.md). Without them the tests run on messages
that quantlob.live.synthetic makes from a seed in the same formats, and compare with tests/golden_live_synthetic.json.

`Playback` answers like the exchange: messages in their rhythm, and a full book for ANY moment, rebuilt from the recording. So a test can
cut the line, lose or damage messages anywhere, and then check that the book is right again.
"""
from __future__ import annotations

import asyncio
import gzip
import json
import time
from functools import lru_cache
from pathlib import Path

import numpy as np

from quantlob import _core
from quantlob.live import synthetic
from quantlob.live.market import LiveMarket
from quantlob.live.paper import make_config, split_latency
from quantlob.live.venues import BinanceAdapter, BitstampAdapter

HERE = Path(__file__).parent
SEC, MS = 1_000_000_000, 1_000_000
CLASS = {"bitstamp": BitstampAdapter, "binance": BinanceAdapter}


RECORDED = all((HERE / f"fixtures/live_{v}.jsonl.gz").exists() for v in CLASS)
GOLDEN = HERE / ("golden_live.json" if RECORDED else "golden_live_synthetic.json")


@lru_cache(maxsize=2)
def rows(venue: str) -> list[list]:
    if not RECORDED:
        return synthetic.rows(venue)
    with gzip.open(HERE / f"fixtures/live_{venue}.jsonl.gz", "rt") as f:
        return [json.loads(x) for x in f]


class Clock:
    """A clock that a test moves by hand."""

    def __init__(self, t: int):
        self.t = t

    def __call__(self) -> int:
        return self.t


class Player:
    """The live chain without threads: adapter, normalizer, book, analytics, accounts, recorder, on a clock that follows the recording."""

    def __init__(self, venue: str, symbols: tuple[str, ...], home: Path | None = None, **market):
        self.rows, self.venue = rows(venue), venue
        self.clock = Clock(self.rows[0][0])
        self.a = CLASS[venue](clock=self.clock)
        self.a.symbols = list(symbols)
        self.m = {s: LiveMarket(self.a.instrument(s), self.a.normalizer(s), clock=self.clock, **market) for s in symbols}
        for m in self.m.values():
            m.clocks.round_trip(100 * MS)
            if home:
                m.home = home
        self.plans: list[tuple[int, object]] = []
        self.start = self.clock.t

    @property
    def one(self) -> LiveMarket:
        return next(iter(self.m.values()))

    def at(self, second: float, fn) -> "Player":
        """Do something at a moment of the recording."""
        self.plans.append((self.start + int(second * SEC), fn))
        self.plans.sort(key=lambda x: x[0])
        return self

    def deliver(self) -> None:
        for s, m in self.m.items():
            mine = [x for x in self.inbox if x.symbol == s]
            if mine:
                m.handle(mine)
        self.inbox = []

    def run(self, until: float = 1e9, change=None, snapshots: bool = True, first: float = 0.0) -> "Player":
        """Play the rows. `change(i, row)` may return the row, another one, None (lost) or a list."""
        a, self.inbox = self.a, []
        if not first:
            a._receive("open", self.clock.t, "")
        next_tick = self.clock.t
        for i, r in enumerate(self.rows):
            if r[0] < self.start + first * SEC:
                continue
            if r[0] > self.start + until * SEC:
                break
            for x in ([y for y in z if y] if isinstance(z := change(i, r) if change else r, list) and z and isinstance(z[0], (list, type(None))) else [z]):
                if x is None:
                    continue
                while self.plans and self.plans[0][0] <= x[0]:
                    self._tick(max(self.clock.t, self.plans[0][0]))
                    self.plans.pop(0)[1](self)
                while next_tick < x[0]:
                    self._tick(max(self.clock.t, next_tick))
                    next_tick += 50 * MS
                self.clock.t = max(self.clock.t, x[0])
                if x[1] == "WS":
                    a._receive("data", x[0], x[4])
                    self.inbox += a.waiting()
                    self.deliver()
                elif snapshots and x[2] in self.m and self.m[x[2]].norm.wants_snapshot:
                    self.m[x[2]].take_snapshot(x[3], x[0], x[4])
        return self

    def _tick(self, t: int) -> None:
        self.clock.t = t
        for m in self.m.values():
            m.tick()

    def wait(self, seconds: float, step: float = 0.05) -> None:
        """Nothing arrives, time goes on."""
        for _ in range(int(seconds / step)):
            self._tick(self.clock.t + int(step * SEC))

    def feed(self, kind: str, text: str = "") -> None:
        self.a._receive(kind, self.clock.t, text)
        self.inbox = self.a.waiting()
        self.deliver()


class Books:
    """Full books at any moment, in the format of the exchange."""

    def __init__(self, venue: str):
        self.venue, self.tape, self.marks = venue, {}, {}
        p = Player(venue, ("BTCUSD", "ETHUSD") if venue == "bitstamp" else ("BTCUSDT", "ETHUSDT"), keep_s=1e6)
        if venue == "binance":
            for m in p.m.values():
                m.norm.recent = __import__("collections").deque()
        p.run()
        for s, m in p.m.items():
            m.norm.flush(p.clock.t, True)
            m._pump()
            self.tape[s], self.marks[s] = m.tape.view.copy(), list(getattr(m.norm, "recent", []))

    def at(self, symbol: str, recv: int) -> str:
        """What the exchange would answer to a request that reaches it 60 ms before `recv`."""
        t, v = recv - 60 * MS, self.tape[symbol]
        head = {}
        if self.venue == "bitstamp":
            ts = max(int(v["ts"][0]), t // 1000 * 1000)
            head = dict(timestamp=str(ts // SEC), microtimestamp=str(ts // 1000))
        else:
            mark = [x for x in self.marks[symbol] if x[1] <= t] or self.marks[symbol][:1]
            head, ts = dict(lastUpdateId=mark[-1][0]), mark[-1][1]
        b = _core.OrderBook()
        b.apply(v[v["ts"] <= ts])
        ins = CLASS[self.venue].instrument(symbol)
        px, qt = (lambda p: f"{p / ins.price_scale:.2f}"), (lambda q: f"{q / ins.qty_scale:.8f}")
        if self.venue == "bitstamp":
            side = lambda s: [[px(p), qt(q), str(o)] for p, _, _ in b.depth(s, 10**6) for o, q in b.queue(s, p)]  # noqa: E731
        else:
            side = lambda s: [[px(p), qt(q)] for p, q, _ in b.depth(s, 1000)]  # noqa: E731
        return json.dumps(head | dict(bids=side(1), asks=side(-1)))


@lru_cache(maxsize=2)
def books(venue: str) -> Books:
    return Books(venue)


class Socket:
    """The exchange's end of a connection."""

    def __init__(self, exchange: "Playback"):
        self.x, self.sent, self.open, self.i = exchange, [], True, None
        self.gone = asyncio.Event()

    async def send(self, text: str) -> None:
        if not self.open:
            raise ConnectionError("closed")
        self.sent.append(text)

    async def ping(self):
        f = asyncio.get_running_loop().create_future()
        if self.x.pong:
            asyncio.get_running_loop().call_later(0.01, lambda: f.done() or f.set_result(None))
        return f

    async def recv(self) -> str:
        x = self.x
        if self.i is None:
            self.i = next((k for k, r in enumerate(x.ws) if r[0] > x.clock()), len(x.ws))
        while True:
            if self.gone.is_set():
                raise ConnectionError("the exchange closed the connection")
            wait = 0.05 if self.i >= len(x.ws) or x.mute else max(0.0, (x.ws[self.i][0] - x.clock()) / SEC / x.speed)
            if wait > 0:
                try:
                    await asyncio.wait_for(self.gone.wait(), min(wait, 0.05))
                except (asyncio.TimeoutError, TimeoutError):
                    pass
                if x.mute:
                    self.i = next((k for k, r in enumerate(x.ws) if r[0] > x.clock()), len(x.ws))
                continue
            text = x.ws[self.i][4]
            self.i += 1
            if x.damage and self.counts(text):
                text = x.damage.pop(0)(text)
                if text is None:
                    continue
            return text

    def counts(self, text: str) -> bool:
        """The recording holds two Bitstamp markets on one line. Damage goes to book messages of a market that was subscribed: nobody would
        notice, or should notice, a lost message of the other one."""
        channel = json.loads(text).get("channel", "")
        return not channel or ("trades" not in channel and any(f'"{channel}"' in t for t in self.sent))

    async def close(self) -> None:
        self.open = False
        self.gone.set()


class Playback:
    """An exchange that plays the recording, `speed` times as fast, from second `start` on."""

    def __init__(self, venue: str, speed: float = 1.0, start: float = 3.0):
        self.venue, self.speed, self.books = venue, speed, books(venue)
        self.ws = [r for r in rows(venue) if r[1] == "WS"]
        self.t0, self.real0 = self.ws[0][0] + int(start * SEC), time.time_ns()
        self.sockets: list[Socket] = []
        self.asked: list[str] = []
        self.refuse = 0     # so many of the next connections fail
        self.mute = False   # connected, but no message arrives
        self.pong = True
        self.damage: list = []  # functions for the next messages: change the text, or return None to lose it

    def clock(self) -> int:
        return self.t0 + int((time.time_ns() - self.real0) * self.speed)

    async def dial(self, url: str) -> Socket:
        self.asked.append(url)
        if self.refuse:
            self.refuse -= 1
            raise OSError("connection refused")
        s = Socket(self)
        self.sockets.append(s)
        return s

    def fetch(self, url: str) -> str:
        self.asked.append(url)
        if "/time" in url:
            return json.dumps(dict(serverTime=(self.clock() - 30 * MS) // MS))
        sym = next(s for s in self.books.tape if s.lower() in url.lower())
        return self.books.at(sym, self.clock())

    def adapter(self, cls):
        return cls(dialer=self.dial, fetch=self.fetch, clock=self.clock)

    def cut(self) -> None:
        """The line breaks."""
        s = self.sockets[-1]
        s.gone._loop.call_soon_threadsafe(s.gone.set) if getattr(s.gone, "_loop", None) else s.gone.set()


def settings(half: float = 1.0, **more) -> dict:
    """A plain market maker close to the market, so that a minute is enough for fills."""
    return dict(strategy=dict(base_half_spread=half, gamma=0.05, k=0.05, A=1.0, max_depth_ticks=5000) | more)


def account(m: LiveMarket, family: str = "fixed", *, latency_ms: float = 1.0, fees: str = "crypto_mid", queue: str = "", limits: dict | None = None, half: float = 1.0, key: str = "", watch: bool = False, notional: float = 1000.0, **more):
    cfg = make_config(m.instrument, family, settings(half, **more), mid=m.row()["mid"], quote_notional=notional, latency=split_latency(0.4 * latency_ms, 0.1 * latency_ms, 0.4 * latency_ms, 0.1 * latency_ms), fees=fees, queue=queue or ("fifo" if m.ins.level == "L3" else "depletion"), limits=limits)
    return m.start_account(key or family, family, cfg, watch=watch, about=dict(settings="test"))


def book_of(m: LiveMarket, n: int = 10**6) -> dict:
    return {s: [(p, q) for p, q, _ in m.core.depth(s, n)] for s in (1, -1)}


__all__ = ["Player", "Playback", "Books", "books", "rows", "account", "settings", "book_of", "np"]
