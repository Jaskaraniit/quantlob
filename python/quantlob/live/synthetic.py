"""A made-up exchange that speaks the wire formats of Bitstamp and Binance.US. For tests and the speed test, never for a screen.

Recordings of real exchanges are not part of this repository, because no written permission to pass them on was found. The live chain
still has to be tested on every computer, so `rows(venue)` makes 75 seconds of messages from a seed: orders with chained sequence numbers
or sizes per price every 100 ms, trades, and two full books per market that were taken from the same order book as the messages.

Prices and sizes are invented and mean nothing. The hub cannot open this exchange, so it can never be mistaken for a live market.
Only `random.Random.random` is used, whose numbers are the same on every platform and Python version.
"""
from __future__ import annotations

import json
import math
from bisect import bisect_left, insort
from functools import lru_cache
from random import Random

MS, SEC = 1_000_000, 1_000_000_000
T0 = 1_767_225_600 * SEC          # 1 January 2026, 00:00 UTC: a round number, to be seen at once
LENGTH_MS, QUIET_MS = 75_000, 3_600  # no trades before the first full book, as every trade must meet its order
BID, ASK = 0, 1
BOOKS = {"BTC": (2_000, 69_500), "ETH": (2_500, 70_000)}  # when a full book is asked for, ms


class Market:
    """Limit orders, cancels and market orders around a wandering value, matched by price and time. Prices in cents, sizes in 1e-8."""

    def __init__(self, seed: int, price: int, lot: int, rate: float, spread: int, depth: int, trades: float = 0.012):
        self.r, self.value, self.lot, self.rate, self.spread, self.trades = Random(seed).random, float(price), lot, rate, spread, trades
        self.at: list[dict[int, list]] = [{}, {}]      # side -> price -> [[id, size], ...], first in line first
        self.px: list[list[int]] = [[], []]            # side -> prices, ascending
        self.where: dict[int, tuple[int, int]] = {}    # id -> (side, price)
        self.near: list[int] = []                      # orders that come and go
        self.next = 1
        for side in (BID, ASK):
            for _ in range(depth):
                self.rest(side, self.price(side, 60 * spread), self.size())

    def wait(self, mean: float) -> float:
        return -mean * math.log(1.0 - self.r())

    def size(self) -> int:
        return self.lot // 10 * (1 + int(self.wait(8.0)))

    def price(self, side: int, mean: float) -> int:
        d = self.spread // 2 + int(self.wait(mean))
        return max(1, int(self.value) + (d if side == ASK else -d))

    def best(self, side: int) -> int:
        return self.px[side][-1 if side == BID else 0]

    def number(self) -> int:
        self.next += 1
        return self.next - 1

    def rest(self, side: int, px: int, qty: int, i: int = 0) -> int:
        i = i or self.number()
        if px not in self.at[side]:
            insort(self.px[side], px)
            self.at[side][px] = []
        self.at[side][px].append([i, qty])
        self.where[i] = (side, px)
        return i

    def drop(self, i: int) -> int:
        side, px = self.where.pop(i)
        line = self.at[side][px]
        k = next(k for k, o in enumerate(line) if o[0] == i)
        qty = line.pop(k)[1]
        if not line:
            del self.at[side][px], self.px[side][bisect_left(self.px[side], px)]
        return qty

    def take(self, side: int, qty: int, limit: int | None) -> list[tuple[int, int, int, int]]:
        """An aggressive order of `side`. Returns [(resting order, price, traded, left), ...]."""
        out, other = [], 1 - side
        while qty > 0 and self.px[other]:
            px = self.best(other)
            if limit is not None and (px > limit if side == BID else px < limit):
                break
            o = self.at[other][px][0]
            k = min(qty, o[1])
            qty -= k
            o[1] -= k
            out.append((o[0], px, k, o[1]))
            if not o[1]:
                self.drop(o[0])
        return out

    def step(self, trades: bool):
        """One thing happens: (kind, ...)."""
        u = self.r()
        if trades and u < self.trades:  # a market order for a little more than the first in line
            side = BID if self.r() < 0.5 else ASK
            line = self.at[1 - side][self.best(1 - side)]
            qty = max(1, int(line[0][1] * (0.2 + 1.6 * self.r())))
            return "take", side, qty, None
        if u < self.trades + 0.008 and self.near:  # an order shrinks and keeps its place
            i = self.near[int(self.r() * len(self.near))]
            if i in self.where:
                side, px = self.where[i]
                o = next(o for o in self.at[side][px] if o[0] == i)
                if o[1] > 10:
                    o[1] = o[1] * 3 // 4
                    return "shrink", i, side, px, o[1]
        if len(self.near) > 60 and u < 0.51:
            for _ in range(20):
                k = int(self.r() * len(self.near))
                self.near[k], self.near[-1] = self.near[-1], self.near[k]
                i = self.near.pop()
                if i in self.where:
                    side, px = self.where[i]
                    return "cancel", i, side, px, self.drop(i)
        side = BID if self.r() < 0.5 else ASK
        px, qty = self.price(side, 2.0 * self.spread), self.size()
        other = self.best(1 - side)
        if px >= other if side == BID else px <= other:
            if trades and self.r() < 0.35:
                return "take", side, qty, px
            px = other - 1 if side == BID else other + 1
        i = self.rest(side, px, qty)
        self.near.append(i)
        return "add", i, side, px, qty

    def moments(self):
        """When something happens, in ms, and whether trades may. No two things share a millisecond."""
        t = 0
        while True:
            dt = 1 + int(self.wait(1000 / self.rate))
            t += dt
            if t >= LENGTH_MS - 200:
                return
            self.value += self.spread * 0.6 * math.sqrt(dt / 1000) * (self.r() + self.r() + self.r() + self.r() - 2)
            yield t, QUIET_MS < t < LENGTH_MS - 1500

    def book(self) -> tuple[list, list]:
        return tuple([(px, i, q) for px in (reversed(self.px[s]) if s == BID else self.px[s]) for i, q in self.at[s][px]] for s in (BID, ASK))


def _qty(q: int) -> str:
    return f"{q // 10**8}.{q % 10**8:08d}"


def _px(p: int, digits: int = 2) -> str:
    return f"{p // 100}.{p % 100:02d}" + "0" * (digits - 2)


def _say(x) -> str:
    return json.dumps(x, separators=(",", ":"))


def _bitstamp(coin: str, m: Market, first: int) -> list[tuple]:
    """(ms, kind, symbol, asked ms, text): orders one by one. Each message names the one before it."""
    native, symbol, out, seq, trade = f"{coin.lower()}usd", f"{coin}USD", [], 0, 0
    asks = list(BOOKS[coin])

    def order(t: int, event: str, i: int, side: int, px: int, qty: int, traded: int, first_qty: int) -> None:
        nonlocal seq
        seq += 1
        d = dict(id=first + i, id_str=str(first + i), order_type=side, datetime=str((T0 // MS + t) // 1000), microtimestamp=str((T0 // MS + t) * 1000), amount=qty / 1e8, amount_str=_qty(qty), amount_traded=_qty(traded) if traded else "0",
                 amount_at_create=_qty(first_qty), price=px / 100, price_str=_px(px))
        out.append((t, "WS", "", 0, _say(dict(data=d, channel=f"live_orders_{native}", event=event, event_id=f"{coin}-{seq:010d}", pre_event_id=f"{coin}-{seq - 1:010d}" if seq > 1 else ""))))

    for t, trades in m.moments():
        if asks and t > asks[0]:  # a full book: everything up to now, stamped between two messages
            us, bids, offers = (T0 // MS + t) * 1000 - 500, *([[_px(p), _qty(q), str(first + i)] for p, i, q in s] for s in m.book())
            out.append((t - 0.5, "REST", symbol, asks.pop(0), _say(dict(timestamp=str(us // 10**6), microtimestamp=str(us), bids=bids, asks=offers))))
        kind, *x = m.step(trades)
        if kind != "take":
            i, side, px, qty = x
            order(t, dict(add="order_created", cancel="order_deleted", shrink="order_changed")[kind], i, side, px, qty, 0, qty)
            continue
        side, qty, limit = x
        me, px, left = m.number(), limit or m.best(1 - side) + (500 if side == BID else -500), qty
        order(t, "order_created", me, side, px, qty, 0, qty)
        for i, at, k, rest in m.take(side, qty, px):
            left, trade = left - k, trade + 1
            buy, sell = (me, i) if side == BID else (i, me)
            order(t, "order_changed" if rest else "order_deleted", i, 1 - side, at, rest, k, rest + k)
            d = dict(id=trade, timestamp=str((T0 // MS + t) // 1000), amount=k / 1e8, amount_str=_qty(k), price=at / 100, price_str=_px(at), type=side, microtimestamp=str((T0 // MS + t) * 1000), buy_order_id=first + buy, sell_order_id=first + sell)
            out.append((t, "WS", "", 0, _say(dict(data=d, channel=f"live_trades_{native}", event="trade"))))
            order(t, "order_changed" if left else "order_deleted", me, side, at, left, k, qty)
        if left:  # the rest of a limit order stays in the book, that of a market order does not
            if limit:
                m.near.append(m.rest(side, limit, left, me))
            else:
                order(t, "order_deleted", me, side, px, left, 0, qty)
    return out


def _binance(coin: str, m: Market, first: int) -> list[tuple]:
    """(ms, kind, symbol, asked ms, text): new sizes per price every 100 ms, and trades."""
    symbol, out, u, trade = f"{coin}USDT", [], first, first // 7
    asks, change, end = list(BOOKS[coin]), {}, 100
    total = lambda s, px: sum(q for _, q in m.at[s].get(px, ()))  # noqa: E731

    def bundle() -> None:
        nonlocal u, change
        if change:
            U, u = u + 1, u + len(change)
            side = lambda s: [[_px(p, 8), _qty(total(s, p))] for x, p in sorted(change) if x == s]  # noqa: E731
            out.append((end, "WS", "", 0, _say(dict(stream=f"{symbol.lower()}@depth@100ms", data=dict(e="depthUpdate", E=T0 // MS + end, s=symbol, U=U, u=u, b=side(BID), a=side(ASK))))))
            change = {}
        if asks and end >= asks[0]:
            levels = lambda s: [[_px(p, 8), _qty(total(s, p))] for p in (reversed(m.px[s]) if s == BID else m.px[s])]  # noqa: E731
            out.append((end + 0.5, "REST", symbol, asks.pop(0), _say(dict(lastUpdateId=u, bids=levels(BID), asks=levels(ASK)))))

    for t, trades in m.moments():
        while t > end:
            bundle()
            end += 100
        kind, *x = m.step(trades)
        if kind != "take":
            change[x[1], x[2]] = True
            continue
        side, qty, limit = x
        left = qty
        for _, px, k, _ in m.take(side, qty, limit):
            left, trade = left - k, trade + 1
            change[1 - side, px] = True
            out.append((t, "WS", "", 0, _say(dict(stream=f"{symbol.lower()}@trade", data=dict(e="trade", E=T0 // MS + t, s=symbol, t=trade, p=_px(px, 8), q=_qty(k), T=T0 // MS + t, m=side == ASK, M=True)))))
        if left and limit:
            m.near.append(m.rest(side, limit, left))
            change[side, limit] = True
    bundle()
    return out


@lru_cache(maxsize=2)
def rows(venue: str) -> list[list]:
    """[receive time ns, "WS" | "REST", symbol or "", request time ns, text], in the order of arrival, as the recorder stores them."""
    if venue == "bitstamp":
        parts = [_bitstamp("BTC", Market(33, 5_000_000, 2_000_000, 280, 150, 900, 0.002), 7_000_000_000), _bitstamp("ETH", Market(12, 200_000, 50_000_000, 90, 12, 800), 7_500_000_000)]
        out = [[T0, "WS", "", 0, _say(dict(event="bts:subscription_succeeded", channel=f"{c}_{n}usd", data={}))] for n in ("btc", "eth") for c in ("live_orders", "live_trades")]
    elif venue == "binance":
        parts, out = [_binance("BTC", Market(21, 5_000_000, 2_000_000, 60, 400, 700), 1_000_000), _binance("ETH", Market(22, 200_000, 50_000_000, 45, 30, 700), 2_000_000)], []
    else:
        raise KeyError(f"no synthetic messages for {venue}")
    r, last = Random(5).random, T0
    for t, kind, symbol, asked, text in sorted((x for p in parts for x in p), key=lambda x: x[0]):
        last = max(last + 1000, T0 + int(t * MS) + 60 * MS + int(r() * 6 * MS))
        out.append([last if kind == "WS" else last + 1, kind, symbol, T0 + asked * MS if kind == "REST" else 0, text])
    return out


__all__ = ["rows", "Market"]
