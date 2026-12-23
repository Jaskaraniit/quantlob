"""One live market: messages in, book, analytics, paper accounts, recording and an update for the screen out.

Everything happens in the order of arrival, in one thread, and every step is timed. The lock only protects readers (the web
server) from seeing a half-finished update.
"""
from __future__ import annotations

import copy
import json
import threading
import time
from collections import deque

import numpy as np

from .. import _core
from ..data.dataset import EVENT_DTYPE, EXECUTE, SEC, TRADE, Instrument
from .flow import WINDOWS_S, Flow
from .monitor import HEALTH, Monitor
from .normalize import SYNCED, LiveInstrument, Normalizer
from .paper import WARMUP_S, NotReady, PaperAccount, warm_window
from .quality import MS, ClockEstimate, Rate, Stage, now
from .recorder import HOME, Recorder

FEATURES = dict(windows=[10, 50, 100, 500])
KEEP_S = 1200          # events kept in memory: enough for the longest chart and for the warm-up of a new strategy
STAGES = ("feed", "decode", "queue", "group", "normalize", "book", "analytics", "strategy", "pnl", "record", "total")
SAMPLE = ("buy", "sell", "n_buy", "n_sell", "n_add", "n_cancel", "q_add", "q_cancel")


class Tail:
    """An array that grows at the end and is cut at the front."""

    def __init__(self, dtype, n: int = 1 << 16):
        self.a, self.i, self.j = np.zeros(n, dtype), 0, 0

    def add(self, x: np.ndarray) -> None:
        k = len(x)
        if self.j + k > len(self.a):
            live = self.a[self.i:self.j]
            size = max(len(self.a), 2 * (len(live) + k))
            b = np.zeros(size, self.a.dtype)
            b[:len(live)] = live
            self.a, self.i, self.j = b, 0, len(live)
        self.a[self.j:self.j + k] = x
        self.j += k

    @property
    def view(self) -> np.ndarray:
        return self.a[self.i:self.j]

    def drop(self, k: int) -> None:
        self.i += k


LOG = np.dtype([("ts", "<i8"), ("price", "<i8"), ("qty", "<i8"), ("order", "<u4"), ("kind", "u1")])
LOG_KEEP = 200_000  # events a browser can be behind before it has to start with a new picture


class LiveMarket:
    def __init__(self, ins: LiveInstrument, norm: Normalizer, *, stale_s: float = 5.0, clock=now, keep_s: float = KEEP_S):
        self.ins, self.norm, self.clock, self.stale_s, self.keep_s = ins, norm, clock, stale_s, keep_s
        self.instrument = Instrument(ins.symbol, ins.tick, ins.price_scale, ins.qty_scale, 1, ins.quote, "coins")
        self.lock = threading.RLock()
        self.core = _core.LiveMarket(FEATURES, ins.tick)
        self.flow = Flow(ins.qty_scale)
        self.clocks = ClockEstimate()
        self.stage = {k: Stage() for k in STAGES}
        self.rates = dict(messages=Rate(), book=Rate(), trades=Rate(), events=Rate())
        self.connected = False
        self.stale = False
        self.last_recv = self.last_exch = 0
        self.first_ts = 0            # first canonical event of this session
        self.t0 = 0                  # zero of all relative times, a whole second
        self.tape = Tail(EVENT_DTYPE)
        self.tape_from = 0           # first moment covered by `tape`
        self.touch: deque = deque(maxlen=20_000)
        self.sample_ts: list[int] = []
        self.sample: dict[str, list] = {k: [] for k in ("px", "sz", "x")}
        self.per_s = np.zeros((4096, len(SAMPLE)))
        self.trade_sizes: deque = deque(maxlen=5000)
        self.accounts: dict[str, PaperAccount] = {}
        self.finished: list[PaperAccount] = []
        self.resume_after = False    # start strategies again by themselves after the feed has recovered
        self.recorder: Recorder | None = None
        self.shadow: _core.LiveMarket | None = None  # features that know nothing from before the recorded tape, see `_begin_recording`
        self.shadow_rows: list = []
        self.record_wanted = False
        self.log, self.log_from = Tail(LOG), 0  # the last events for the browsers, and the number of the first one kept
        self.count = 0               # canonical events so far
        self.version = 0
        self.incidents: deque = deque(maxlen=500)
        self.audits: list[dict] = []
        self.on_feed_lost: list = []
        self._healthy = False
        self.monitor = Monitor(self)

    # -------------------------------------------------------------- status
    @property
    def book_status(self) -> str:
        return "NO CONNECTION" if not self.connected else self.norm.state if self.norm.state == SYNCED else "RESYNC REQUIRED" if self.norm.state == "RESYNC" else "WAITING FOR SNAPSHOT"

    @property
    def healthy(self) -> bool:
        """May a strategy act on this book?"""
        return self.connected and self.norm.state == SYNCED and not self.stale

    def _note(self, what: str, detail: str = "") -> None:
        self.incidents.append(dict(at=self.clock(), what=what, detail=detail))

    def _check(self, t: int) -> None:
        """Notice when the feed becomes good or bad. Everything received up to `t` has been processed."""
        h = self.healthy
        if h == self._healthy:
            return
        self._healthy = h
        if h:
            self._note("feed healthy", "book synchronized")
            if self.record_wanted and self.recorder is None:
                self._begin_recording()
            if self.resume_after:
                for a in self.accounts.values():
                    if a.status == "STOPPED" and a.by == "feed":
                        a.resume(self.now_ts())
                self._settle(t)
        else:
            why = "connection lost" if not self.connected else "STALE MARKET DATA" if self.stale else f"book: {self.norm.reason}"
            self._note("feed unhealthy", why)
            self._stop_all(t, why, "feed")

    def _stop_all(self, t: int, why: str, by: str) -> None:
        for a in self.accounts.values():
            if a.status in ("RUNNING", "FLATTENING", "WATCHING"):
                a.stop(self.now_ts(), why, by)
        self._settle(t)

    def _settle(self, t: int) -> None:
        """Accounts may have moved their clock past the last event. Later events must not be stamped before that."""
        w = max((a.last for a in self.accounts.values() if not a.over), default=0) - 1
        if w > max(self.norm.last_ts, self.norm.floor):
            self.norm.advance(w)
            if self.recorder:
                self.recorder.advance(t, w)

    def _catch_up(self) -> int:
        """Process everything that is due now. What follows happens after it, in live and in every replay."""
        t = self.clock()
        self.norm.flush(t)
        self._pump()
        return t

    def now_ts(self) -> int:
        """The latest moment of exchange time that is completely known."""
        return max([self.norm.last_ts, self.norm.floor] + [a.last for a in self.accounts.values() if not a.over])

    # -------------------------------------------------------------- inputs
    def handle(self, messages: list) -> None:
        """A burst of messages in the order of arrival."""
        t_in = self.clock()
        with self.lock:
            rec, norm = self.recorder, self.norm
            for m in messages:
                self.stage["queue"].add(t_in - m.recv)
                if m.kind == "data":
                    if rec:
                        rec.message("data", m.recv, m.text)
                    self.last_recv = m.recv
                    self.stage["decode"].add(m.decode_ns)
                    self.rates["messages"].add(m.recv)
                    self.monitor.messages += 1
                    b, t = norm.q.book_messages, norm.q.trade_messages
                    a = time.perf_counter_ns()
                    norm.message(m.recv, m.obj)
                    self.stage["normalize"].add(time.perf_counter_ns() - a)
                    if norm.q.book_messages > b:
                        self.rates["book"].add(m.recv)
                    if norm.q.trade_messages > t:
                        self.rates["trades"].add(m.recv)
                    self._stamp_of(m)
                    if self.stale and norm.state == SYNCED:  # data are back, but what happened in between is unknown
                        self._invalidate(m.recv, "data were stale")
                    self.stale = False
                elif m.kind == "open":
                    if rec:
                        rec.message("open", m.recv, "")
                    self.connected, self.stale, self.last_recv = True, False, m.recv
                    norm.opened(m.recv)
                    self.monitor.on_connected()
                    self._note("connected")
                elif m.kind == "close":
                    if rec:
                        rec.message("close", m.recv, m.text)
                    norm.closed(m.recv, m.text)
                    self.connected = False
                    self._note("disconnected", m.text)
                elif m.kind == "bad":
                    if rec:
                        rec.message("bad", m.recv, m.text)
                    norm.malformed(m.recv)
            self._pump()
            self._check(messages[-1].recv if messages else t_in)

    def _stamp_of(self, m) -> None:
        """Delay between the exchange's stamp and our receipt, for the clocks and the latency table."""
        o = m.obj
        d = o.get("data") if isinstance(o, dict) else None
        if not isinstance(d, dict):
            return
        x = d.get("microtimestamp")
        try:
            ts = int(x) * 1000 if x is not None else int(d.get("E") or d.get("T") or 0) * MS
        except (TypeError, ValueError):
            return
        if ts > 0:
            self.last_exch = max(self.last_exch, ts)
            self.clocks.message(ts, m.recv)
            self.stage["feed"].add(m.recv - ts)

    def _invalidate(self, recv: int, reason: str) -> None:
        if self.recorder:
            self.recorder.message("invalidate", recv, reason)
        self.norm.invalidate(recv, reason)

    def take_snapshot(self, sent: int, recv: int, text: str) -> bool:
        with self.lock:
            js = json.loads(text)
            if self.recorder:
                self.recorder.snapshot(sent, recv, text)
            ok = self.norm.snapshot(sent, recv, js)
            self._pump()
            self._check(recv)
            return ok

    def tick(self) -> None:
        """Called several times a second, also when nothing arrives."""
        with self.lock:
            t = self._catch_up()
            if self.connected and self.norm.state == SYNCED and not self.stale and t - self.last_recv > self.stale_s * SEC:
                self.stale = True
            self._check(t)
            self._let_time_pass(t)
            self.monitor.check(t)

    def _let_time_pass(self, t: int) -> None:
        """Without events simulated messages still travel: a cancel has to arrive although the market is silent or the feed is dead."""
        busy = [a for a in self.accounts.values() if a.live.state(0)["open"]]
        silent = t - self.last_recv
        if not busy or silent < 700 * MS or not self.norm.last_ts:
            return
        w = self.norm.last_ts + silent - 500 * MS  # half a second behind: messages may still be under way
        if w > self.now_ts():
            for a in self.accounts.values():
                a.idle(w)
            self._settle(t)

    # ----------------------------------------------------------- processing
    def _pump(self) -> None:
        ev, recv = self.norm.take()
        if not len(ev):
            return
        p = time.perf_counter_ns
        a = p()
        r = self.core.feed(ev)
        b = p()
        self._keep(ev, r)
        c = p()
        for x in self.accounts.values():
            x.feed(ev)
        if self.accounts:
            self.monitor.touch(int(recv[-1]), ev)
        d = p()
        if self.recorder:
            self.recorder.add(ev, recv)
            x = self.shadow.feed(ev)
            if len(x["at"]):
                self.shadow_rows.append((x["at"], x["x"]))
        e = p()
        for k, v in (("book", b - a), ("analytics", c - b), ("strategy", d - c), ("record", e - d)):
            self.stage[k].add(v)
        t = self.clock()
        self.stage["group"].add(int(t - (e - a) - recv[-1]))  # from the first message of the last batch to the start of processing
        self.stage["total"].add(int(t - recv[-1]))

    def _keep(self, ev: np.ndarray, r: dict) -> None:
        if not self.first_ts:
            self.first_ts = self.tape_from = int(ev["ts"][0])
            self.t0 = self.first_ts // SEC * SEC
        self.norm.q.crossed += int((r["state"] == 2).sum())
        self.norm.q.locked += int((r["state"] == 1).sum())
        self.tape.add(ev)
        self.flow.update(ev, r)
        self.rates["events"].add(self.clock(), len(ev))
        # --- per second, as in the historical one-second series
        real = (ev["flags"] & 3) == 0
        i = ((ev["ts"] - self.t0) // SEC).astype(np.int64)
        while i[-1] >= len(self.per_s):
            self.per_s = np.concatenate([self.per_s, np.zeros_like(self.per_s)])
        size, typ = r["qty"] / self.ins.qty_scale, ev["type"]
        hit = ((typ == EXECUTE) | (typ == TRADE)) & real
        up, dn = hit & (r["kind"] & 8 == 0), hit & (r["kind"] & 8 > 0)
        for col, m, w in ((0, up, size), (1, dn, size), (6, (typ == 1) & real, size), (7, (typ == 2) & real, size), (4, (typ == 1) & real, None), (5, (typ == 2) & real, None)):
            if m.any():
                np.add.at(self.per_s[:, col], i[m], 1 if w is None else w[m])
        for col, m in ((2, up), (3, dn)):
            if m.any():
                _, j = np.unique(ev["ts"][m], return_index=True)
                np.add.at(self.per_s[:, col], i[m][j], 1)
        if hit.any():
            self.trade_sizes.extend(size[hit].tolist())
        if len(r["at"]):
            self.sample_ts.extend(r["at"].tolist())
            for k in ("px", "sz", "x"):
                self.sample[k].append(r[k])
        # --- for the browsers
        new = np.empty(len(ev), LOG)
        new["ts"], new["price"], new["qty"], new["order"], new["kind"] = ev["ts"] - self.t0, r["price"], r["qty"], r["order"], r["kind"]
        self.log.add(new)
        self.count += len(ev)
        self.version += 1
        if self.count - self.log_from > LOG_KEEP * 5 // 4:
            self.log.drop(self.count - self.log_from - LOG_KEEP)
            self.log_from = self.count - LOG_KEEP
        # --- forget what is too old
        old = int(ev["ts"][-1]) - int(self.keep_s * SEC)
        if self.tape_from < old - int(0.25 * self.keep_s * SEC):
            v = self.tape.view
            cut = _core.slice_events(v, old, np.iinfo(np.int64).max)
            self.tape = Tail(EVENT_DTYPE, max(1 << 16, 2 * len(cut)))
            self.tape.add(cut)
            self.tape_from = old

    # -------------------------------------------------------------- samples
    def samples(self) -> dict[str, np.ndarray]:
        """What the live engine computed at every full second, plus the flow of the seconds. Compared with a replay later."""
        n = len(self.sample_ts)
        x = {k: np.concatenate(v) if v else np.zeros((0, 1)) for k, v in self.sample.items()}
        return dict(at=np.array(self.sample_ts, np.int64), **x, flow=self.per_s[:n + 1].copy(), t0=np.array([self.t0]))

    # ------------------------------------------------------------- accounts
    def start_account(self, key: str, family: str, cfg: dict, *, watch: bool = False, about: dict | None = None) -> PaperAccount:
        with self.lock:
            t = self._catch_up()
            if not self.healthy:
                raise NotReady(f"no strategy can start now: {self.book_status}{', STALE MARKET DATA' if self.stale else ''}")
            old = self.accounts.get(key)
            if old is not None:
                self._retire(key)
            start = self.now_ts() + 1
            a = PaperAccount(self.instrument, family, cfg, start, watch=watch, label=key, about=about)
            a.warm_from = max(self.first_ts, start - WARMUP_S * SEC)
            a.feed(warm_window(self.tape.view, self.first_ts, start))
            self.accounts[key] = a
            self._settle(t)
            self._note("strategy watching" if watch else "paper strategy started", key)
            return a

    def _retire(self, key: str) -> None:
        a = self.accounts.pop(key)
        if a.status in ("RUNNING", "WATCHING", "FLATTENING"):
            a.stop(self.now_ts(), "replaced", "operator")
        a.finish()
        if len(a.live.orders(0)):
            self.finished.append(a)

    def command(self, key: str | None, op: str, **k) -> list[PaperAccount]:
        """stop, resume, flatten, watch, limit, market, cancel; for one account or for all."""
        with self.lock:
            xs = [self.accounts[key]] if key else list(self.accounts.values())
            recv = self._catch_up()
            t = self.now_ts()
            for a in xs:
                if op in ("resume", "flatten", "watch", "limit", "market") and not self.healthy:
                    raise NotReady(f"not possible now: {self.book_status}{', STALE MARKET DATA' if self.stale else ''}")
                if op == "stop":
                    a.stop(t, k.get("reason", "stopped"), k.get("by", "operator"))
                elif op == "flatten":
                    a.flatten(t)
                elif op == "resume":
                    a.resume(t)
                elif op == "watch":
                    a.watch(t)
                elif op in ("limit", "market"):
                    if a.order(t, op, k["side"], k["qty"], k.get("price", 0)) is None:
                        raise NotReady("a paper limit does not allow this order now: size, inventory, notional, open orders or messages per second")
                elif op == "cancel":
                    a.cancel(t, k["order"])
                else:
                    raise KeyError(f"unknown command {op}")
                self._note(f"paper {op}", a.label)
            self._settle(recv)
            return xs

    # ------------------------------------------------------------ recording
    def record(self, on: bool) -> dict | None:
        with self.lock:
            if on:
                self.record_wanted = True
                if self.recorder is None and self.norm.state == SYNCED and self.connected:
                    self._begin_recording()
                return None
            self.record_wanted = False
            return self._end_recording() if self.recorder else None

    def _begin_recording(self) -> None:
        t = self.clock()
        self.norm.flush(t, True)
        self._pump()
        cut = self.now_ts() + 1
        since = max(self.first_ts, cut - (WARMUP_S + 10) * SEC)
        before = _core.slice_events(self.tape.view, since, cut - 1)
        name = f"{self.ins.venue}_{self.ins.symbol}_{time.strftime('%Y%m%dT%H%M%S', time.gmtime(t / SEC))}"
        self.norm.advance(cut - 1)
        self.recorder = Recorder(self.home / name, self.instrument, self.ins.venue, t, self.norm.begin(), before, cut, self.ins.level)
        # Order flow windows and volatility depend on the past. A replay knows only what is on the tape, so the numbers stored for
        # the comparison come from an engine that starts where the tape starts.
        self.shadow = _core.LiveMarket(FEATURES, self.ins.tick)
        x = self.shadow.feed(before)
        self.shadow_rows = [(x["at"], x["x"])]
        self.rec_from = dict(samples=int(np.searchsorted(self.sample_ts, cut)), quality=self.norm.q.as_dict(), incidents=len(self.incidents), cut=cut)
        self._note("recording started", name)

    home = HOME

    def _end_recording(self) -> dict:
        t = self.clock()
        self.norm.flush(t, True)
        self._pump()
        rec, start = self.recorder, self.rec_from
        self.recorder = None
        s, k = self.samples(), start["samples"]
        first = (self.sample_ts[k] - self.t0) // SEC if len(self.sample_ts) > k else 0
        x_at, x = (np.concatenate([r[c] for r in self.shadow_rows]) for c in (0, 1))
        self.shadow, self.shadow_rows = None, []
        j = np.searchsorted(x_at, s["at"][k:])
        part = dict(at=s["at"][k:], px=s["px"][k:], sz=s["sz"][k:], x=x[j], flow=s["flow"][first:], t0=s["t0"], first=np.array([first]))
        q0, q1 = start["quality"], self.norm.q.as_dict()
        about = dict(name=self.ins.key, first_ts=self.first_ts, level=self.ins.level, quality={a: q1[a] - q0[a] for a in q1}, latency={a: b.summary() for a, b in self.stage.items()}, clock=self.clocks.as_dict(), stale_s=self.stale_s,
                     incidents=[x for x in self.incidents if x["at"] >= rec.began], audits=[a for a in self.audits if a["at"] >= rec.began])
        # accounts go on; the recording keeps them as they are at this moment
        frozen = []
        about |= dict(alerts=[x for x in self.monitor.alerts.as_list(300) if x["at"] >= rec.began], health=dict(columns=HEALTH, rows=[r for r in self.monitor.rows if r[0] * SEC >= rec.began]))
        for a in [*self.finished, *self.accounts.values()]:
            if (a.over and a.end < start["cut"]) or not len(a.live.orders(0)):
                continue
            if a.over:
                frozen.append(a)
                continue
            b = copy.copy(a)
            b.live, b.controls, b.book, b._o = a.live.copy(), list(a.controls), copy.copy(a.book), None
            b.finish()
            frozen.append(b)
        doc = rec.close(t, part, frozen, about)
        self._note("recording complete", doc["id"])
        return doc

    # --------------------------------------------------------------- audit
    def audit(self, sent: int, recv: int, text: str) -> dict:
        """Compare the book with an independent snapshot of the exchange, order by order (or level by level)."""
        with self.lock:
            js, v, s = json.loads(text), self.tape.view, self.ins
            scale = lambda p, q: (round(float(p) * s.price_scale), round(float(q) * s.qty_scale))  # noqa: E731
            b = _core.OrderBook()
            if s.level == "L3":
                ts = int(js["microtimestamp"]) * 1000
                v = v[v["ts"] <= ts]
                b.apply(v)
                # stamps of the stream are whole milliseconds, those of snapshots are not: an order that left in that millisecond can be in either
                gone = set(v["id"][(v["ts"] > ts - MS) & np.isin(v["type"], (2, 3, 4))].tolist())
                want = {int(o): (side, *scale(p, q)) for side, k in ((1, "bids"), (-1, "asks")) for p, q, o in js[k]}
                have = {o: (side, p, q) for side in (1, -1) for p, _, _ in b.depth(side, 10**6) for o, q in b.queue(side, p)}
                bad = [k for k in set(want) | set(have) if want.get(k) != have.get(k) and k not in gone]
                what = "orders"
            else:
                L = int(js["lastUpdateId"])
                log = [x for x in self.norm.recent if x[0] <= L]
                if not log or self.norm.recent[-1][0] < L:
                    return dict(at=recv, what="levels", total=0, different=None, note="the snapshot lies outside the kept updates")
                ts = log[-1][1]
                b.apply(v[v["ts"] <= ts])
                after = next((x[2] for x in self.norm.recent if x[0] > L), set())  # the update that is under way may already be in the snapshot
                want = {(side, scale(p, q)[0]): scale(p, q)[1] for side, k in ((1, "bids"), (-1, "asks")) for p, q in js[k]}
                (a, b2), (c, d) = self.norm.known, (min(p for sd, p in want if sd == 1), max(p for sd, p in want if sd == -1))
                lo, hi = max(a, c), min(b2, d)  # both books only reach so far
                want = {k: v for k, v in want.items() if lo <= k[1] <= hi}
                have = {(side, p): q for side in (1, -1) for p, q, _ in b.depth(side, 10**6) if lo <= p <= hi}
                bad = [k for k in set(want) | set(have) if want.get(k) != have.get(k) and k not in after]
                what = "levels"
            note = "; ".join(f"{'bid' if (want.get(k) or have.get(k))[0] == 1 else 'ask'} {k}: {have.get(k)} here, {want.get(k)} there" if s.level == "L3" else f"{'bid' if k[0] == 1 else 'ask'} {k[1] / s.price_scale:g}: {have.get(k, 0) / s.qty_scale:g} here, {want.get(k, 0) / s.qty_scale:g} there" for k in bad[:3])
            out = dict(at=recv, what=what, total=len(want), different=len(bad), note=note)
            self.audits.append(out)
            if bad:
                self.monitor.alerts.event(self.clock(), "audit", f"{len(bad)} of {len(want)} {what} differ: {note}", len(bad), 0, what)
            self._note("snapshot audit", f"{len(want) - len(bad):,} of {len(want):,} {what} identical")
            return out

    # -------------------------------------------------------------- summary
    def row(self) -> dict:
        """One line of the watchlist."""
        with self.lock:
            t = self.clock()
            d = {s: self.core.depth(s, 5) for s in (1, -1)}
            two = bool(d[1] and d[-1])
            q, tv = self.ins.qty_scale, self.ins.tick / self.ins.price_scale
            f = self.core.features()
            w = self.flow.window(60, self.now_ts(), self.ins.tick) if self.first_ts else None
            bid, ask = (d[1][0][0], d[-1][0][0]) if two else (0, 0)
            b5, a5 = sum(x[1] for x in d[1]) / q, sum(x[1] for x in d[-1]) / q
            return dict(key=self.ins.key, symbol=self.ins.symbol, venue=self.ins.venue, level=self.ins.level, connected=self.connected, book=self.book_status, stale=self.stale, healthy=self.healthy, reason=self.norm.reason,
                        mid=(bid + ask) / 2 * tv / self.ins.tick if two else None, spread=(ask - bid) / self.ins.tick if two else None, depth=(b5 + a5) * (bid + ask) / 2 * tv / self.ins.tick if two else None,
                        imbalance=(b5 - a5) / (b5 + a5) if b5 + a5 > 0 else None, vol=f["vol"], trades_per_min=w["trades_per_min"] if w else None, per_s=self.rates["events"].per_s(t), age_ms=(t - self.last_recv) / MS if self.last_recv else None,
                        recording=self.recorder.folder.name if self.recorder else None, accounts={k: a.status for k, a in self.accounts.items()})

    def quality(self) -> dict:
        with self.lock:
            t = self.clock()
            off = self.clocks.offset_ns
            return dict(self.norm.q.as_dict(), connected=self.connected, book=self.book_status, reason=self.norm.reason, stale_now=self.stale, stale_after_s=self.stale_s, sequence=self.norm.sequence, last_message=self.last_recv,
                        age_ms=(t - self.last_recv) / MS if self.last_recv else None, rates={k: r.per_s(t) for k, r in self.rates.items()}, clock=self.clocks.as_dict(),
                        exchange_now=t + off if off is not None else None, local_now=t, last_exchange=self.last_exch, orders=self.core.n_orders, latency={k: s.summary() for k, s in self.stage.items()},
                        incidents=list(self.incidents)[-60:], audits=self.audits[-20:], queue_updates=self.monitor.queue_rate.per_s(t), waiting_for_snapshot=self.norm.wants_snapshot)

    def windows(self, seconds=WINDOWS_S) -> list[dict]:
        with self.lock:
            return self.flow.windows(self.now_ts(), self.ins.tick, seconds) if self.first_ts else []
