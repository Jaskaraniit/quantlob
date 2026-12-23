"""One WebSocket connection that is expected to fail: opening, subscribing, heartbeats, round trips, silence, back-off, reconnecting.

It does not interpret messages. What comes in is stamped with the local receive time before anything else happens to it.
"""
from __future__ import annotations

import asyncio
import random
import ssl
from collections import deque
from typing import Awaitable, Callable

from .quality import SEC, ClockEstimate, Rate, now

DISCONNECTED, CONNECTING, CONNECTED, WAITING = "DISCONNECTED", "CONNECTING", "CONNECTED", "RECONNECTING"


async def dial(url: str):
    """Open a real connection. Tests pass their own function that returns an object with send, recv, ping and close."""
    import websockets
    return await websockets.connect(url, ssl=ssl.create_default_context() if url.startswith("wss") else None, max_size=None, open_timeout=15, ping_interval=None, close_timeout=2)


class Connection:
    PING_S, PONG_S = 10.0, 10.0   # a ping measures the round trip; without an answer the line is dead
    BACKOFF_S = (0.5, 1, 2, 4, 8, 15, 30)

    def __init__(self, url: Callable[[], str], greet: Callable[[], list[str]], sink: Callable[[str, int, object], None], *, heartbeat: str | None = None, silence_s: float = 30.0,
                 dialer: Callable[[str], Awaitable] | None = None, clock: Callable[[], int] = now, pause: Callable[[float], Awaitable] = asyncio.sleep):
        self.url, self.greet, self.sink, self.heartbeat, self.silence_s = url, greet, sink, heartbeat, silence_s
        self.dialer, self.clock, self.pause = dialer or dial, clock, pause
        self.status, self.since, self.error = DISCONNECTED, clock(), ""
        self.connects = self.failures = self.received = self.bytes = 0
        self.last_message = 0
        self.rate, self.clocks = Rate(), ClockEstimate()
        self.ws, self.task, self.wanted = None, None, False
        self.history: deque = deque(maxlen=200)  # (time, status, why)

    def _set(self, status: str, why: str = "") -> None:
        self.status, self.since = status, self.clock()
        self.history.append((self.since, status, why))

    # ----------------------------------------------------------- lifecycle
    def start(self) -> None:
        if self.task is None or self.task.done():
            self.wanted = True
            self.task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self.wanted = False
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        self.task = None
        self._set(DISCONNECTED, "closed by us")

    async def send(self, text: str) -> None:
        if self.ws is not None and self.status == CONNECTED:
            await self.ws.send(text)

    async def drop(self, why: str) -> None:
        """Close the line on purpose. The manager then reconnects as after any other failure."""
        self.error = why
        if self.ws is not None:
            await self.ws.close()

    async def _run(self) -> None:
        tries = 0
        while self.wanted:
            why = ""
            helpers: list[asyncio.Task] = []
            try:
                self._set(CONNECTING)
                self.ws = await self.dialer(self.url())
                self.connects += 1
                self.last_message = self.clock()
                self._set(CONNECTED)
                self.sink("open", self.clock(), "")
                for text in self.greet():
                    await self.ws.send(text)
                helpers = [asyncio.create_task(self._keepalive())]
                while self.wanted:  # asked every time: before Python 3.12 `wait_for` can lose a cancellation when a message arrives at that moment
                    try:
                        text = await asyncio.wait_for(self.ws.recv(), self.silence_s)
                    except (asyncio.TimeoutError, TimeoutError):
                        raise ConnectionError(f"no message for {self.silence_s:g} s") from None
                    t = self.clock()
                    tries = 0
                    self.last_message = t
                    self.received += 1
                    self.bytes += len(text)
                    self.rate.add(t)
                    self.sink("data", t, text)
                why = "closed by us"
                return
            except asyncio.CancelledError:
                why = "closed by us"
                raise
            except Exception as e:  # every kind of failure ends the connection, never the manager
                why = self.error or f"{type(e).__name__}: {e}"[:200]
                self.failures += 1
            finally:
                for h in helpers:
                    h.cancel()
                was, self.ws = self.ws, None
                if self.status == CONNECTED:
                    self.sink("close", self.clock(), why)
                if was is not None:
                    try:
                        await asyncio.wait_for(asyncio.shield(was.close()), 2)
                    except (Exception, asyncio.CancelledError):  # noqa: BLE001  the line is gone anyway
                        pass
            self.error = why
            self._set(WAITING, why)
            wait = self.BACKOFF_S[min(tries, len(self.BACKOFF_S) - 1)]
            tries += 1
            await self.pause(wait * random.uniform(0.8, 1.2))
            self.error = ""

    async def _keepalive(self) -> None:
        while True:
            try:
                sent = self.clock()
                await asyncio.wait_for(await self.ws.ping(), self.PONG_S)
                self.clocks.round_trip(self.clock() - sent)
                if self.heartbeat:
                    await self.ws.send(self.heartbeat)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001  no answer: the reader is waiting on a dead line
                await self.drop("no answer to a ping")
                return
            await asyncio.sleep(self.PING_S)

    # -------------------------------------------------------------- report
    def health(self) -> dict:
        t = self.clock()
        return dict(status=self.status, since=self.since, connects=self.connects, reconnects=max(0, self.connects - 1), failures=self.failures, received=self.received, bytes=self.bytes,
                    per_s=self.rate.per_s(t), silent_s=(t - self.last_message) / SEC if self.last_message else None, error=self.error, clock=self.clocks.as_dict(),
                    history=[dict(at=a, status=s, why=w) for a, s, w in self.history])
