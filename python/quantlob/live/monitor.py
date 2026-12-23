"""Is this market trustworthy right now? Health of the feed second by second, the conditions behind every alert, and the load of the
process. All of it is measured here, on this computer; nothing of it enters the tape, so a replay does not depend on it.
"""
from __future__ import annotations

import os
import resource
import sys
import threading
import time
from collections import deque

import numpy as np

from .alerts import CRITICAL, WARNING, Alerts
from .normalize import SYNCED
from .quality import MS, SEC, Rate

HEALTH = ("at", "messages", "events", "age_ms", "delay_ms", "process_ms", "wait_ms", "gaps", "duplicates", "malformed", "stamps", "resyncs", "stale", "connected", "synced", "reconnects", "touched")
COUNTED = dict(gaps=("gaps", "trade_gaps"), duplicates=("duplicates",), malformed=("malformed", "invalid"), stamps=("stale", "late"), resyncs=("resyncs",))
KEEP_S = 3600
# When a value is called abnormal. Everything else about an alert is in alerts.RULES.
DELAY_MS, PROCESS_MS = 400.0, 250.0
SPREAD_X, VOL_X, USUAL_S, NEED_S = 6.0, 4.0, 1200, 300
INVENTORY, LOSS = 0.95, 0.5
MODEL_GAP = 0.15


class Monitor:
    def __init__(self, market):
        self.m, self.alerts = market, Alerts()
        self.rows: deque[tuple] = deque(maxlen=KEEP_S)
        self.n = 0                      # rows ever made
        self.second = 0
        self.before = dict(q=market.norm.q.as_dict(), events=0, messages=0, connects=0, touched=0)
        self.messages = self.connects = self.touched = 0
        self.spread: deque[float] = deque(maxlen=USUAL_S)
        self.vol: deque[float] = deque(maxlen=USUAL_S)
        self.was_open = self.was_synced = False
        self.halted: set[str] = set()
        self.sent: dict[str, deque] = {}  # orders and messages of each account, once a second
        self.model: dict | None = None  # last comparison of the models with the last minutes, see hub._models
        self.queue_rate = Rate()
        self.ours: list[set] = []       # prices of the resting orders of every account
        self.ours_at = 0

    # ------------------------------------------------------------- feed
    def on_connected(self) -> None:
        self.connects += 1

    def touch(self, t: int, ev: np.ndarray) -> None:
        """Count events at prices where an order of ours waits: each of them can move its place in the queue. The prices are looked up ten
        times a second, because asking every account after every message would cost more than the strategies themselves."""
        if t - self.ours_at > 100 * MS:
            self.ours_at, self.ours = t, [s for a in self.m.accounts.values() if not a.over and (s := {o[1] for o in a.live.state(0)["ours"]})]
        if self.ours:
            p = ev["price"]
            n = sum(1 for s in self.ours for x in p.tolist() if x in s) if len(p) < 256 else sum(int(np.isin(p, list(s)).sum()) for s in self.ours)
            if n:
                self.touched += n
                self.queue_rate.add(t, n)

    def check(self, t: int) -> None:
        """Called with every tick. Conditions of the feed are looked at each time, everything statistical once a second."""
        m, A = self.m, self.alerts
        self.was_open |= m.connected
        self.was_synced |= m.norm.state == SYNCED
        ran = [a for a in m.accounts.values() if a.by == "feed" or a.status in ("RUNNING", "WATCHING", "FLATTENING")]
        idle = "" if ran else "No strategy was running. Reconnecting" if not m.connected else "No strategy was running. The book is taken again"
        lost = self.was_open and not m.connected
        a = [A.set(t, "disconnect", lost, m.norm.reason or "the connection ended")]
        a.append(A.set(t, "stale", m.connected and m.stale, "no message from the exchange although the connection is open", (t - m.last_recv) / SEC if m.last_recv else None, m.stale_s, "s"))
        a.append(A.set(t, "resync", self.was_synced and m.connected and m.norm.state != SYNCED, m.norm.reason or "the book has to be built again"))
        for x in a:
            if x and idle:
                x.action = idle
        s = t // SEC
        if s != self.second:
            if self.second:
                self._second(t)
            self.second = s

    def _second(self, t: int) -> None:
        m, A, b = self.m, self.alerts, self.before
        q = m.norm.q.as_dict()
        top = {k: m.stage[k].take_top() for k in ("feed", "total", "queue")}
        fastest = -m.clocks.lo[0][1] if m.clocks.lo else None  # raw delay of the fastest message, contains the difference of the clocks
        delay = (top["feed"] - fastest) / MS if top["feed"] is not None and fastest is not None else None
        row = dict(at=t / SEC, messages=self.messages - b["messages"], events=m.count - b["events"], age_ms=(t - m.last_recv) / MS if m.last_recv else None, delay_ms=delay, process_ms=top["total"] / MS if top["total"] is not None else None,
                   wait_ms=top["queue"] / MS if top["queue"] is not None else None, stale=int(m.stale), connected=int(m.connected), synced=int(m.norm.state == SYNCED), reconnects=int(self.connects > b["connects"] and b["connects"] > 0), touched=self.touched - b["touched"])
        row |= {k: sum(q[c] - b["q"][c] for c in cs) for k, cs in COUNTED.items()}
        self.rows.append(tuple(row[k] for k in HEALTH))
        self.n += 1
        self.before = dict(q=q, events=m.count, messages=self.messages, connects=self.connects, touched=self.touched)
        if not m.healthy:
            for r in ("latency", "processing", "spread", "volatility"):
                A.set(t, r, False)
        else:
            A.set(t, "latency", delay is not None and delay > DELAY_MS, "messages arrive later than the fastest ones of the last ten minutes", delay, DELAY_MS, "ms")
            A.set(t, "processing", row["process_ms"] is not None and row["process_ms"] > PROCESS_MS, "time from receipt to a finished update", row["process_ms"], PROCESS_MS, "ms")
            self._market(t)
        self._accounts(t)
        self._model(t)

    def _market(self, t: int) -> None:
        m, A = self.m, self.alerts
        d = {s: m.core.depth(s, 1) for s in (1, -1)}
        if not (d[1] and d[-1]):
            return
        spread, vol = (d[-1][0][0] - d[1][0][0]) / m.ins.tick, float(m.core.features()["vol"])
        for name, v, past, times, unit in (("spread", spread, self.spread, SPREAD_X, "ticks"), ("volatility", vol, self.vol, VOL_X, "ticks/√s")):
            if len(past) >= NEED_S:
                x = np.fromiter(past, float)
                limit = max(times * float(np.median(x)), 1.5 * float(np.quantile(x, 0.99)))  # far from usual, and beyond nearly everything seen
                A.set(t, name, v > limit, f"far above the usual {np.median(x):.3g} {unit} of the last {len(past) // 60} minutes", v, limit, unit)
            past.append(v)

    def _accounts(self, t: int) -> None:
        m, A = self.m, self.alerts
        for k, a in list(m.accounts.items()):
            p = time.perf_counter_ns()
            v = a.view(m.ins.tick)
            m.stage["pnl"].add(time.perf_counter_ns() - p)
            r, u = a.config["risk"], v["use"]
            self.sent.setdefault(k, deque(maxlen=61)).append((t, v["orders"], v["orders"] + v["cancels"]))
            live = a.status in ("RUNNING", "FLATTENING")
            A.set(t, "inventory", live and u["inventory"] >= INVENTORY, f"{k}: position against its limit", 100 * u["inventory"], 100 * INVENTORY, "% of limit", k)
            A.set(t, "loss", live and u["loss"] >= LOSS, f"{k}: net loss against the loss limit of {r['max_loss']:g} {m.ins.quote}", 100 * u["loss"], 100 * LOSS, "% of limit", k)
            if v["status"] == "HALTED" and k not in self.halted:
                self.halted.add(k)
                A.event(t, "halt", f"{k}: {v['reason']}", -v["net"], r["max_loss"] or None, m.ins.quote, k)
            elif v["status"] != "HALTED":
                self.halted.discard(k)
            # No order can wait behind more than is there, or behind less than nothing.
            size = {}
            for o in v["resting"]:
                s = o["side"]
                if s not in size:
                    size[s] = {p: q for p, q, _ in m.core.depth(s, 40)}
                there = size[s].get(round(o["price"] * m.ins.tick))
                if o["ahead"] < -1e-9 or (there is not None and o["ahead"] * m.ins.qty_scale > there + 0.5):
                    A.event(t, "queue", f"{k}: order {o['id']} waits behind {o['ahead']:g}, the level holds {(there or 0) / m.ins.qty_scale:g}", o["ahead"], (there or 0) / m.ins.qty_scale, "units", k)

    def pace(self, k: str) -> dict | None:
        """Orders and messages (orders and cancels) of an account: in the last second and on average over the last minute."""
        x = self.sent.get(k)
        if not x or len(x) < 2:
            return None
        rate = lambda a, i: (x[-1][i] - a[i]) / max(1e-9, (x[-1][0] - a[0]) / SEC)  # noqa: E731
        top = max((b[2] - a[2]) / max(1e-9, (b[0] - a[0]) / SEC) for a, b in zip(list(x)[:-1], list(x)[1:]))
        return dict(orders_1s=rate(x[-2], 1), messages_1s=rate(x[-2], 2), orders_60s=rate(x[0], 1), messages_60s=rate(x[0], 2), busiest_s=top)

    def _model(self, t: int) -> None:
        f = ((self.model or {}).get("metrics") or {}).get("fill")
        if f and f.get("enough") and f.get("bias_lo") is not None:
            sure = f["bias_lo"] > 0 or f["bias_hi"] < 0
            self.alerts.set(t, "model", sure and abs(f["bias"]) > MODEL_GAP, f"fill model says {100 * f['predicted']:.0f} %, observed {100 * f['observed']:.0f} % of {f['n']} test orders", 100 * abs(f["bias"]), 100 * MODEL_GAP, "points")

    # ------------------------------------------------------------- output
    def since(self, n: int) -> list[tuple]:
        """Rows after number n."""
        k = self.n - n
        return list(self.rows)[-k:] if k > 0 else []


class Process:
    """What the server itself uses. CPU in percent of one core."""

    def __init__(self) -> None:
        self.t, self.cpu, self.share = time.monotonic(), time.process_time(), 0.0
        self.lag_ms = self.lag_top = 0.0

    def lag(self, ms: float) -> None:
        """How late the regular tick came: work that waits for the one thread that does everything."""
        self.lag_top = max(self.lag_top, ms)

    def as_dict(self) -> dict:
        t, c = time.monotonic(), time.process_time()
        if t - self.t > 1:
            self.share, self.t, self.cpu = 100 * (c - self.cpu) / (t - self.t), t, c
            self.lag_ms, self.lag_top = self.lag_top, 0.0
        return dict(cpu_percent=self.share, cores=os.cpu_count(), load=os.getloadavg()[0], rss_mb=rss_mb(), peak_mb=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2 if sys.platform == "darwin" else 1024), threads=threading.active_count(), lag_ms=self.lag_ms, uptime_s=time.monotonic() - _began)


_began = time.monotonic()


def rss_mb() -> float | None:
    try:
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1024**2
    except OSError:
        return None  # not on this system; the peak is known everywhere


__all__ = ["Monitor", "Process", "HEALTH", "WARNING", "CRITICAL"]
