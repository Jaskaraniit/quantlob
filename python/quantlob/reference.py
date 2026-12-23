"""Pure-Python reference engine.

Written independently of the C++ code and for clarity, not speed: queues are plain
lists, queue position is recounted from scratch on every event, and time is handled
with a simple loop. The test suite requires the C++ engine to reproduce its books and
its fills exactly, on synthetic and on real data.

Scope: strict FIFO queue model, constant latency, fixed half-spread quoting, no impact.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

ADD, CANCEL, MODIFY, EXECUTE, TRADE, CLEAR = 1, 2, 3, 4, 5, 6
BID, ASK = 1, -1
F_BY_ID = 4


class RefBook:
    """price -> list of [order_id, qty] in time priority."""

    def __init__(self) -> None:
        self.levels: dict[int, dict[int, list[list]]] = {BID: {}, ASK: {}}
        self.where: dict[int, tuple[int, int]] = {}

    def best(self, side: int) -> int | None:
        lv = self.levels[side]
        return None if not lv else (max(lv) if side == BID else min(lv))

    def add(self, oid, side, px, qty, by_id=False) -> bool:
        if qty <= 0 or oid in self.where:
            return False
        q = self.levels[side].setdefault(px, [])
        at = len(q)
        if by_id:
            at = next((i for i, o in enumerate(q) if o[0] != "US" and o[0] > oid), len(q))
        q.insert(at, [oid, qty])
        self.where[oid] = (side, px)
        return True

    def reduce(self, oid, qty):
        if oid not in self.where:
            return None
        side, px = self.where[oid]
        q = self.levels[side][px]
        o = next(o for o in q if o[0] == oid)
        cut = o[1] if qty <= 0 else min(qty, o[1])
        o[1] -= cut
        if o[1] == 0:
            self.remove(oid)
        return side, px, cut

    def remove(self, oid) -> None:
        side, px = self.where.pop(oid)
        q = [o for o in self.levels[side][px] if o[0] != oid]
        if q:
            self.levels[side][px] = q
        else:
            del self.levels[side][px]

    def snapshot(self, side):
        return {px: [tuple(o) for o in q] for px, q in self.levels[side].items()}


@dataclass
class RefOrder:
    side: int
    px: int
    rem: int
    arrive: int
    ahead_ids: set = field(default_factory=set)  # orders that were in the queue before us


class RefSim:
    """Same rules as the C++ simulator, computed the slow and obvious way."""

    def __init__(self, tick, half_spread, qty, max_pos, t_start, t_end, feed, decision, entry):
        self.tick, self.half, self.qty, self.max_pos = tick, half_spread, qty, max_pos
        self.t_start, self.t_end = t_start, t_end
        self.feed, self.decision, self.entry = feed, decision, entry
        self.book = RefBook()
        self.live: list[RefOrder] = []  # at the exchange
        self.fills: list[tuple] = []  # ts, side, px, qty
        self.msgs: list[tuple] = []  # (arrival, kind, order)
        self.notes: list[tuple] = []  # (known at, kind, order, qty)
        self.known_pos = 0
        self.mine = {BID: None, ASK: None}
        self.known_rem: dict[int, int] = {}
        self.pending = {BID: {}, ASK: {}}  # cancels in flight: id(order) -> size

    # -- exchange side
    def _fill(self, o, q, ts):
        o.rem -= q
        self.fills.append((ts, o.side, o.px, q))
        self.notes.append((ts + self.feed, "fill", o, q))
        if o.rem == 0:
            self.live.remove(o)

    def _hit(self, ts, side, px, qty, inclusive):
        """Aggressive volume that got to `px` on `side`: orders priced better come first."""
        left = qty
        mine = sorted((o for o in self.live if o.side == side), key=lambda o: (-side * o.px, o.arrive))
        for o in mine:
            if (side * o.px > side * px or (inclusive and o.px == px)) and self.ahead(o) == 0:
                q = min(left, o.rem)
                if q > 0:
                    self._fill(o, q, ts)
                    left -= q
        return left

    def _event(self, e):
        ts, typ, oid, side, px, qty, flags = e
        b = self.book
        if typ == ADD:
            if not flags & 3:
                self._hit(ts, -side, px, qty, True)
            b.add(oid, side, px, qty, bool(flags & F_BY_ID))
            if flags & F_BY_ID and oid in b.where:  # an older order revealed late was ahead of us
                q = [o[0] for o in b.levels[side][px]]
                i = q.index(oid)
                for o in self.live:
                    if o.side == side and o.px == px and i > 0 and q[i - 1] in o.ahead_ids:
                        o.ahead_ids.add(oid)
                    elif o.side == side and o.px == px and i == 0 and len(q) > 1:
                        o.ahead_ids.add(oid)
        elif typ == CANCEL:
            b.reduce(oid, qty)
        elif typ == MODIFY:
            if oid in b.where:
                s0, p0 = b.where[oid]
                old = next(o[1] for o in b.levels[s0][p0] if o[0] == oid)
                if px == p0 and qty <= old:
                    b.reduce(oid, old - qty) if qty < old else None
                    if qty == 0 and oid in b.where:
                        b.remove(oid)
                else:
                    if not flags & 3:
                        self._hit(ts, -s0, px, qty, True)
                    b.remove(oid)
                    for o in self.live:
                        o.ahead_ids.discard(oid)
                    b.add(oid, s0, px, qty)
        elif typ == EXECUTE:
            known = oid in b.where
            if known:
                side, px = b.where[oid]
                _, _, qty = b.reduce(oid, qty)
            left = self._hit(ts, side, px, qty, False)
            if known:
                for o in [o for o in self.live if o.side == side and o.px == px]:
                    if oid not in o.ahead_ids and self.ahead(o) == 0:  # an order behind us traded and nobody is ahead
                        q = min(left, o.rem)
                        if q > 0:
                            self._fill(o, q, ts)
                            left -= q
        elif typ == TRADE:
            left = self._hit(ts, side, px, qty, False)
            for o in [o for o in self.live if o.side == side and o.px == px]:
                if self.ahead(o) == 0:
                    q = min(left, o.rem)
                    if q > 0:
                        self._fill(o, q, ts)
                        left -= q
        elif typ == CLEAR:
            self.book = RefBook()

    def ahead(self, o) -> int:
        return sum(q for oid, q in self.book.levels[o.side].get(o.px, []) if oid in o.ahead_ids)

    def _deliver(self, before):
        while self.msgs and self.msgs[0][0] < before:
            at, kind, o = self.msgs.pop(0)
            if kind == "new":
                opp = self.book.best(-o.side)
                own = [x.px for x in self.live if x.side == -o.side]
                own_best = (max(own) if -o.side == BID else min(own)) if own else None
                if any(p is not None and o.side * o.px >= o.side * p for p in (opp, own_best)):
                    self.notes.append((at + self.feed, "dead", o, 0))
                    continue
                o.arrive = at
                o.ahead_ids = {x[0] for x in self.book.levels[o.side].get(o.px, [])}
                self.live.append(o)
            elif o in self.live:
                self.live.remove(o)
                self.notes.append((at + self.feed, "dead", o, 0))

    # -- strategy side
    def _decide(self, ts):
        local = ts + self.feed
        while self.notes and self.notes[0][0] <= local:
            _, kind, o, q = self.notes.pop(0)
            if kind == "fill":
                self.known_pos += o.side * q
                self.known_rem[id(o)] -= q
                if id(o) in self.pending[o.side]:
                    self.pending[o.side][id(o)] -= q
                gone = self.known_rem[id(o)] == 0
            else:
                gone = True
                self.pending[o.side].pop(id(o), None)
            if gone and self.mine[o.side] is o:
                self.mine[o.side] = None
        bb, ba = self.book.best(BID), self.book.best(ASK)
        if bb is None or ba is None or bb >= ba:
            return
        arrive = local + self.decision + self.entry
        mid = (bb + ba) / 2 / self.tick
        eps = 1e-9
        bid = min(math.floor(mid - self.half + eps), ba // self.tick - 1)
        ask = max(math.ceil(mid + self.half - eps), bb // self.tick + 1)
        for side, px in ((BID, bid * self.tick), (ASK, ask * self.tick)):
            if ts >= self.t_end:
                px = None
            room = lambda: max(0, self.max_pos - side * self.known_pos - sum(self.pending[side].values()))  # noqa: E731
            want = min(self.qty, room()) if px is not None else 0
            cur = self.mine[side]
            if cur is not None and cur.px == px and want >= self.known_rem[id(cur)]:
                continue
            if cur is not None and cur.px == px and want > 0:
                raise NotImplementedError("reference engine does not shrink quotes; choose max_pos >= 2*qty multiples")
            if cur is not None:
                self.msgs.append((arrive, "cancel", cur))
                self.pending[side][id(cur)] = self.known_rem[id(cur)]
                self.mine[side] = None
                want = min(want, room())
            if want > 0:
                o = RefOrder(side, px, want, 0)
                self._keep = getattr(self, "_keep", []) + [o]  # keep ids unique
                self.known_rem[id(o)] = want
                self.mine[side] = o
                self.msgs.append((arrive, "new", o))

    def run(self, events) -> list[tuple]:
        rows = list(zip(*(events[c].tolist() for c in ("ts", "type", "id", "side", "price", "qty", "flags"))))
        i, n = 0, len(rows)
        while i < n:
            ts = rows[i][0]
            self._deliver(ts)
            while i < n and rows[i][0] == ts:
                self._event(rows[i])
                i += 1
            if ts >= self.t_start:
                self._decide(ts)
        return self.fills
