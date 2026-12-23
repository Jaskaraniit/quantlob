"""All live markets of this process: one connection per exchange, any number of symbols on it, independent books and accounts.

One event loop in one thread does everything. The web server talks to it through the thread-safe methods at the end.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
import traceback
from pathlib import Path

import numpy as np

from ..config import merge
from ..data.dataset import SEC, Dataset
from ..published import study_file
from .connection import CONNECTED
from .market import LiveMarket
from .monitor import Process
from .paper import FAMILIES, FEE_CHOICES, LIMITS, NotReady, make_config, split_latency
from .quality import MS, now
from .venues import VENUES, MarketDataAdapter, NotConfigured

ROOT = Path(__file__).resolve().parents[3]
TICK_S = 0.05
QUEUE_CHOICES = {"L3": ("fifo", "conservative", "depletion", "probabilistic"), "L2": ("depletion", "conservative", "probabilistic")}
NEED_SPREAD = 120  # seconds
AUDIT_FIRST_S, AUDIT_EVERY_S = 30.0, 600.0
MODEL_EVERY_S, MODEL_WINDOW_S = 60.0, 600
CAPITAL = 100_000.0  # virtual money of a paper account. It limits nothing: the limits do that


class LiveHub:
    def __init__(self, adapters: dict[str, type[MarketDataAdapter]] | None = None, *, make=None, clock=now, audits: bool = True):
        self.kinds, self.make, self.clock, self.audits = adapters or VENUES, make or (lambda cls: cls()), clock, audits
        self.venues: dict[str, MarketDataAdapter] = {}
        self.markets: dict[str, LiveMarket] = {}
        self.tasks: dict[str, asyncio.Task] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()
        self.errors: list[str] = []
        self.viewers, self.last_viewer = 0, time.monotonic()
        self.known_settings: dict[tuple, dict] = {}
        self.busy_ns = 0
        self.process = Process()
        self.gate = asyncio.Lock()  # opening and closing markets never overlap

    # ---------------------------------------------------------- event loop
    def _start(self) -> None:
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            ready = threading.Event()

            def run() -> None:
                self.loop = asyncio.new_event_loop()
                asyncio.set_event_loop(self.loop)
                self.loop.call_soon(ready.set)
                tick = self.loop.create_task(self._ticker())
                self.loop.run_forever()
                tick.cancel()
                self.loop.run_until_complete(asyncio.gather(tick, return_exceptions=True))
                self.loop.close()
            self.thread = threading.Thread(target=run, name="live", daemon=True)
            self.thread.start()
            ready.wait(5)

    def call(self, coro, timeout: float = 30):
        """Run a coroutine on the live loop from another thread and wait for it."""
        self._start()
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def stop(self) -> None:
        """Close every market, end recordings, leave the thread."""
        if self.thread and self.thread.is_alive():
            self.call(self.shut())
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(5)

    def _spawn(self, name: str, coro) -> None:
        old = self.tasks.get(name)
        if old is None or old.done():
            t = asyncio.get_running_loop().create_task(coro)
            t.add_done_callback(self._watch_task)
            self.tasks[name] = t
        else:
            coro.close()

    def _watch_task(self, t: asyncio.Task) -> None:
        if not t.cancelled() and t.exception():
            self.errors.append("".join(traceback.format_exception(t.exception()))[-2000:])

    # ------------------------------------------------------------- markets
    async def open(self, key: str) -> LiveMarket:
        async with self.gate:
            return await self._open(key)

    async def _open(self, key: str) -> LiveMarket:
        """Subscribe to a market, for example bitstamp:BTCUSD. Connects to the exchange when it is the first one there."""
        venue, _, symbol = key.partition(":")
        if venue not in self.kinds:
            raise KeyError(f"unknown exchange {venue}")
        cls = self.kinds[venue]
        ok, why = cls.configured()
        if not ok:
            raise NotConfigured(f"{cls.title}: {why}")
        ins = cls.instrument(symbol)
        if key in self.markets:
            return self.markets[key]
        a = self.venues.get(venue)
        if a is None:
            a = self.venues[venue] = self.make(cls)
        m = self.markets[key] = LiveMarket(ins, a.normalizer(symbol), stale_s=a.stale_s, clock=self.clock)
        await a.subscribe(symbol)
        await a.connect()
        self._spawn(f"pump {venue}", self._pump(venue, a))
        self._spawn(f"snapshot {key}", self._snapshots(m, a))
        self._spawn(f"clock {venue}", self._clock(venue, a))
        if self.audits:
            self._spawn(f"audit {key}", self._audit(m, a))
            self._spawn(f"models {key}", self._models(m))
        return m

    async def close(self, key: str) -> None:
        async with self.gate:
            await self._close(key)

    async def _close(self, key: str) -> None:
        m = self.markets.get(key)
        if m is None:
            return
        if m.recorder:
            m.record(False)
        venue, _, symbol = key.partition(":")
        for t in (f"snapshot {key}", f"audit {key}", f"models {key}"):
            if t in self.tasks:
                self.tasks.pop(t).cancel()
        a = self.venues[venue]
        await a.unsubscribe(symbol)
        await asyncio.sleep(0)
        self.markets.pop(key, None)
        if not a.symbols:
            await self._drop_venue(venue)

    async def _drop_venue(self, venue: str) -> None:
        for name in ("pump", "clock"):
            t = self.tasks.pop(f"{name} {venue}", None)
            if t:
                t.cancel()
        await self.venues.pop(venue).disconnect()

    async def shut(self) -> None:
        for k in list(self.markets):
            await self.close(k)

    # --------------------------------------------------------------- tasks
    async def _pump(self, venue: str, a: MarketDataAdapter) -> None:
        """Messages of one exchange. What has piled up is processed together: under load the work per message falls."""
        async for first in a.stream():
            self._sort([first, *a.waiting()], venue)

    def _sort(self, burst: list, venue: str) -> None:
        t = time.perf_counter_ns()
        per: dict[str, list] = {}
        for m in burst:
            per.setdefault(m.symbol, []).append(m)
        for symbol, ms in per.items():
            market = self.markets.get(f"{venue}:{symbol}")
            if market is not None:
                market.handle(ms)
        self.busy_ns += time.perf_counter_ns() - t

    async def _ticker(self) -> None:
        while True:
            due = time.perf_counter() + TICK_S
            await asyncio.sleep(TICK_S)
            self.process.lag(1000 * max(0.0, time.perf_counter() - due))
            for key, m in list(self.markets.items()):
                try:
                    a = self.venues.get(key.partition(":")[0])
                    if a is not None and a.line.clocks.rtt_ns:
                        m.clocks.rtt_ns = a.line.clocks.rtt_ns
                    m.tick()
                except Exception:  # noqa: BLE001  one market must not take the others down
                    self.errors.append(traceback.format_exc()[-2000:])
            if self.markets and self.viewers <= 0 and time.monotonic() - self.last_viewer > 300 and not any(m.recorder or any(x.status in ("RUNNING", "FLATTENING") for x in m.accounts.values()) for m in self.markets.values()):
                await self.shut()  # nobody watches, nothing runs, nothing is recorded

    async def _snapshots(self, m: LiveMarket, a: MarketDataAdapter) -> None:
        """Whenever the book needs a snapshot: wait until the stream overlaps it, ask, and ask again more slowly if it does not fit."""
        venue, wait = m.ins.venue, 0.0
        while True:
            await asyncio.sleep(0.2)
            if a.line.status != CONNECTED or not m.norm.wants_snapshot:
                wait = 0.0
                continue
            await asyncio.sleep(1.2 + wait)
            if not m.norm.wants_snapshot or a.line.status != CONNECTED:
                continue
            try:
                sent, recv, text = await a.snapshot(m.ins.symbol)
                self._sort(a.waiting(), venue)  # messages that arrived before the snapshot come first
                ok = m.take_snapshot(sent, recv, text)
                why = m.norm.reason
            except (OSError, ValueError, KeyError) as e:
                ok, why = False, f"snapshot failed: {type(e).__name__}: {e}"[:200]
            if not ok and m.norm.wants_snapshot:
                m.norm.reason = why or "the snapshot did not fit to the stream"
                wait = min(60.0, max(a.snapshot_gap_s, 2 * wait))
            elif not ok:  # held until the stream has caught up
                await asyncio.sleep(10)
                if m.norm.state != "SYNCED" and a.line.status == CONNECTED:
                    m.norm.wants_snapshot = True

    async def _clock(self, venue: str, a: MarketDataAdapter) -> None:
        """Ask the exchange for the time every few minutes, where it answers."""
        while True:
            try:
                got = await a.time()
                if got is None:
                    return
                for m in self.markets.values():
                    if m.ins.venue == venue:
                        with m.lock:
                            m.clocks.reply(got[2], got[0], got[1])
            except (OSError, ValueError, KeyError) as e:
                self.errors.append(f"clock {venue}: {type(e).__name__}: {e}"[:300])
            await asyncio.sleep(120)

    async def _audit(self, m: LiveMarket, a: MarketDataAdapter) -> None:
        """Every few minutes the exchange is asked for its whole book, and ours has to be the same."""
        await asyncio.sleep(AUDIT_FIRST_S)
        while True:
            if m.healthy:
                try:
                    got = await a.snapshot(m.ins.symbol)
                    await asyncio.sleep(1.5)
                    if m.healthy:
                        m.audit(*got)
                except (OSError, ValueError, KeyError, IndexError) as e:
                    self.errors.append(f"audit {m.ins.key}: {type(e).__name__}: {e}")
            await asyncio.sleep(AUDIT_EVERY_S)

    async def _models(self, m: LiveMarket) -> None:
        """Once a minute: what the models of the study would have said about the last ten minutes, against what happened."""
        while True:
            await asyncio.sleep(MODEL_EVERY_S)
            if m.healthy and m.norm.last_ts - m.first_ts > 240 * SEC:
                try:
                    m.monitor.model = await asyncio.get_running_loop().run_in_executor(None, rolling_check, m)
                except (ValueError, IndexError, KeyError) as e:
                    self.errors.append(f"models {m.ins.key}: {type(e).__name__}: {e}")

    # ---------------------------------------------------- strategy settings
    def settings(self, m: LiveMarket, source: str) -> dict:
        """Strategy parameters for a market. `study`: frozen ones from the historical study of the same market. `live`: the untuned
        baseline, with units measured on the last minutes of this session."""
        if source == "study":
            return study_settings(m.ins.venue, m.ins.symbol)
        if source != "live":
            raise KeyError(f"unknown settings {source}")
        with m.lock:
            ev = m.tape.view.copy()
            first, last = m.tape_from, m.norm.last_ts
        have = (last - first) / SEC
        if have < 120:
            raise NotReady(f"calibration needs two minutes of this market; {have:.0f} s have been seen")
        known = self.known_settings.get((m.ins.key, first))
        if known and last - known["measured"][1] < 600 * SEC:
            return known
        return self.known_settings.setdefault((m.ins.key, last), live_settings(m, ev, max(first, last - 900 * SEC), last))

    def start(self, key: str, family: str, *, source: str = "study", watch: bool = False, latency_ms: float | str = 1.0, fees: str = "crypto_mid", queue: str = "", quote_notional: float = 1000.0,
              limits: dict | None = None, record: bool = False, resume: bool = False, seed: int = 1) -> dict:
        """Start a strategy on live data, as decisions only (`watch`) or with a paper account."""
        m = self.markets.get(key)
        if m is None:
            raise KeyError(f"{key} is not connected")
        if family not in FAMILIES or fees not in FEE_CHOICES:
            raise KeyError(f"unknown strategy or fee schedule: {family}, {fees}")
        if not m.healthy:
            raise NotReady(f"no strategy can start now: {m.book_status}")
        queue = queue or QUEUE_CHOICES[m.ins.level][0]
        if queue not in QUEUE_CHOICES[m.ins.level]:
            raise KeyError(f"queue model {queue} needs order-level data; {m.ins.symbol} shows only sizes per price")
        s = self.settings(m, source)
        if not 10 <= float(quote_notional) <= 1e7:
            raise ValueError("quote size: between 10 and 10,000,000")
        if latency_ms == "measured":
            lat, how = measured_latency(m)
        else:
            x = float(latency_ms)
            if not 0 <= x <= 10_000:
                raise ValueError("latency: between 0 and 10,000 ms")
            lat, how = split_latency(0.4 * x, 0.1 * x, 0.4 * x, 0.1 * x), "MODELED, chosen by hand"
        cfg = make_config(m.instrument, family, s["families"][family], mid=m.row()["mid"], quote_notional=float(quote_notional), latency=lat, fees=fees, queue=queue, limits=limits, seed=seed)
        chain = None
        if s.get("study"):
            from .deploy import deployment
            chain = deployment(m.ins.venue, m.ins.symbol, family, cfg)  # refuses a configuration that is not the validated one
        m.resume_after = bool(resume)
        a = m.start_account(family, family, cfg, watch=watch, about=dict(deployment=chain, capital=CAPITAL, latency_ms=sum(lat[k] for k in ("feed_ns", "decision_ns", "network_ns", "exchange_ns")) / MS, settings=s["label"], source=source, latency=how, fees=fees, queue=queue, queue_kind="ORDER-LEVEL" if queue == "fifo" else "ESTIMATED", limits=LIMITS | (limits or {}), quote_notional=float(quote_notional), max_depth=cfg["strategy"].get("max_depth_ticks", 2000)))
        if record:
            m.record(True)
        return dict(key=family, start=a.start, about=a.about)

    # ------------------------------------------------------------- summary
    def status(self) -> dict:
        out = []
        for name, cls in self.kinds.items():
            ok, why = cls.configured()
            a = self.venues.get(name)
            out.append(dict(venue=name, title=cls.title, level=cls.level, note=cls.note, configured=ok, reason=why, markets=[dict(key=i.key, symbol=i.symbol, level=i.level, open=i.key in self.markets) for i in cls.instruments()], health=a.health() if a else None))
        return dict(venues=out, markets=[m.row() for m in self.markets.values()], errors=self.errors[-5:], execution="PAPER ONLY", now=self.clock(), system=self.system())

    def system(self) -> dict:
        """Load of this process and what waits in it."""
        return self.process.as_dict() | dict(backlog=sum(a.queue.qsize() for a in self.venues.values()), writing=sum(m.recorder.q.qsize() for m in self.markets.values() if m.recorder),
                                             busy_s=self.busy_ns / SEC, markets=len(self.markets), pages=self.viewers, events=sum(m.count for m in self.markets.values()), events_per_s=sum(m.rates["events"].per_s(self.clock()) for m in self.markets.values()))


def rolling_check(m: LiveMarket) -> dict:
    """Models against the last minutes. The parameters are those of the study of the same market; without a study only the spread is
    judged, against the first minutes that were seen."""
    from ..research import modelcheck
    with m.lock:
        ev, first, last = m.tape.view.copy(), m.tape_from, m.norm.last_ts
    t1 = last - 70 * SEC
    t0 = max(first + 60 * SEC, t1 - MODEL_WINDOW_S * SEC)
    p, known = study_file(f"{m.ins.venue}_{m.ins.symbol.lower()}"), ROOT / "results/validation.json"
    if p.exists():
        doc = json.loads(p.read_text())
        exp = json.loads(known.read_text())["markets"].get(p.stem, {}).get("expected") if known.exists() else None
        out = modelcheck.check(ev, m.instrument, t0, t1, doc["calibration"], expected=exp, orders=m.ins.level == "L3")
        out["fitted_on"], out["study"] = doc["split"]["train"], p.stem
    else:
        usual = m.monitor.spread
        cal = dict(intensity=dict(median_spread=float(np.median(list(usual)[:NEED_SPREAD])))) if len(usual) >= NEED_SPREAD else {}
        out = modelcheck.check(ev, m.instrument, t0, t1, cal, orders=False)
        out["note"] = modelcheck.PRICE_LEVELS
    return out | dict(at=m.clock())


def study_settings(venue: str, symbol: str) -> dict:
    """The configurations that the historical study of this market froze before its locked test."""
    from ..research.experiments import Registry, load_study
    p = study_file(f"{venue}_{symbol.lower()}")
    if not p.exists():
        raise KeyError(f"there is no historical study of {symbol} on this exchange; use the live calibration")
    doc, reg, fam = load_study(p), Registry(), {}
    for f in FAMILIES:
        c = reg.load(doc["test"]["experiments"][f])["config"]
        fam[f] = dict(strategy={k: v for k, v in c["strategy"].items() if k not in ("kind", "quote_qty")}, features=c["features"], impact=c["impact"], fill_coef=c["fill_coef"], queue=dict(phi=c["queue"]["phi"], prob_power=c["queue"]["prob_power"]))
    return dict(label=f"frozen in the historical study of {doc['created'][:10]}", families=fam, measured=doc["split"]["train"], study=p.stem)


def live_settings(m: LiveMarket, ev: np.ndarray, first: int, last: int) -> dict:
    """The untuned baseline of all studies. Only units are measured: usual spread, fill intensity, signal weights, reaction to size."""
    from ..research.baseline import baseline
    from ..research.calibration import apply, calibrate
    ds = Dataset("live", ev, m.instrument, first, last)
    t0, t1 = max(int(ev["ts"][0]) + SEC, first + 30 * SEC), last - 40 * SEC
    cal = calibrate(ds, t0, t1, light=True)
    if m.ins.level == "L2":  # how much of a queue leaves ahead of us cannot be seen here: value measured on order-level data of the same coin
        try:
            cal["phi"] = study_settings("bitstamp", m.ins.base + "USD")["families"]["fixed"]["queue"]["phi"]
        except (KeyError, FileNotFoundError):
            cal["phi"] = 0.0
    fam = {f: merge(apply({}, cal), o) for f, o in baseline(cal).items()}
    if "phi" in cal:
        fam = {f: merge(c, {"queue": dict(phi=cal["phi"])}) for f, c in fam.items()}
    for c in fam.values():
        c["strategy"].pop("kind", None)
    return dict(label=f"baseline, untuned, units measured on {(t1 - t0) / SEC / 60:.0f} minutes of this session", families=fam, measured=[int(t0), int(t1)])


def measured_latency(m: LiveMarket) -> tuple[dict, str]:
    """Delays of the paper orders taken from what this connection really shows. Our way to the exchange cannot be measured without
    sending an order: half of the round trip of a ping stands in for it."""
    feed, off, rtt = m.stage["feed"].summary(), m.clocks.offset_ns, m.clocks.rtt_ns
    if feed is None or rtt is None or off is None:
        raise NotReady("the delay of this connection has not been measured yet; wait for the first round trip")
    parts = [m.stage[k].summary() for k in ("normalize", "book", "analytics", "strategy")]
    own = sum(p["p50"] for p in parts if p) / MS
    return split_latency(max(0.0, (feed["p50"] + off) / MS), max(0.01, own), rtt / 2 / MS, 1.0), "MODELED from this connection: measured feed delay and processing, half a measured round trip, 1 ms at the exchange"


def parse(text: str) -> dict:
    return json.loads(text)
