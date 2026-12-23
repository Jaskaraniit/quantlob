"""What the terminal gets from a live market: first a complete picture, then only what is new.

The browser keeps its own order book, exactly as in replay, and all charts read from it. So a live screen and a replay screen are
the same code on the same kind of events. One `Viewer` belongs to one open page.
"""
from __future__ import annotations

import base64
import gzip
import json
import re
import time
from dataclasses import replace

import numpy as np

from .. import _core
from ..data.dataset import SEC
from ..regression import digest
from ..terminal.explain import explain
from ..terminal.pack import encode
from .deploy import paper_hash
from .flow import WINDOWS_S
from .hub import QUEUE_CHOICES, ROOT, LiveHub
from .market import LiveMarket
from .monitor import HEALTH
from .paper import FAMILIES, FEE_CHOICES, LIMITS, PaperAccount
from .quality import MS

NAMES = list(_core.feature_names)
WINDOW_S, WINDOW_EVENTS = 900, 100_000   # history a page starts with
AGAIN = 120_000                          # after so many new events the page gets a fresh start, so its memory stays bounded
ORDERS_S = 180                           # orders that did not trade are shown for this long
SERIES = dict(imb1="imb1", imb5="imb5", micro="micro_dev", ofi="ofi_w1", ofi_slow="ofi_w3", timb="trade_imb_w1", vol="vol", ret="ret_fast")
FLOWS = ("buy", "sell", "n_buy", "n_sell", "n_add", "n_cancel", "q_add", "q_cancel")


def packed(arrays: dict, **info) -> dict:
    """The same arrays as in terminal/pack.py, for a message instead of a file."""
    head, body = encode(arrays)
    return dict(head=info | dict(arrays=head, bytes=len(body)), b64=base64.b64encode(gzip.compress(body, 1, mtime=0)).decode())


def b64(a: np.ndarray, dtype) -> str:
    return base64.b64encode(np.ascontiguousarray(a, dtype).tobytes()).decode()


class Viewer:
    def __init__(self, hub: LiveHub, key: str, account: str = "", windows: str = ""):
        """`windows`: rolling windows in seconds, for example "1 5 30", up to five minutes and at most six."""
        self.hub, self.key, self.account = hub, key, account
        own = sorted({int(x) for x in re.findall(r"\d+", windows) if 1 <= int(x) <= 300})[:6]
        self.windows = tuple(own) or WINDOWS_S
        self.count = self.sec = self.start = 0
        self.pause_ns = 0  # between two pictures of the account
        self.last_run = self.last_slow = self.last_flow = self.last_sent = 0
        self.fresh = True
        self.health = self.model_at = 0
        self.run_key: tuple = ()

    @property
    def market(self) -> LiveMarket | None:
        return self.hub.markets.get(self.key)

    # ------------------------------------------------------ complete picture
    def hello(self) -> dict | None:
        m = self.market
        if m is None:
            return None
        with m.lock:
            if not m.first_ts or not m.core.n_orders:
                return None
            ins, tick, q = m.ins, m.ins.tick, m.ins.qty_scale
            v = m.tape.view
            last = int(v["ts"][-1])
            i = max(0, len(v) - WINDOW_EVENTS)
            a = max(m.tape_from, last - WINDOW_S * SEC, int(v["ts"][i]))
            ev = _core.slice_events(v, a, np.iinfo(np.int64).max)
            x = _core.export_events(ev)
            adds = (x["kind"] & 71) == 65
            number = m.core.numbers(ev["id"][adds])  # orders that are still resting: later events name them by this number
            lead = int(np.searchsorted(ev["ts"], a))
            base = int(np.median(x["price"][x["price"] > 0]) // tick)
            px = np.where(x["price"] > 0, x["price"] // tick - base, 0)
            market = packed(dict(dt=("f64", np.diff(ev["ts"], prepend=ev["ts"][0]).astype(float)), kind=("u8", x["kind"]), age=("u32", x["age"]), px=("f64", px.astype(float)), qty=("f64", x["qty"].astype(float)),
                                 late_event=("u32", x["late_event"]), late_place=("u32", x["late_place"]), number=("u32", number)),
                            start=int(ev["ts"][0] - m.t0), orders=x["orders"], lead=lead, base=base, unit=1, a=int(a - m.t0), b=int(last - m.t0), first=int(m.count - (len(ev) - lead)), total=m.count)
            self.count, self.start = m.count, m.count
            n = max(0, len(m.sample_ts) - 1)
            session = packed({k: ("f32" if k != "mid" else "f64", z) for k, z in self._seconds(m, 0, n).items()}, n=n, t0=0)
            self.sec, self.fresh, self.last_run = n, False, 0
            h = m.row()
            self.health, self.model_at = m.monitor.n, 0
            study = f"{ins.venue}_{ins.symbol.lower()}"
            return dict(type="hello", key=self.key, health=dict(columns=HEALTH, rows=list(m.monitor.rows)), market=market, session=session, now=int(m.now_ts() - m.t0), study=study if (ROOT / "results" / f"{study}.json").exists() else None,
                        first=int((m.sample_ts[0] - m.t0) // SEC) if m.sample_ts else 0,
                        meta=dict(name=f"live:{self.key}", key=self.key, symbol=ins.symbol, market=ins.symbol, venue=ins.venue, title=type(self.hub.venues[ins.venue]).title, level=ins.level, note=type(self.hub.venues[ins.venue]).note, t0=m.t0,
                                  instrument=dict(symbol=ins.symbol, tick=tick / ins.price_scale, qty_scale=q, unit="coins", currency=ins.quote)), choices=dict(strategies=FAMILIES, fees=FEE_CHOICES, queues=QUEUE_CHOICES[ins.level], limits=LIMITS), row=h)

    def _seconds(self, m: LiveMarket, i: int, j: int) -> dict[str, np.ndarray]:
        """One-second series i..j: the same definitions as in the historical session files. A second is complete when the next one has begun."""
        q, tick = m.ins.qty_scale, m.ins.tick
        if i == 0 or len(m.sample["px"]) > 64:
            for k in ("px", "sz", "x"):  # keep one block instead of thousands of small ones
                m.sample[k] = [np.concatenate(m.sample[k])] if m.sample[k] else []
        cols = 2 * _core.LiveMarket.LEVELS if hasattr(_core.LiveMarket, "LEVELS") else 20
        cat = lambda k, w: np.concatenate(m.sample[k])[i:j] if m.sample[k] else np.zeros((0, w))  # noqa: E731
        px, sz, x = cat("px", cols), cat("sz", cols) / q, cat("x", len(NAMES))
        first = int((m.sample_ts[0] - m.t0) // SEC) if m.sample_ts else 0
        f = m.per_s[first + i:first + j]
        out = dict(mid=(px[:, 0] + px[:, 10]) / 2 / tick, spread=(px[:, 10] - px[:, 0]) / tick, bq1=sz[:, 0], aq1=sz[:, 10], bq5=sz[:, :5].sum(1), aq5=sz[:, 10:15].sum(1), bq10=sz[:, :10].sum(1), aq10=sz[:, 10:].sum(1))
        out |= {k: x[:, NAMES.index(v)] for k, v in SERIES.items()}
        return out | {k: f[:, c] for c, k in enumerate(FLOWS)}

    # ---------------------------------------------------------------- news
    def news(self) -> dict | None:
        """Everything since the last call. None when the page needs a complete picture first."""
        m = self.market
        if m is None:
            return dict(type="gone", key=self.key)
        if self.fresh or m.count - self.start > AGAIN:
            return None
        with m.lock:
            t = m.clock()
            if self.count < m.log_from:
                self.fresh = True
                return None
            out: dict = dict(type="tick", now=int(m.now_ts() - m.t0), sent=t, wall=time.time_ns(), count=m.count, connected=m.connected, book=m.book_status, stale=m.stale, healthy=m.healthy, reason=m.norm.reason,
                             age_ms=(t - m.last_recv) / MS if m.last_recv else None, per_s=m.rates["events"].per_s(t), exchange=t + (m.clocks.offset_ns or 0))
            new = m.log.view[self.count - m.log_from:]
            if len(new):
                out["ev"] = dict(n=len(new), t=b64(new["ts"], "<f8"), kind=b64(new["kind"], "u1"), ref=b64(new["order"], "<u4"), px=b64(new["price"] // m.ins.tick, "<f8"), qty=b64(new["qty"], "<f8"))
                self.count = m.count
            n = max(0, len(m.sample_ts) - 1)
            if n > self.sec:
                out["seconds"] = {k: [None if not np.isfinite(z) else float(z) for z in v] for k, v in self._seconds(m, self.sec, n).items()}
                self.sec = n
            out["accounts"] = {k: a.view(m.ins.tick) for k, a in m.accounts.items()}
            if t - self.last_flow > 400 * MS:
                self.last_flow = t
                out["windows"] = m.windows(self.windows)
                a = m.accounts.get(self.account)
                out["why"] = a.why() if a else None
                out["q95"] = float(np.quantile(m.trade_sizes, 0.95)) if len(m.trade_sizes) > 20 else None
            slow = t - self.last_slow > SEC
            if slow:
                self.last_slow = t
                out["quality"] = m.quality()
                out["recorder"] = m.recorder.status() if m.recorder else None
                out["health"], self.health = m.monitor.since(self.health), m.monitor.n
                out["alerts"] = m.monitor.alerts.as_list(60)
                if m.monitor.model and m.monitor.model["at"] != self.model_at:
                    out["model"], self.model_at = m.monitor.model, m.monitor.model["at"]
                out["about"] = {k: a.about | dict(start=int(a.start - m.t0), limits=a.about.get("limits"), pace=m.monitor.pace(k), config_hash=paper_hash(a.config), commands=[dict(at=int(c["at"] - m.t0), op=c["op"]) for c in a.controls[-20:]]) for k, a in m.accounts.items()}
            a = m.accounts.get(self.account)
            r = None
            if a is not None and t - self.last_run > self.pause_ns and a.status != "WATCHING":
                self.last_run = t
                r = a.result()
                r = replace(r, extra=r.extra | dict(controls=list(a.controls)))
        if slow:
            out["watch"] = [x.row() for x in list(self.hub.markets.values())]
            out["feed"] = {k: v.health() for k, v in list(self.hub.venues.items())}
            out["system"] = self.hub.system() if isinstance(self.hub, LiveHub) else None
        if r is not None:  # outside the lock: the market does not wait for a picture of the account
            c = time.perf_counter_ns()
            out["run"] = account_pack(m, a, r)
            self.pause_ns = max(300 * MS, 10 * (time.perf_counter_ns() - c))  # a long account must not take the time of the market
        return out


def account_pack(m: LiveMarket, a: PaperAccount, r) -> dict:
    """The paper account in the form of an experiment, so that every screen about orders, queues and P&L can show it."""
    from ..metrics import attribution, compute_metrics
    from ..terminal.frames import experiment_text, order_set
    from ..terminal.export import experiment_card
    now = r.t1
    end = np.where(r.orders["ts_end"] > 0, r.orders["ts_end"], np.iinfo(np.int64).max)
    recent = np.flatnonzero(end >= now - ORDERS_S * SEC)[-4000:]
    idx = np.union1d(recent, r.fills["order"]).astype(np.int64)
    fills = r.fills.copy()
    fills["order"] = np.searchsorted(idx, r.fills["order"])
    sh = r.extra["shrinks"]
    sh = sh[np.isin(sh[:, 1], idx)].copy()
    sh[:, 1] = np.searchsorted(idx, sh[:, 1])
    small = replace(r, orders=r.orders[idx], fills=fills, extra=dict(shrinks=sh))
    small.__dict__["metrics"] = metrics = compute_metrics(r)
    x = r.extra["features"][idx]
    w = explain(small, small.orders["ts_decision"], x)
    text = experiment_text(a.label, small, w, m.t0, None, level=1)
    _, head, data = json.loads("[" + re.fullmatch(r"QL\.pack\((.*)\);\n", text, re.S)[1] + "]")
    rest = np.setdiff1d(np.arange(len(idx)), fills["order"])
    lat = r.config["latency"]
    rec = dict(id=a.label, created="", role="paper account", note=a.about.get("settings", ""), dataset=dict(name=m.ins.key, sha="live", events=m.count), window=[int(r.t0), int(r.t1)], strategy=a.family, latency=lat,
               latency_ms=sum(lat[k] for k in ("feed_ns", "decision_ns", "network_ns", "exchange_ns")) / MS, queue_model=a.about.get("queue", ""), seed=r.config["seed"], engine="live", config={k: v for k, v in r.config.items() if k != "controls"}, results=metrics, stats=r.stats, primary=True)
    return dict(account=a.label, number=b64(idx, "<u4"), exp=dict(head=head | dict(orders_total=len(r.orders)), b64=data), orders=packed(order_set(small, w, rest, r.instrument.tick, m.t0), rest=[], contrib=list(w["contrib"]), a=0, b=int(now - m.t0)),
                card=experiment_card(rec), parts=attribution(r), controls=[dict(at=int(c["at"] - m.t0), op=c["op"]) for c in r.extra["controls"][-40:]], digest=digest(r.fills))
