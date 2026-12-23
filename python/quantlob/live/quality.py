"""What is known about the health of a feed: counters, rates, delays and clocks. Nothing here changes any market data."""
from __future__ import annotations

import time
from collections import deque
from dataclasses import asdict, dataclass

import numpy as np

SEC, MS = 1_000_000_000, 1_000_000
_ANCHOR = time.time_ns() - time.monotonic_ns()


def now() -> int:
    """Local wall clock in ns that never steps back: receive stamps keep their order even if the system clock is corrected."""
    return _ANCHOR + time.monotonic_ns()


@dataclass
class Quality:
    """Counted by the normalizer from the messages alone, so a recording gives the same numbers again."""
    messages: int = 0        # everything received for this market
    book_messages: int = 0
    trade_messages: int = 0
    events: int = 0          # canonical events made from them
    gaps: int = 0            # sequence numbers missing in the book stream
    trade_gaps: int = 0      # the same in the trade stream
    duplicates: int = 0      # messages that had already been received
    malformed: int = 0       # could not be read
    invalid: int = 0         # impossible price or size
    stale: int = 0           # stamped earlier than what was already applied
    unknown: int = 0         # names an order that the book does not hold
    late: int = 0            # had to be stamped later than the exchange did, because time had already moved on
    resyncs: int = 0         # book thrown away and built again
    snapshots: int = 0       # snapshots used
    snapshots_refused: int = 0  # snapshots that did not fit to the stream
    crossed: int = 0         # batches after which the best bid was above the best ask
    locked: int = 0          # batches after which they were equal
    confirmed: int = 0       # trades that the trade stream and the book stream both report
    unconfirmed: int = 0     # trades that only the trade stream reports

    def as_dict(self) -> dict:
        return asdict(self)


class Rate:
    """Counts per second over the last few seconds."""

    def __init__(self, window_s: float = 5.0):
        self.w, self.q, self.sum = int(window_s * SEC), deque(), 0

    def add(self, t: int, n: int = 1) -> None:
        self.q.append((t, n))
        self.sum += n
        self.per_s(t)

    def per_s(self, t: int) -> float:
        while self.q and self.q[0][0] < t - self.w:
            self.sum -= self.q.popleft()[1]
        return self.sum / (self.w / SEC)


class Stage:
    """Durations of one step of the processing chain, in ns. All of them are measured, none is assumed."""

    def __init__(self, n: int = 4096):
        self.v, self.n, self.total = np.zeros(n, np.int64), n, 0
        self.top: int | None = None

    def take_top(self) -> int | None:
        """The longest since the last question."""
        x, self.top = self.top, None
        return x

    def add(self, ns: int) -> None:
        if self.top is None or ns > self.top:
            self.top = ns
        self.v[self.total % self.n] = ns
        self.total += 1

    def summary(self) -> dict | None:
        k = min(self.total, self.n)
        if not k:
            return None
        v = self.v[:k]
        p = np.percentile(v, (50, 90, 99))
        return dict(n=self.total, p50=float(p[0]), p90=float(p[1]), p99=float(p[2]), max=float(v.max()), last=float(self.v[(self.total - 1) % self.n]))


class ClockEstimate:
    """How far the exchange's clock is ahead of ours, as an interval that must contain the answer.

    A message cannot arrive before it was sent:    offset >= exchange stamp - receive time
    A reply cannot be made before it was asked for: offset <= exchange stamp - request time
    The second rule needs a question that is answered with the present time. Book snapshots do not qualify: exchanges hand out
    copies that are up to a second old. Where no such question exists, there is no upper bound.
    The best single number assumes that the fastest message took half of the fastest round trip. That is an assumption, so it is
    reported as an estimate, next to the interval that does not need it.
    """

    def __init__(self) -> None:
        self.lo: deque[tuple[int, int]] = deque()  # (receive time, bound), decreasing: the front is the maximum of the last minutes
        self.hi: deque[tuple[int, int]] = deque()
        self.rtt_ns: int | None = None
        self.keep = 600 * SEC

    @staticmethod
    def _push(q: deque, t: int, v: int, better, keep: int) -> None:
        while q and not better(q[-1][1], v):
            q.pop()
        q.append((t, v))
        while q[0][0] < t - keep:
            q.popleft()

    def message(self, exchange_ns: int, recv_ns: int) -> None:
        self._push(self.lo, recv_ns, exchange_ns - recv_ns, lambda a, b: a > b, self.keep)

    def reply(self, exchange_ns: int, sent_ns: int, recv_ns: int) -> None:
        self._push(self.hi, recv_ns, exchange_ns - sent_ns, lambda a, b: a < b, self.keep)
        self.message(exchange_ns, recv_ns)

    def round_trip(self, ns: int) -> None:
        self.rtt_ns = ns if self.rtt_ns is None else min(ns, int(self.rtt_ns * 1.02) + 1)  # slowly forgets an old minimum

    @property
    def offset_ns(self) -> int | None:
        """Exchange clock minus local clock."""
        if not self.lo:
            return None
        lo = self.lo[0][1]
        if self.rtt_ns is not None:
            est = lo + self.rtt_ns // 2
        elif self.hi:
            est = (lo + self.hi[0][1]) // 2
        else:
            return None
        return min(est, self.hi[0][1]) if self.hi and self.hi[0][1] >= lo else est

    def as_dict(self) -> dict:
        lo, hi = self.lo[0][1] if self.lo else None, self.hi[0][1] if self.hi else None
        return dict(offset_ms=None if self.offset_ns is None else self.offset_ns / MS, lo_ms=None if lo is None else lo / MS, hi_ms=None if hi is None else hi / MS,
                    rtt_ms=None if self.rtt_ns is None else self.rtt_ns / MS)
