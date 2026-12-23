"""What the terminal loads, piece by piece.

A trading day has millions of messages and up to hundreds of thousands of quotes, of which a screen shows a few hundred. So there are
two kinds of data for one day:

  session/<view>        one-second series, depth map, regimes of the whole day
  exp/<run>             fills, P&L path and the orders that traded, whole day
  market/<view>/<k>     every message of window k, with the opening book of that window
  orders/<run>/<k>      our orders that lived in window k and did not trade

A view is a study and a day: "itch_MSFT" is its locked test day, "itch_MSFT@2025-12-10" another installed session. The static build
writes some of this to disk; the local server makes any other piece on request, from the same functions.
"""
from __future__ import annotations

import hashlib
import ctypes
import json
from collections import OrderedDict
from functools import cached_property
from threading import RLock, Thread

import numpy as np

from .. import _core
from ..data.adapters import load_dataset
from ..data.dataset import Cut, SEC
from ..data.markets import trading_window
from ..metrics import AS_HORIZON_MS, HORIZONS_MS, bucket_pnl
from ..research import analysis, hawkes
from ..research.demo import HOME as DEMO, NAME as DEMO_NAME, registry as demo_registry
from ..research.experiments import ROOT, Registry, engine_version, load_study
from ..research.fingerprint import trades_of
from ..research.study import FAMILIES
from ..sim import RunResult, run, traded_volume
from .explain import NAMES, explain
from .pack import pack_text

TAIL_S = 12  # shown after the session ends: the final flattening
MARGIN_S = 60  # events on both sides of a window, so that charts around the clock never run into its edge
EXCERPT_S = 360  # longest piece of a file of licensed data, margins included: the static build holds one per market
GRID_COLS, GRID_ROWS = 900, 120
BIG = 2_000_000  # messages per day
AIM = 60_000  # messages per window
EXACT = ("mid", "spread", "bq1", "aq1", "buy", "sell", "q_add", "q_cancel", "n_buy", "n_sell", "n_add", "n_cancel")  # integers or half ticks: stored as they are
LONG = 40_000  # P&L paths with more points are thinned to one per second


def home(name: str):
    return (DEMO / "results", demo_registry()) if name == DEMO_NAME else (ROOT / "results", Registry())


def give_back() -> None:
    """Return freed memory to the system. Without this the process keeps gigabytes that only one moment needed."""
    try:
        ctypes.CDLL(None).malloc_trim(0)
    except (AttributeError, OSError, TypeError):
        pass  # only on Linux with glibc


def config_hash(cfg: dict) -> str:
    return hashlib.sha256(json.dumps(cfg, sort_keys=True, default=float).encode()).hexdigest()[:12]


def window_seconds(events_per_s: float) -> int:
    """Length of an event window: a round number with at most AIM messages, but never less than half a minute."""
    return max([s for s in (60, 120, 180, 240, 300, 600, 900, 1200, 1800, 3600) if events_per_s * s <= AIM], default=30)


def short_floats(v: np.ndarray, bits: int = 13) -> np.ndarray:
    """Float32 with the last mantissa bits cleared: right to one part in 16,000, which no chart can show, and half the size on disk."""
    x = np.asarray(v, np.float32)
    n = 23 - bits
    u = x.view(np.uint32)
    return np.where(np.isfinite(x), ((u + (1 << (n - 1))) >> n << n).view(np.float32), x)


def market_text(name: str, events, ins, t0: int, a: int, b: int, level: int = 7, **info) -> str:
    """Event stream of [a, b] with the opening book as leading snapshot orders. Times are nanoseconds since t0."""
    ev = events.slice(a, b) if isinstance(events, _core.EventIndex) else _core.slice_events(events, a, b)
    x = _core.export_events(ev)
    tick = ins.tick
    half = np.any(x["price"][x["price"] > 0] % tick)
    unit = tick // 2 if half else tick
    if np.any(x["price"] % unit):
        unit = 1
    base = int(np.median(x["price"][x["price"] > 0]) // unit)
    px = np.where(x["price"] > 0, x["price"] // unit - base, 0)
    lead = int(np.searchsorted(ev["ts"], a))  # the opening book
    return pack_text(name, dict(
        dt=("f64", np.diff(ev["ts"], prepend=ev["ts"][0]).astype(float)), kind=("u8", x["kind"]), age=("u32", x["age"]), px=("f64", px.astype(float)), qty=("f64", x["qty"].astype(float)),
        late_event=("u32", x["late_event"]), late_place=("u32", x["late_place"])), start=int(ev["ts"][0] - t0) if len(ev) else 0, orders=x["orders"], lead=lead,
        base=base, unit=unit / tick, a=int(a - t0), b=int(b - t0), level=level, **info)


def expected_counts(t: np.ndarray, n: int, mu: float, alpha: float, beta: float) -> np.ndarray:
    """Events per second that a fitted Hawkes process expects, given the past: its intensity integrated over each second.
    A value sampled once per second would be useless, because the memory of these processes is often a millisecond."""
    k = np.clip(t.astype(int), 0, n - 1)
    fresh = np.bincount(k, np.exp(-beta * (k + 1 - t)), n)  # what is left at the end of the second of the kicks inside it
    left, out = 0.0, np.empty(n)
    keep = np.exp(-beta)
    counts = np.bincount(k, minlength=n)
    for i in range(n):
        end = left * keep + fresh[i]
        out[i] = mu + alpha / beta * (counts[i] - (end - left))
        left = end
    return out


def session_text(name: str, ds, doc: dict, t0: int, t1: int, level: int = 7) -> str:
    tick, q = ds.instrument.tick, ds.instrument.qty_scale
    ev = ds.window(t0, t1, warmup_s=600, tail_s=60)
    fts, _, fx = _core.feature_series(ev, doc["calibration"]["features"], tick, t0, t1 + SEC, SEC)
    n = len(fts)
    at = fts
    bts, px, qty = _core.book_series(ev, 10, SEC)
    i = np.maximum(np.searchsorted(bts, at, side="right") - 1, 0)
    px, qty = px[i], qty[i] / q
    f = lambda name: fx[:, NAMES.index(name)]  # noqa: E731
    real = (ev["flags"] & 3) == 0
    cell = np.clip((ev["ts"] - t0) // SEC, -1, n).astype(int)
    inside = (cell >= 0) & (cell < n) & real
    add = lambda m, w=None: np.bincount(cell[m & inside], None if w is None else w[m & inside], minlength=n)[:n]  # noqa: E731
    size = ev["qty"] / q
    trade = (ev["type"] == 4) | (ev["type"] == 5)
    first = np.r_[True, np.diff(ev["ts"]) > 0]  # one aggressive order can hit several resting ones
    cancels = _core.export_events(ev)["qty"] / q  # a stored size of 0 means "all of it"
    lo, hi = np.percentile(px[:, 0], 0.1), np.percentile(px[:, 10], 99.9)
    pad = 14 * tick
    span = max(1, (hi + pad - (lo - pad)) // tick)
    bin_ = tick * max(1, int(np.ceil(span / GRID_ROWS)))
    px0 = (lo - pad) // bin_ * bin_
    rows = int((hi + pad - px0) // bin_) + 1
    cols = min(GRID_COLS, n)
    g = _core.depth_grid(ev, t0, t0 + n * SEC, cols, int(px0), int(bin_), rows) / q
    peak = [float(x.max()) or 1.0 for x in g]
    grid = np.stack([np.sqrt(x / p) * 65535 for x, p in zip(g, peak)])
    grid = np.minimum((grid / 16).round() * 16, 65535)  # 4,096 steps of size are plenty for a map
    st = analysis.minute_state(Cut(ev, ds.instrument), t0, t1)  # the same events again, not a second copy of them
    sides = dict(bid=(px[:, 0] / tick, qty[:, :10]), ask=(px[:, 10] / tick, qty[:, 10:]))
    series = dict(mid=(px[:, 0] + px[:, 10]) / 2 / tick, spread=(px[:, 10] - px[:, 0]) / tick, bq1=qty[:, 0], aq1=qty[:, 10], bq5=qty[:, :5].sum(1), aq5=qty[:, 10:15].sum(1),
                  bq10=sides["bid"][1].sum(1), aq10=sides["ask"][1].sum(1), imb1=f("imb1"), imb5=f("imb5"), micro=f("micro_dev"), ofi=f("ofi_w1"), ofi_slow=f("ofi_w3"), timb=f("trade_imb_w1"),
                  vol=f("vol"), ret=f("ret_fast"), 
                  buy=add(trade & (ev["side"] < 0), size), sell=add(trade & (ev["side"] > 0), size), n_buy=add(trade & first & (ev["side"] < 0)), n_sell=add(trade & first & (ev["side"] > 0)),
                  n_add=add(ev["type"] == 1), n_cancel=add(ev["type"] == 2), q_add=add(ev["type"] == 1, size), q_cancel=add(ev["type"] == 2, cancels))
    flow = hawkes.streams(ev, t0, t0 + n * SEC)
    for kind in hawkes.STREAMS:
        p = doc["calibration"]["hawkes"][kind]
        series[f"k_{kind}"] = np.bincount(np.minimum(flow[kind].astype(int), n - 1), minlength=n)
        series[f"x_{kind}"] = expected_counts(flow[kind], n, p["mu"], p["alpha"], p["beta"])
    base = float(np.floor(series["mid"].min()))
    series["mid"] = series["mid"] - base  # float32 keeps half ticks exactly only near zero
    x = trades_of(ev, t0, t1)
    sizes = x["qty"] / q
    edges = np.geomspace(*np.maximum(np.quantile(sizes, (0.002, 0.999)) * (0.95, 1.05), 1e-6), 33) if len(sizes) > 1 else np.zeros(1)
    return pack_text(name, {k: ("f32", v if k in EXACT else short_floats(v)) for k, v in series.items()} | {"gridData": ("u16", grid)} | {f"min_{k}": ("f32", v) for k, v in st.items()},
                      n=n, mid_base=base, grid=dict(cols=cols, rows=rows, px0=px0 / tick, bin=bin_ / tick, peak=peak), regime_thresholds=doc["regime_thresholds"], level=level,
                     trades=dict(n=len(sizes), q95=float(np.quantile(sizes, 0.95)) if len(sizes) else None, edges=edges.tolist(), count=np.histogram(sizes, edges)[0].tolist() if len(edges) > 1 else [], buys=int(x["buy"].sum())))


def order_set(r: RunResult, w: dict, idx: np.ndarray, tick: int, t0: int) -> dict:
    """Orders `idx` of a run with everything that explains them. `o_id` is the number of the order in the whole session."""
    o = r.orders[idx]
    W = lambda k: w[k][idx]  # noqa: E731
    rel = lambda v: np.where(v > 0, v - t0, np.nan).astype(float)  # noqa: E731
    sh = r.extra["shrinks"]
    sh = sh[np.isin(sh[:, 1], idx)]
    return dict(
        o_id=("u32", idx),
        r_t=("f64", (sh[:, 0] - t0).astype(float)), r_order=("u32", np.searchsorted(idx, sh[:, 1])), r_qty=("f64", sh[:, 2].astype(float)),
        o_decide=("f64", rel(o["ts_decision"])), o_send=("f64", rel(o["ts_send"])), o_arrive=("f64", rel(o["ts_arrive"])), o_end=("f64", rel(o["ts_end"])), o_fill=("f64", rel(o["ts_first_fill"])),
        o_px=("f64", (o["price"] // tick).astype(float)), o_qty=("f64", o["qty"].astype(float)), o_done=("f64", o["filled"].astype(float)), o_side=("i32", o["side"]), o_status=("u8", o["status"]), o_aggr=("u8", o["aggressive"]),
        o_join=("u8", o["joined_touch"]), o_ahead0=("f64", o["ahead0"]), o_ahead1=("f64", o["ahead_end"]), o_behind1=("f64", o["behind_end"]), o_exec=("f64", o["executed_ahead"]), o_cancel=("f64", o["cancelled_ahead"]),
        o_mid=("f64", o["mid_decision"]), o_mid2=("f64", o["mid_arrive"]), o_res=("f64", (o["reservation"] * 4096).round() / 4096), o_half=("f64", (o["half_spread"] * 4096).round() / 4096), o_sigma=("f32", short_floats(o["sigma"])), o_imb=("f32", short_floats(o["imb1"])), o_spread=("f32", o["spread"]),
        o_pfill=("f32", short_floats(o["p_fill"])), o_pos=("f64", o["pos_known"].astype(float)),
        **{f"w_{k}": ("f32", short_floats(W(k))) for k in ("signal", "skew", "base", "vol", "flow", "target")},
        w_contrib=("f32", short_floats(np.stack([v[idx] for v in w["contrib"].values()], 1)) if w["contrib"] else np.zeros((len(o), 0))))


def experiment_text(name: str, r: RunResult, w: dict, t0: int, checks: list | None, level: int = 7) -> str:
    ins, fl = r.instrument, r.fills
    tick, q, tv = ins.tick, ins.qty_scale, ins.tick_value
    rel = lambda v: np.where(v > 0, v - t0, np.nan).astype(float)  # noqa: E731
    eq = r.equity
    keep = eq["ts"] <= max(r.t1, int(fl["ts"].max()) if len(fl) else 0) + TAIL_S * SEC
    eq = eq[keep]
    net = eq["cash"] + eq["pos"] / q * eq["mid"] * tv - eq["fees"] - eq["impact"]
    quoting = (eq["ts"] < r.t1) & (eq["reservation"] > 0)
    # --- per fill: the same split of P&L as metrics.attribution, before summing
    last = float(r.equity[-1]["mid"])
    mk = fl["maker"] == 1
    unit = fl["side"] * (fl["qty"] / q) * tv
    mh = r.mids_after[:, HORIZONS_MS.index(AS_HORIZON_MS)]
    mh = np.where(np.isnan(mh), last, mh)
    edge = unit * (fl["mid_pre"] - fl["price"])
    parts = dict(spread=np.where(mk, edge, 0), slip=np.where(mk, 0, edge), adverse=np.where(mk, unit * (mh - fl["mid_pre"]), 0), inventory=unit * (last - np.where(mk, mh, fl["mid_pre"])), fee=-fl["fee"], impact=-fl["impact"])
    if abs(sum(v.sum() for v in parts.values()) - r.metrics["pnl_net"]) > 1e-6 * max(1.0, abs(r.metrics["pnl_net"])):
        raise AssertionError(f"{name}: fill-level attribution does not add up to the net P&L")
    if len(eq) > LONG:
        k = np.flatnonzero(np.r_[np.diff((eq["ts"] - t0) // SEC) > 0, True])
        eq, net, quoting = eq[k], net[k], quoting[k]
    idx = np.unique(fl["order"]).astype(np.int64)
    local = np.searchsorted(idx, fl["order"])
    arrays = order_set(r, w, idx, tick, t0) | dict(
        f_t=("f64", rel(fl["ts"])), f_order=("u32", local), f_px=("f64", fl["price"]), f_qty=("f64", fl["qty"].astype(float)), f_side=("i32", fl["side"]), f_maker=("u8", fl["maker"]), f_reason=("u8", fl["reason"]),
        f_mid0=("f64", fl["mid_pre"]), f_mid1=("f64", fl["mid_post"]), f_pos=("f64", fl["pos_after"].astype(float)), f_age=("f64", fl["age_ns"].astype(float)), f_after=("f32", r.mids_after - fl["price"][:, None] if len(fl) else r.mids_after),
        **{f"p_{k}": ("f64", v) for k, v in parts.items()},
        e_t=("f64", (eq["ts"] - t0).astype(float)), e_net=("f64", net), e_pos=("f64", eq["pos"] / q), e_mid=("f64", eq["mid"]), e_res=("f64", np.where(quoting, eq["reservation"], np.nan)), e_alpha=("f32", eq["alpha"]),
        e_bid=("f64", np.where(eq["our_bid"] > 0, eq["our_bid"] / tick, np.nan)), e_ask=("f64", np.where(eq["our_ask"] > 0, eq["our_ask"] / tick, np.nan)), minute=("f64", bucket_pnl(r, 60)))
    return pack_text(name, arrays, contrib=list(w["contrib"]), horizons_ms=list(HORIZONS_MS), t0=int(r.t0 - t0), t1=int(r.t1 - t0), orders_total=len(r.orders), checks=checks or [], level=level)


def orders_text(name: str, ev: np.ndarray, r: RunResult, w: dict, t0: int, a: int, b: int, level: int = 7, rest: list | None = None) -> str:
    """Orders that lived between a and b and did not trade (those that did are in the experiment itself)."""
    o = r.orders
    end = np.where(o["ts_end"] > 0, o["ts_end"], np.iinfo(np.int64).max)
    idx = np.flatnonzero((o["ts_decision"] <= b) & (end >= a) & ~np.isin(np.arange(len(o)), r.fills["order"]))
    return pack_text(name, order_set(r, w, idx, r.instrument.tick, t0), rest=resting_at(ev, r, a) if rest is None else rest, contrib=list(w["contrib"]), a=int(a - t0), b=int(b - t0), level=level)


def resting_at(ev: np.ndarray, r: RunResult, a: int) -> list:
    """[order number, size ahead] of our orders that already rest when the exported events begin at `a`. The browser sees the queue
    at that moment, but not who arrived before whom."""
    old = np.flatnonzero((r.orders["ts_arrive"] < a) & (r.orders["ts_arrive"] > 0) & ((r.orders["ts_end"] >= a) | (r.orders["ts_end"] <= 0)))
    if not len(old):
        return []
    s = _core.ReplaySession(ev, r.config)
    s.go(int(np.searchsorted(ev["ts"], a)))
    return [[int(rec), float(ahead)] for _, _, _, ahead, _, rec in s.state(1)["ours"]]


def replay_checks(ev: np.ndarray, r: RunResult, a: int, b: int, n: int = 24) -> list:
    """Engine state at a few moments. The browser test compares its own replay with these: book, our queue positions, position."""
    tick = r.instrument.tick
    s = _core.ReplaySession(ev, r.config)  # only forward: checkpoints of a run with a million orders would fill the memory
    live = r.orders[(r.orders["ts_end"] > r.orders["ts_arrive"] + 1000) & (r.orders["ts_arrive"] > a) & (r.orders["ts_end"] < b)]
    when = np.unique(np.linspace(a + SEC, min(b, r.t1), n).astype(np.int64)) if len(live) == 0 else np.sort(((live["ts_arrive"] + live["ts_end"]) // 2)[np.linspace(0, len(live) - 1, n).astype(int)])
    out = []
    for t in when:
        if t < s.state(1)["ts"]:
            continue
        s.seek(int(t))
        x = s.state(5)
        # orders that arrive between the last event and t are applied by the engine only with the next event: skip those moments
        nxt = int(ev["ts"][min(x["i"], len(ev) - 1)])
        if np.any((r.orders["ts_arrive"] >= x["ts"]) & (r.orders["ts_arrive"] < nxt)) or np.any((r.orders["ts_end"] >= x["ts"]) & (r.orders["ts_end"] < nxt)):
            continue
        out.append([int(x["ts"] - r.t0), [[p / tick, float(q)] for p, q, _ in x["bids"]], [[p / tick, float(q)] for p, q, _ in x["asks"]],
                    [[sd, p / tick, float(rem), float(ah), float(bh)] for sd, p, rem, ah, bh, _ in x["ours"]], float(x["pos"])])
    return out



# ----------------------------------------------------------------- views
class View:
    """One study on one installed day, with its engine runs. Runs are made when asked for and the latest few are kept."""

    def __init__(self, key: str):
        self.key = key
        self.name, _, self.day = key.partition("@")
        self.home, self.reg = home(self.name)
        self.doc = load_study(self.home / f"{self.name}.json")
        self.ds = load_dataset(self.name)
        self.lock, self.runs = RLock(), OrderedDict()
        self.test = not self.day
        if self.test:
            self.t0, self.t1 = self.doc["split"]["test"]
        else:
            if not hasattr(self.ds, "days") or self.day not in self.ds.days:
                raise FileNotFoundError(f"{self.name} has no session {self.day}")
            self.t0, self.t1 = trading_window(self.ds, self.ds.days.index(self.day))
        self.end = self.t1 + TAIL_S * SEC

    @cached_property
    def events(self) -> np.ndarray:
        return self.ds.window(self.t0, self.t1)

    @cached_property
    def index(self) -> _core.EventIndex:
        """Any window of the day in milliseconds, whatever the size of the day."""
        return _core.EventIndex(self.events)

    def quick(self) -> _core.EventIndex | None:
        """The index when it is ready. The first window does not wait for it: it is cut directly while the index is made."""
        if "index" not in self.__dict__:
            if getattr(self, "_making", None) is None:
                self.events
                self._making = Thread(target=lambda: self.index, daemon=True)
                self._making.start()
            return None
        return self.index

    @property
    def free(self) -> bool:
        """Does a build for this computer hold several windows? Recorded coins and the synthetic market, yes; days of Nasdaq, one short
        window. Nothing of either is in the public build, see export.build(public=True)."""
        return self.ds.synthetic or self.ds.instrument.unit == "coins"

    @cached_property
    def window_s(self) -> int:
        s = window_seconds(len(self.events) / ((self.t1 - self.t0) / SEC))
        return s if self.free else min(s, EXCERPT_S - 2 * MARGIN_S)

    @property
    def windows(self) -> int:
        return -(-(self.end - self.t0) // (self.window_s * SEC))

    def bounds(self, k: int) -> tuple[int, int]:
        """Events of window k reach a minute into its neighbors."""
        if not 0 <= k < self.windows:
            raise FileNotFoundError(f"{self.key} has windows 0 to {self.windows - 1}")
        a = self.t0 + k * self.window_s * SEC
        return max(self.t0, a - MARGIN_S * SEC), min(self.end, a + (self.window_s + MARGIN_S) * SEC)

    # ----------------------------------------------------------------- runs
    def ids(self) -> dict[str, str]:
        """Family (or baseline-family) -> name of the run. On the test day these are registered experiments."""
        t = self.doc["test"]
        if self.test:
            return {f: t["experiments"][f] for f in FAMILIES} | {f"baseline {f}": x["experiment"] for f, x in t.get("baseline", {}).items()}
        return {f: f"{self.key}~{f}" for f in FAMILIES} | ({f"baseline {f}": f"{self.key}~baseline-{f}" for f in FAMILIES} if t.get("baseline") else {})

    @cached_property
    def volume(self) -> int:
        return traded_volume(self.events, self.t0, self.t1)

    def config(self, rid: str) -> dict:
        if self.test:
            return self.reg.load(rid)["config"]
        f = rid.split("~")[1]
        t = self.doc["test"]
        return self.reg.load(t["baseline"][f.removeprefix("baseline-")]["experiment"] if f.startswith("baseline-") else t["experiments"][f])["config"]

    def outcome(self, rid: str) -> list:
        """[record, run, explained quotes or None]. A registered experiment must come out exactly as recorded, or this raises."""
        with self.lock:
            if rid in self.runs:
                self.runs.move_to_end(rid)
                return self.runs[rid]
            if rid not in self.ids().values():
                raise FileNotFoundError(f"unknown run {rid}")
            cfg = self.config(rid)
            # The engine notes the features behind each of our orders and our resting orders at every window while it runs. Working
            # them out afterwards would need the features of every market event, which are gigabytes on a large day.
            notes = dict(keep_features=True, marks=[self.bounds(k)[0] for k in range(self.windows)])
            r = run(self.ds, cfg | notes, self.t0, self.t1, events=self.events, volume=self.volume)
            r.extra["windows"] = self.windows
            if self.test:
                rec = self.reg.load(rid)
                same(rec, r, self.reg)
            else:
                f = rid.split("~")[1]
                s = self.doc["split"]
                role = "training session" if s["train"][0] == self.t0 else "validation session" if s["validation"][0] == self.t0 else "development session"
                rec = dict(id=rid, created=self.doc["created"], role=role, note="run again for display with the frozen settings; not a registered experiment", dataset=dict(name=self.name, sha=self.ds.day(self.day).sha), window=[self.t0, self.t1],
                           strategy=f.removeprefix("baseline-"), latency=cfg["latency"], latency_ms=self.doc["latency_ms"], queue_model="fifo", seed=cfg["seed"], engine=engine_version(), config=cfg, results=r.metrics, stats=r.stats, primary=f == self.doc["primary"])
            self.runs[rid] = [rec, r, None]
            while len(self.runs) > (2 if len(self.events) > BIG else 5):
                self.runs.popitem(last=False)
            return self.runs[rid]

    def result(self, rid: str) -> tuple[dict, RunResult, dict]:
        """(record, run, explained quotes)."""
        with self.lock:
            out = self.outcome(rid)
            if out[2] is None:
                if len(self.events) > BIG:  # a large day has millions of orders: only the latest runs keep their explanations
                    for x in list(self.runs.values())[:-2]:
                        x[2] = None
                r = out[1]
                f = r.extra.pop("order_features", None)
                if f is None:  # explained before, and forgotten since
                    f = run(self.ds, self.config(rid) | dict(keep_features=True), self.t0, self.t1, events=self.events, volume=self.volume).extra["order_features"]
                out[2] = explain(r, r.orders["ts_decision"], f)
                del f
                give_back()
            return tuple(out)

    def resting(self, r: RunResult, k: int) -> list | None:
        """[order number, size ahead] of our orders that rest when window k begins, as the engine noted them. See `resting_at`."""
        if "windows" not in r.extra:
            return None
        return [[int(i), float(a)] for j, i, a in r.extra.get("at_marks", ()) if j == k]

    # --------------------------------------------------------------- pieces
    def text(self, kind: str, rid: str = "", k: int = 0, level: int = 7, near: tuple | None = None) -> str:
        """One data file, exactly as it stands on disk in the static build. `near`: also store engine states for the browser tests, some of them inside this window."""
        if kind == "session":
            return session_text(f"session/{self.key}", self.ds, self.doc, self.t0, self.t1, level)
        if kind == "market":
            a, b = self.bounds(k)
            i = self.quick()
            before = i.before if i is not None else lambda t: int(np.searchsorted(self.events["ts"], t))
            n0 = before(self.t0)
            return market_text(f"market/{self.key}/{k}", self.events if i is None else i, self.ds.instrument, self.t0, a, b, level, k=k, first=before(a) - n0, total=before(self.end) - n0)
        rec, r, w = self.result(rid)
        if kind == "orders":
            return orders_text(f"orders/{rid}/{k}", self.events, r, w, self.t0, *self.bounds(k), level, self.resting(r, k))
        if kind == "exp":
            checks = replay_checks(self.events, r, self.t0, self.end) + (replay_checks(self.events, r, *near, n=12) if near else []) if near is not None else None
            return experiment_text(f"exp/{rid}", r, w, self.t0, checks, level)
        raise FileNotFoundError(kind)

    def meta(self) -> dict:
        """What the page needs to know before it loads anything of this view."""
        ins, i = self.ds.instrument, self.ids()
        return dict(name=self.key, study=self.name, day=self.day or None, symbol=ins.symbol.upper(), instrument=dict(symbol=ins.symbol.upper(), tick=ins.tick_value, qty_scale=ins.qty_scale, unit=ins.unit, currency=ins.currency),
                    day_clock=self.doc["day_clock"], t0=int(self.t0), t1=int(self.t1), primary=self.doc["primary"], experiments=i, window_s=self.window_s, windows=self.windows)


def same(rec: dict, r: RunResult, reg: Registry) -> None:
    """Insist that a run equals its record, byte for byte."""
    from ..regression import ARRAYS, digest
    if "digest" in rec:
        bad = [k for k in ARRAYS if digest(getattr(r, k)) != rec["digest"][k]]
    else:
        s = reg.series(rec["id"])
        bad = [k for k in ARRAYS if getattr(r, k).tobytes() != s[k].tobytes()]
    if bad:
        raise AssertionError(f"{rec['id']} does not reproduce: {', '.join(bad)} differ from the record")
