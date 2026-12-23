"""Exchanges. The rest of the system knows only the interface; adding an exchange means adding a class here and a normalizer.

PUBLIC MARKET DATA ONLY. The interface has no way to send an order, and no adapter reads a key or knows an account.
"""
from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import AsyncIterator, Callable

from .connection import CONNECTED, Connection
from .normalize import BinanceDepth, BitstampOrders, LiveInstrument, Normalizer
from .quality import now


class NotConfigured(RuntimeError):
    """The feed exists as an interface but nothing is connected to it."""


@dataclass(slots=True)
class Message:
    kind: str           # open | close | data | bad
    symbol: str         # "" when the message is about the connection
    recv: int           # local receive time, ns
    obj: object = None  # decoded message
    text: str = ""      # as received
    decode_ns: int = 0


def http_get(url: str) -> str:
    """Public GET request. The generic client name says nothing about the user."""
    r = urllib.request.Request(url, headers={"User-Agent": "python-urllib/3"})
    with urllib.request.urlopen(r, timeout=20) as f:
        return f.read().decode()


class MarketDataAdapter(ABC):
    """connect, disconnect, subscribe, unsubscribe, snapshot, stream, health, record."""
    venue = title = level = ""
    note = ""             # what the feed can and cannot show
    heartbeat: str | None = None
    silence_s = 30.0      # a connection without any message for this long is considered dead
    stale_s = 5.0         # default: a market without any message for this long is stale
    snapshot_gap_s = 5.0  # never ask for snapshots faster than this

    def __init__(self, dialer=None, fetch: Callable[[str], str] | None = None, clock: Callable[[], int] = now):
        self.fetch, self.clock = fetch or http_get, clock
        self.symbols: list[str] = []
        self.queue: asyncio.Queue[Message] = asyncio.Queue()
        self.recorders: dict[str, Callable[[str, int, str], None]] = {}
        self.line = Connection(self.url, self.greet, self._receive, heartbeat=self.heartbeat, silence_s=self.silence_s, dialer=dialer, clock=clock)

    # --------------------------------------------------- to be implemented
    @classmethod
    @abstractmethod
    def instruments(cls) -> list[LiveInstrument]: ...
    @abstractmethod
    def url(self) -> str: ...
    @abstractmethod
    def greet(self) -> list[str]: ...
    @abstractmethod
    def hello(self, symbol: str, on: bool) -> list[str]: ...
    @abstractmethod
    def route(self, m) -> str | None: ...
    @abstractmethod
    def snapshot_url(self, symbol: str) -> str: ...
    @abstractmethod
    def normalizer(self, symbol: str) -> Normalizer: ...

    @classmethod
    def configured(cls) -> tuple[bool, str]:
        return True, ""

    @classmethod
    def instrument(cls, symbol: str) -> LiveInstrument:
        for i in cls.instruments():
            if i.symbol == symbol:
                return i
        raise KeyError(f"{cls.title or cls.venue} has no market {symbol}")

    # ----------------------------------------------------------- interface
    async def connect(self) -> None:
        self.line.start()

    async def disconnect(self) -> None:
        await self.line.stop()

    async def subscribe(self, symbol: str) -> None:
        self.instrument(symbol)
        if symbol not in self.symbols:
            self.symbols.append(symbol)
            if self.line.status == CONNECTED:
                self.queue.put_nowait(Message("open", symbol, self.clock()))
                for text in self.hello(symbol, True):
                    await self.line.send(text)

    async def unsubscribe(self, symbol: str) -> None:
        if symbol in self.symbols:
            self.symbols.remove(symbol)
            for text in self.hello(symbol, False):
                await self.line.send(text)
            self.queue.put_nowait(Message("close", symbol, self.clock(), text="unsubscribed"))

    async def snapshot(self, symbol: str) -> tuple[int, int, str]:
        """(request time, receive time, text) of a full book."""
        sent = self.clock()
        text = await asyncio.to_thread(self.fetch, self.snapshot_url(symbol))
        return sent, self.clock(), text

    async def time(self) -> tuple[int, int, int] | None:
        """(request time, receive time, exchange time) where the exchange tells its clock, else None."""
        return None

    async def stream(self) -> AsyncIterator[Message]:
        while True:
            yield await self.queue.get()

    def waiting(self) -> list[Message]:
        """Everything that has arrived and was not looked at yet, without waiting."""
        out = []
        while not self.queue.empty():
            out.append(self.queue.get_nowait())
        return out

    def health(self) -> dict:
        return self.line.health() | dict(venue=self.venue, title=self.title, level=self.level, symbols=list(self.symbols), backlog=self.queue.qsize(), note=self.note)

    def record(self, symbol: str, write: Callable[[str, int, str], None] | None) -> None:
        """Hand every message of a market, as received, to `write(kind, receive time, text)`. None stops it."""
        if write is None:
            self.recorders.pop(symbol, None)
        else:
            self.recorders[symbol] = write

    # ------------------------------------------------------------ receiving
    def _receive(self, kind: str, recv: int, text) -> None:
        if kind != "data":
            for s in self.symbols:
                self.queue.put_nowait(Message(kind, s, recv, text=text))
            return
        a = self.clock()
        try:
            m = json.loads(text)
            symbol = self.route(m)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            for s in self.symbols:  # it is unknown whose message this was, so nobody may go on as if nothing had happened
                self.queue.put_nowait(Message("bad", s, recv, text=text if isinstance(text, str) else repr(text)))
            return
        if symbol is not None and symbol in self.symbols:
            self.queue.put_nowait(Message("data", symbol, recv, m, text, self.clock() - a))


class BitstampAdapter(MarketDataAdapter):
    """Order by order, with a chained sequence number on every message."""
    venue, title, level = "bitstamp", "Bitstamp", "L3"
    note = "Every order is visible. Queue places follow from the arrival order."
    heartbeat = json.dumps({"event": "bts:heartbeat"})
    CHANNELS = ("live_orders", "live_trades")

    @classmethod
    def instruments(cls):
        return [LiveInstrument("bitstamp", s, s.lower(), s[:3], "USD", "L3") for s in ("BTCUSD", "ETHUSD")]

    def url(self):
        return "wss://ws.bitstamp.net"

    def hello(self, symbol, on):
        return [json.dumps({"event": f"bts:{'' if on else 'un'}subscribe", "data": {"channel": f"{c}_{self.instrument(symbol).native}"}}) for c in self.CHANNELS]

    def greet(self):
        return [t for s in self.symbols for t in self.hello(s, True)]

    def route(self, m):
        ev = m["event"]
        if ev == "bts:request_reconnect":  # announced maintenance: the documentation asks clients to connect again
            asyncio.get_running_loop().create_task(self.line.drop("the exchange asked for a reconnect"))
            return None
        if ev.startswith("bts:"):
            if ev == "bts:error":
                self.line.error = str(m.get("data"))[:200]
            return None
        return m["channel"].rsplit("_", 1)[1].upper()

    def snapshot_url(self, symbol):
        return f"https://www.bitstamp.net/api/v2/order_book/{self.instrument(symbol).native}/?group=2"

    def normalizer(self, symbol):
        return BitstampOrders(self.instrument(symbol))


class BinanceAdapter(MarketDataAdapter):
    """Sizes per price in steps of 100 ms, plus every trade. The same protocol serves Binance.US and Binance.com.

    Binance decides by location who may use which of the two. The default is Binance.US; where Binance.com serves you, set
    QUANTLOB_BINANCE=com.
    """
    venue, level = "binance", "L2"
    note = "Only the size per price is public, bundled every 100 ms. Queue places are ESTIMATED."
    stale_s = 10.0
    HOSTS = {"us": ("Binance.US", "wss://stream.binance.us", "https://api.binance.us"), "com": ("Binance", "wss://stream.binance.com:443", "https://api.binance.com")}
    region = os.environ.get("QUANTLOB_BINANCE", "us") if os.environ.get("QUANTLOB_BINANCE", "us") in HOSTS else "us"
    title = HOSTS[region][0]

    @classmethod
    def instruments(cls):
        return [LiveInstrument("binance", s, s.lower(), s[:3], "USDT", "L2") for s in ("BTCUSDT", "ETHUSDT")]

    def _streams(self, symbol):
        return [f"{symbol.lower()}@depth@100ms", f"{symbol.lower()}@trade"]

    def url(self):
        return self.HOSTS[self.region][1] + "/stream"

    def hello(self, symbol, on):
        return [json.dumps({"method": "SUBSCRIBE" if on else "UNSUBSCRIBE", "params": self._streams(symbol), "id": 1})]

    def greet(self):
        return [json.dumps({"method": "SUBSCRIBE", "params": [x for s in self.symbols for x in self._streams(s)], "id": 1})] if self.symbols else []

    def route(self, m):
        if "stream" not in m:  # answer to a subscription
            if m.get("error"):
                self.line.error = str(m["error"])[:200]
            return None
        return m["data"]["s"]

    def snapshot_url(self, symbol):
        return f"{self.HOSTS[self.region][2]}/api/v3/depth?symbol={symbol}&limit=5000"

    async def time(self):
        sent = self.clock()
        js = json.loads(await asyncio.to_thread(self.fetch, self.HOSTS[self.region][2] + "/api/v3/time"))
        return sent, self.clock(), int(js["serverTime"]) * 1_000_000

    def normalizer(self, symbol):
        return _Unwrapped(self.instrument(symbol))


class _Unwrapped(BinanceDepth):
    """The combined stream wraps every message as {stream, data}."""

    def message(self, recv, m):
        super().message(recv, m.get("data", m) if isinstance(m, dict) else m)


class NasdaqITCHAdapter(MarketDataAdapter):
    """Place for a licensed Nasdaq TotalView-ITCH 5.0 connection.

    Nasdaq sells this feed; there is no public one. Without a contract there is nothing to connect to, and this class refuses to
    start instead of showing invented data. The parser for the messages exists and is used on recorded days (cpp/src/itch.cpp).
    A licensed feed (MoldUDP64 or SoupBinTCP) would hand its messages to that parser and its events to the same live engine.
    """
    venue, title, level = "nasdaq", "Nasdaq TotalView-ITCH", "L3"
    note = "Order by order. Needs a license and a line from Nasdaq or a vendor."

    def __init__(self, *a, **k):
        raise NotConfigured("NASDAQ LIVE: DATA SOURCE NOT CONFIGURED")

    @classmethod
    def configured(cls):
        return False, "DATA SOURCE NOT CONFIGURED"

    @classmethod
    def instruments(cls):
        from ..data.markets import Universe
        return [LiveInstrument("nasdaq", m.symbol, m.symbol, m.symbol, "USD", "L3", 100, 1e4, 1.0) for m in Universe().markets if m.venue == "NASDAQ"]

    url = greet = hello = route = snapshot_url = normalizer = None  # type: ignore[assignment]


VENUES: dict[str, type[MarketDataAdapter]] = {c.venue: c for c in (BitstampAdapter, BinanceAdapter, NasdaqITCHAdapter)}
__all__ = ["VENUES", "MarketDataAdapter", "BitstampAdapter", "BinanceAdapter", "NasdaqITCHAdapter", "NotConfigured", "Message", "http_get", "urllib"]
