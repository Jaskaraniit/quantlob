"""From an exchange's messages to canonical events, with the sequence checked at every step.

A normalizer is a pure function of what it is told: messages with their receive stamps, snapshots, openings and closings of the
connection. It never looks at a clock. So a recorded session gives exactly the same tape again, which `sessions.compare` checks.

Its book state is one of
    WAITING   messages are buffered until a snapshot fits to them
    SYNCED    the book is right, as far as the exchange tells
    RESYNC    something was lost or could not be read: no events leave until a new snapshot fits
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from ..data.dataset import ADD, ASK, BID, CANCEL, CLEAR, EVENT_DTYPE, EXECUTE, F_SNAPSHOT, MODIFY, TRADE
from .quality import MS, SEC, Quality

WAITING, SYNCED, RESYNC = "WAITING", "SYNCED", "RESYNC"
WAIT_MAX = 400_000  # messages kept while waiting for a snapshot


@dataclass(frozen=True)
class LiveInstrument:
    venue: str          # adapter that serves it, for example "bitstamp"
    symbol: str         # as people write it: BTCUSD
    native: str         # as the exchange writes it: btcusd
    base: str
    quote: str
    level: str          # "L3": every order is visible. "L2": only the size per price
    tick: int = 1       # smallest price step in price units
    price_scale: float = 100.0
    qty_scale: float = 1e8

    @property
    def key(self) -> str:
        return f"{self.venue}:{self.symbol}"


class Normalizer:
    HOLD_NS = 0  # longest time a message waits for others with which it belongs together

    def __init__(self, ins: LiveInstrument):
        self.ins, self.q = ins, Quality()
        self.state, self.reason = WAITING, "no connection yet"
        self.wants_snapshot = False
        self.last_ts = 0    # stamp of the last canonical batch
        self.floor = 0      # events may not be stamped at or before this moment: it is already over for the simulator
        self.sequence = ""  # last sequence number, as the exchange writes it
        self.synced_at = 0  # receive time of the snapshot in use
        self.out: list[tuple] = []  # (ts, id, price, qty, type, side, flags, receive time)
        self.began = False

    # -------------------------------------------------------------- inputs
    def opened(self, recv: int) -> None:
        self.flush(recv)
        self._reset(WAITING, "waiting for a snapshot")

    def closed(self, recv: int, reason: str) -> None:
        self.flush(recv, True)
        self._reset(RESYNC, f"disconnected: {reason}")
        self.wants_snapshot = False

    def invalidate(self, recv: int, reason: str) -> None:
        """The book can no longer be trusted. Everything received from now on is buffered until a snapshot fits."""
        self.flush(recv, True)
        self._lost(reason)

    def message(self, recv: int, m) -> None:
        raise NotImplementedError

    def snapshot(self, sent: int, recv: int, js: dict) -> bool:
        raise NotImplementedError

    def flush(self, t: int, force: bool = False) -> None:
        """Let go of messages that have waited long enough at time `t`. Has to happen before a later message is looked at."""

    def advance(self, ts: int) -> None:
        """The simulator moves its clock to `ts` without waiting for events."""
        self.floor = max(self.floor, ts)

    def malformed(self, recv: int) -> None:
        """A message that could not be read may have been a change of the book."""
        self.flush(recv)
        self.q.messages += 1
        self.q.malformed += 1
        if self.state == SYNCED:
            self.invalidate(recv, "a message could not be read")

    # ------------------------------------------------------------- outputs
    def take(self) -> tuple[np.ndarray, np.ndarray]:
        """(events, receive times) made since the last call. Batches are always complete."""
        rows, self.out = self.out, []
        ev = np.zeros(len(rows), EVENT_DTYPE)
        if not rows:
            return ev, np.zeros(0, np.int64)
        ts, oid, px, qty, typ, side, flags, recv = zip(*rows)
        ev["ts"], ev["id"], ev["price"], ev["qty"], ev["type"], ev["side"], ev["flags"] = ts, oid, px, qty, typ, side, flags
        self.q.events += len(rows)
        return ev, np.array(recv, np.int64)

    # --------------------------------------------------------------- state
    def begin(self) -> dict:
        """State at a cut, to go on from in `restore`. Everything received so far has to be flushed first."""
        return dict(state=self.state, reason=self.reason, last_ts=self.last_ts, floor=self.floor, sequence=self.sequence, wants=self.wants_snapshot, began=self.began)

    def restore(self, s: dict, opening: np.ndarray) -> None:
        """Go on from a cut. `opening`: the resting orders at that moment, as events, each price in queue order."""
        self.state, self.reason, self.last_ts, self.floor, self.sequence, self.wants_snapshot, self.began = s["state"], s["reason"], s["last_ts"], s["floor"], s["sequence"], s["wants"], s["began"]

    def _reset(self, state: str, reason: str) -> None:
        self.state, self.reason, self.wants_snapshot, self.sequence = state, reason, True, ""

    def _lost(self, reason: str) -> None:
        if self.state == SYNCED:
            self.q.resyncs += 1
        self._reset(RESYNC, reason)

    def _stamp(self, ts: int) -> int:
        """Batches leave in strictly increasing time."""
        least = max(self.last_ts, self.floor) + 1
        if ts < least:
            if self.began:
                self.q.late += 1
            ts = least
        self.last_ts = ts
        return ts


# ===================================================================== order by order
class BitstampOrders(Normalizer):
    """Bitstamp `live_orders`: every order with its number, plus `live_trades`.

    Sequence: each message names the one before it (`pre_event_id`), so a missing message is certain, not guessed.
    An aggressive order appears as created and traded within one microsecond stamp. It never rested, so the book does not see it;
    only an unfilled remainder does.
    """
    HOLD_NS = 50 * MS  # messages with one stamp arrive together; a group is closed by the next stamp or, in a quiet market, by this
    KIND = {"order_created": "C", "order_changed": "H", "order_deleted": "D"}

    def __init__(self, ins: LiveInstrument):
        super().__init__(ins)
        self.alive: dict[int, list] = {}  # id -> [side, price, qty]
        self.wait: deque = deque(maxlen=WAIT_MAX)
        self.group: list = []
        self.group_recv = 0
        self.last_us = self.base_us = 0
        self.seen_exec: dict = {}
        self.seen_trade: dict = {}

    def _reset(self, state, reason):
        super()._reset(state, reason)
        self.wait.clear()
        self.group = []
        self.seen_exec.clear()
        self.seen_trade.clear()

    def restore(self, s, opening):
        super().restore(s, opening)
        self.last_us, self.base_us = s["last_us"], s["base_us"]
        self.alive = {int(e["id"]): [int(e["side"]), int(e["price"]), int(e["qty"])] for e in opening}

    def begin(self):
        return super().begin() | dict(last_us=self.last_us, base_us=self.base_us)

    def message(self, recv: int, m: dict) -> None:
        self.flush(recv)
        self.q.messages += 1
        kind = self.KIND.get(m.get("event"))
        try:
            d = m["data"]
            if kind is None:
                if m["event"] == "trade":
                    self.q.trade_messages += 1
                    sell = int(d["type"]) == 1
                    self._confirm(self.seen_trade, self.seen_exec, (int(d["buy_order_id"] if sell else d["sell_order_id"]), int(d["microtimestamp"])))
                return
            seq, before = m.get("event_id") or "", m.get("pre_event_id") or ""
            row = (int(d["microtimestamp"]), kind, int(d["id"]), BID if int(d["order_type"]) == 0 else ASK, round(float(d["price_str"]) * self.ins.price_scale),
                   round(float(d["amount_str"]) * self.ins.qty_scale), round(float(d.get("amount_traded") or 0) * self.ins.qty_scale), recv)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            self.q.malformed += 1
            if self.state == SYNCED:
                self.invalidate(recv, "a message could not be read")
            return
        self.q.book_messages += 1
        if self.sequence and seq:
            if seq <= self.sequence:
                self.q.duplicates += 1
                return
            if before != self.sequence:
                self.q.gaps += 1
                self.flush(recv, True)
                self._lost("sequence gap")
        self.sequence = seq
        if self.state != SYNCED:
            self.wait.append(row)
            return
        if row[0] <= self.base_us:  # the snapshot overtook this message and already contains what it says
            if kind == "D" and row[2] in self.alive:  # except for a deletion in the same millisecond, see `snapshot`
                self.flush(recv, True)
                side, px, _ = self.alive.pop(row[2])
                self.out.append((self._stamp(row[0] * 1000), row[2], px, 0, CANCEL, side, 0, recv))
            return
        self._push(row)

    def _push(self, row: tuple) -> None:
        if row[0] < self.last_us:
            self.q.stale += 1
        if self.group and row[0] != self.group[0][0]:
            self._close()
        if not self.group:
            self.group_recv = row[7]
        self.group.append(row)
        self.last_us = max(self.last_us, row[0])

    def flush(self, t: int, force: bool = False) -> None:
        if self.group and (force or t >= self.group_recv + self.HOLD_NS):
            self._close()

    def _close(self) -> None:
        """All messages with one stamp become one batch."""
        rows, self.group = self.group, []
        us, recv = rows[0][0], rows[0][7]
        made = {r[2] for r in rows if r[1] == "C"}
        takers = {r[2] for r in rows if r[1] != "C" and r[6] > 0 and r[2] in made}
        ts, n, out, alive = 0, len(self.out), self.out, self.alive

        def put(typ, oid, side, px, qty):
            nonlocal ts
            ts = ts or self._stamp(us * 1000)
            out.append((ts, oid, px, qty, typ, side, 0, recv))

        last = {}
        for i, r in enumerate(rows):
            if r[2] in takers:
                last[r[2]] = i
        limit = {}
        for i, (_, kind, oid, side, px, qty, traded, _) in enumerate(rows):
            if oid in takers:
                if kind == "C":
                    limit[oid] = px
                if last[oid] == i and kind != "D" and qty > 0:  # what is left of an aggressive order rests at its limit price
                    put(ADD, oid, side, limit[oid], qty)
                    alive[oid] = [side, limit[oid], qty]
                continue
            if px <= 0 or qty < 0 or traded < 0:
                self.q.invalid += 1
                continue
            old = alive.get(oid)
            if kind == "C":
                if old is not None or qty == 0:
                    self.q.invalid += 1
                    continue
                put(ADD, oid, side, px, qty)
                alive[oid] = [side, px, qty]
            elif old is None:
                self.q.unknown += 1
            elif traded > 0:
                put(EXECUTE, oid, old[0], old[1], min(traded, old[2]))
                self._confirm(self.seen_exec, self.seen_trade, (oid, us))
                old[2] -= traded
                if kind == "D":
                    if old[2] > 0:
                        put(CANCEL, oid, old[0], old[1], 0)
                    del alive[oid]
                elif old[2] <= 0:
                    del alive[oid]
            elif kind == "H":
                put(MODIFY, oid, old[0], px, qty)
                if qty > 0:
                    old[1], old[2] = px, qty
                else:
                    del alive[oid]
            else:
                put(CANCEL, oid, old[0], old[1], 0)
                del alive[oid]
        self.began |= len(out) > n

    def _confirm(self, mine: dict, theirs: dict, key: tuple) -> None:
        """Every trade is reported twice, by the trade stream and by the order that was hit."""
        if self.state != SYNCED:
            return
        if theirs.pop(key, None):
            self.q.confirmed += 1
            return
        mine[key] = True
        for d in (self.seen_trade, self.seen_exec):
            while d and next(iter(d))[1] < key[1] - 5_000_000:
                d.pop(next(iter(d)))
                self.q.unconfirmed += d is self.seen_trade

    def snapshot(self, sent: int, recv: int, js: dict) -> bool:
        """Start from a full list of orders. Messages from before it prove that nothing between it and the stream is missing."""
        self.flush(recv)
        base = int(js["microtimestamp"])
        if self.state == SYNCED or not self.wait or self.wait[0][0] > base:
            self.q.snapshots_refused += self.state != SYNCED
            return False
        rows, self.wait = list(self.wait), deque(maxlen=WAIT_MAX)
        # stamps of the stream are whole milliseconds, those of snapshots are not: an order whose deletion carries an earlier stamp is gone
        gone = {r[2] for r in rows if r[1] == "D" and r[0] <= base}
        ts = self._stamp(base * 1000)
        if self.began:
            self.out.append((ts, 0, 0, 0, CLEAR, BID, F_SNAPSHOT, recv))
        self.alive = {}
        for side, k in ((BID, "bids"), (ASK, "asks")):
            for px, qty, oid in js[k]:
                oid, p, z = int(oid), round(float(px) * self.ins.price_scale), round(float(qty) * self.ins.qty_scale)
                if oid not in gone and z > 0:
                    self.alive[oid] = [side, p, z]
                    self.out.append((ts, oid, p, z, ADD, side, F_SNAPSHOT, recv))
        self.began = True
        self.state, self.reason, self.wants_snapshot, self.synced_at, self.last_us = SYNCED, "", False, recv, base
        self.base_us = base
        self.q.snapshots += 1
        for r in rows:
            if r[0] > base:
                self._push(r)
        return True


# ===================================================================== price levels only
class BinanceDepth(Normalizer):
    """Binance diff-depth plus trades. Only the size per price is public, so queues are not: each price is kept as a chain of
    anonymous pieces. New size joins at the back, trades eat from the front, and what else disappears is taken from the back.
    Models that need to know WHO left (fifo) must not be used on this tape; those that read sizes can.

    Book sequence: an update covers the numbers U..u and has to continue at the last u + 1. Synchronization is the procedure from
    Binance's documentation: buffer the stream, take a snapshot, drop updates with u <= lastUpdateId, and the first one left
    has to contain lastUpdateId + 1.
    """
    HOLD_NS = 60 * MS  # book and trades come in two streams; this is how long one waits for the other

    def __init__(self, ins: LiveInstrument):
        super().__init__(ins)
        self.levels: dict[int, dict[int, list]] = {BID: {}, ASK: {}}  # side -> price -> [[id, qty], ...], first in line first
        self.wait: deque = deque(maxlen=WAIT_MAX)
        self.items: list = []  # (time ms, 0 trade | 1 depth, number, receive time, message)
        self.last_u = self.last_t = self.last_ms = 0
        self.next_id = 1
        self.recent: deque = deque(maxlen=200)  # (u, canonical time, prices touched) of the last updates, for audits
        self.known = (0, 1 << 62)  # prices the last snapshot spoke about
        self.held: dict | None = None  # a snapshot newer than the stream: it fits as soon as the stream has caught up

    def _reset(self, state, reason):
        super()._reset(state, reason)
        self.wait.clear()
        self.items = []
        self.held = None
        self.last_u = self.last_t = 0

    def begin(self):
        return super().begin() | dict(last_u=self.last_u, last_t=self.last_t, next_id=self.next_id, last_ms=self.last_ms)

    def restore(self, s, opening):
        super().restore(s, opening)
        self.last_u, self.last_t, self.next_id, self.last_ms = s["last_u"], s["last_t"], s["next_id"], s["last_ms"]
        self.levels = {BID: {}, ASK: {}}
        for e in opening:
            self.levels[int(e["side"])].setdefault(int(e["price"]), []).append([int(e["id"]), int(e["qty"])])

    def message(self, recv: int, m: dict) -> None:
        self.flush(recv)
        self.q.messages += 1
        try:
            kind = m["e"]
            if kind == "depthUpdate":
                U, u, t = int(m["U"]), int(m["u"]), int(m["E"])
                p, z = self.ins.price_scale, self.ins.qty_scale
                body = [[(round(float(a) * p), round(float(b) * z)) for a, b in m[k]] for k in ("b", "a")]
            elif kind == "trade":
                U = u = int(m["t"])
                t = int(m["T"])
                body = (BID if m["m"] else ASK, round(float(m["p"]) * self.ins.price_scale), round(float(m["q"]) * self.ins.qty_scale))
            else:
                return
        except (KeyError, TypeError, ValueError, OverflowError):
            self.q.malformed += 1
            if self.state == SYNCED:
                self.invalidate(recv, "a message could not be read")
            return
        if kind == "trade":
            self.q.trade_messages += 1
            if self.last_t:
                if u <= self.last_t:
                    self.q.duplicates += 1
                    return
                self.q.trade_gaps += u - self.last_t - 1
            self.last_t = u
            item = (t, 0, u, recv, body)
        else:
            self.q.book_messages += 1
            if self.last_u:
                if u <= self.last_u:
                    self.q.duplicates += 1
                    return
                if U != self.last_u + 1:
                    self.q.gaps += 1
                    keep = self.last_t
                    self.flush(recv, True)
                    self._lost("sequence gap")
                    self.last_t = keep
            self.last_u, self.sequence = u, str(u)
            item = (t, 1, u, recv, body, U)
        if self.state != SYNCED:
            self.wait.append(item)
            if self.held is not None and item[1] == 1 and u >= int(self.held["lastUpdateId"]):
                self.snapshot(recv, recv, self.held)
            return
        self.items.append(item)

    def flush(self, t: int, force: bool = False) -> None:
        if not self.items or not (force or self.items[0][3] + self.HOLD_NS <= t):
            return
        due = self.items if force else [x for x in self.items if x[3] + self.HOLD_NS <= t]
        limit = max(x[0] for x in due)
        go = sorted((x for x in self.items if x[0] <= limit), key=lambda x: x[:3])
        self.items = [x for x in self.items if x[0] > limit]
        i = 0
        while i < len(go):
            j = i
            while j < len(go) and go[j][:2] == go[i][:2]:  # trades with one stamp are one aggressive order
                j += 1
            if go[i][0] < self.last_ms:
                self.q.stale += j - i
            self.last_ms = max(self.last_ms, go[i][0])
            self._trades(go[i:j]) if go[i][1] == 0 else self._depth(go[i:j])
            i = j

    def _trades(self, xs: list) -> None:
        good = [x for x in xs if x[4][1] > 0 and x[4][2] > 0]
        self.q.invalid += len(xs) - len(good)
        if not good:
            return
        ts = self._stamp(xs[0][0] * MS)
        for _, _, _, recv, (side, px, qty) in good:
            chain = self.levels[side].get(px, [])
            while qty > 0 and chain:
                oid, z = chain[0]
                k = min(z, qty)
                self.out.append((ts, oid, px, k, EXECUTE, side, 0, recv))
                qty -= k
                if k == z:
                    chain.pop(0)
                else:
                    chain[0][1] -= k
                self.q.confirmed += qty == 0
            if px in self.levels[side] and not chain:
                del self.levels[side][px]
            if qty > 0:  # more traded than was shown: hidden size, or size that the next update would have shown
                self.out.append((ts, 0, px, qty, TRADE, side, 0, recv))
                self.q.unconfirmed += 1

    def _depth(self, xs: list) -> None:
        for x in xs:
            t, _, u, recv, body = x[:5]
            less, more = [], []
            for side, rows in zip((BID, ASK), body):
                for px, qty in rows:
                    if px <= 0 or qty < 0:
                        self.q.invalid += 1
                        continue
                    have = sum(z for _, z in self.levels[side].get(px, ()))
                    if qty != have:
                        (more if qty > have else less).append((side, px, abs(qty - have)))
            ts = 0
            if less or more:
                ts = self._stamp(t * MS + MS // 2)  # the update describes the book after everything in this millisecond
            for side, px, d in less:
                chain = self.levels[side][px]
                while d > 0:
                    oid, z = chain[-1]
                    k = min(z, d)
                    self.out.append((ts, oid, px, 0 if k == z else k, CANCEL, side, 0, recv))
                    d -= k
                    if k == z:
                        chain.pop()
                    else:
                        chain[-1][1] -= k
                if not chain:
                    del self.levels[side][px]
            for side, px, d in more:
                self.levels[side].setdefault(px, []).append([self.next_id, d])
                self.out.append((ts, self.next_id, px, d, ADD, side, 0, recv))
                self.next_id += 1
            self.recent.append((u, ts or self.last_ts, {(s, p) for s, p, _ in less + more}))
            self.began |= ts > 0

    def snapshot(self, sent: int, recv: int, js: dict) -> bool:
        self.flush(recv)
        if self.state == SYNCED:
            return False
        L = int(js["lastUpdateId"])
        depth = [x for x in self.wait if x[1] == 1]
        rest = [x for x in depth if x[2] > L]
        old = [x for x in depth if x[2] <= L]
        if not depth or depth[-1][2] < L:
            self.held, self.wants_snapshot, self.reason = js, False, "the snapshot is ahead of the stream"
            return False
        self.held = None
        if rest and rest[0][5] > L + 1:  # updates between the snapshot and the stream are missing
            self.q.snapshots_refused += 1
            self.wants_snapshot = True
            return False
        base = old[-1][0] if old else rest[0][0] - 1
        ts = self._stamp(base * MS + MS // 2)
        if self.began:
            self.out.append((ts, 0, 0, 0, CLEAR, BID, F_SNAPSHOT, recv))
        self.levels = {BID: {}, ASK: {}}
        # A snapshot ends after so many prices. What rests beyond them stays unknown until it changes.
        end = [round(float(js[k][-1][0]) * self.ins.price_scale) if len(js[k]) >= 1000 else None for k in ("bids", "asks")]
        self.known = (end[0] or 0, end[1] or 1 << 62)
        for side, k in ((BID, "bids"), (ASK, "asks")):
            for px, qty in js[k]:
                p, z = round(float(px) * self.ins.price_scale), round(float(qty) * self.ins.qty_scale)
                if z > 0:
                    self.levels[side][p] = [[self.next_id, z]]
                    self.out.append((ts, self.next_id, p, z, ADD, side, F_SNAPSHOT, recv))
                    self.next_id += 1
        self.began = True
        self.items = [x for x in self.wait if (x[1] == 1 and x[2] > L) or (x[1] == 0 and x[0] > base)]
        self.wait.clear()
        self.state, self.reason, self.wants_snapshot, self.synced_at, self.last_ms = SYNCED, "", False, recv, base
        self.q.snapshots += 1
        self.flush(recv)
        return True


def seconds(ns: int) -> float:
    return ns / SEC
