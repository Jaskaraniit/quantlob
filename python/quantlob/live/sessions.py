"""Recorded live sessions: list them, open them as datasets, replay them, and hold the replay against what was seen live.

    raw messages --same normalizer--> market tape  (must be the recorded tape, byte for byte)
    market tape --historical engine--> book, features, trades per second  (must be the numbers computed live)
    market tape + commands --historical engine--> orders, fills, P&L  (must be the paper account, byte for byte)
"""
from __future__ import annotations

import json
import time
from dataclasses import replace
from functools import cached_property, lru_cache
from pathlib import Path

import numpy as np

from .. import _core
from ..data.dataset import EVENT_DTYPE, EXECUTE, SEC, TRADE, Dataset, Instrument
from ..sim import HORIZONS_NS, RunResult
from . import recorder
from .normalize import Normalizer
from .paper import replay
from .venues import VENUES

ARRAYS = ("orders", "fills", "equity", "mids_after")
NAMES = list(_core.feature_names)
AUDIT = "Exchange snapshot"


class Session:
    """One folder below data/live."""

    def __init__(self, sid: str, home: Path | None = None):
        self.folder = Path(home or recorder.HOME) / sid
        if "/" in sid or ".." in sid or not (self.folder / "session.json").exists():
            raise FileNotFoundError(f"unknown live session {sid}")
        self.id, self.info = sid, json.loads((self.folder / "session.json").read_text())

    @cached_property
    def dataset(self) -> Dataset:
        ds = Dataset.load(self.folder / "events.npy")
        return replace(ds, name=f"live_{self.id}")

    @cached_property
    def samples(self) -> dict[str, np.ndarray]:
        with np.load(self.folder / "samples.npz") as z:
            return dict(z)

    @cached_property
    def meta(self) -> np.ndarray:
        return np.load(self.folder / "meta.npy")

    @cached_property
    def papers(self) -> list[dict]:
        return json.loads((self.folder / "paper.json").read_text())

    def paper(self, i: int) -> dict[str, np.ndarray]:
        with np.load(self.folder / "paper.npz") as z:
            return {k: z[f"{i}_{k}"] for k in (*ARRAYS, "features")}

    def paper_run(self, i: int) -> RunResult:
        """The account as it was recorded."""
        p, a = self.papers[i], self.paper(i)
        ds = self.dataset
        ev = ds.events
        m = (ev["ts"] >= p["start"]) & np.isin(ev["type"], (EXECUTE, TRADE))
        return RunResult(p["config"] | dict(controls=p["controls"]), ds.instrument, *(a[k] for k in ARRAYS), dict(rejects=int((a["orders"]["status"] == 3).sum()), late_cancels=0), float(ev["qty"][m].sum()) / ds.instrument.qty_scale, p["start"], max(p["end"], p["start"] + SEC),
                         {"features": a["features"], "shrinks": np.zeros((0, 3), np.int64)})


def sessions(home: Path | None = None) -> list[dict]:
    out = []
    for f in Path(home or recorder.HOME).glob("*/session.json"):
        d = json.loads(f.read_text())
        out.append({k: d.get(k) for k in ("id", "venue", "symbol", "level", "status", "began", "ended", "events", "lines", "size", "accounts", "t0", "t1")} | dict(compared=_verdict(f.parent), report=(f.parent / "report.pdf").exists(), models=(f.parent / "model.json").exists()) | (summary(str(f), f.stat().st_mtime) if d.get("status") == "complete" else {}))
    return sorted(out, key=lambda d: d["began"] or 0, reverse=True)


@lru_cache(maxsize=512)
def summary(path: str, changed: float) -> dict:
    """What the session manager shows next to a recording and what takes a moment to work out: the paper accounts and the data quality.
    `changed`: time stamp of the file, so that a new version is read again."""
    from .deploy import paper_hash
    folder = Path(path).parent
    d = json.loads(Path(path).read_text())
    ps = json.loads((folder / "paper.json").read_text()) if (folder / "paper.json").exists() else []
    rows = []
    if ps:
        tv = d.get("tick_value") or json.loads((folder / "events.json").read_text())["instrument"]
        scale, q = tv["price_scale"], tv["qty_scale"]
        with np.load(folder / "paper.npz") as z:
            for i, p in enumerate(ps):
                e = z[f"{i}_equity"][-1]
                mid = float(e["mid"])
                rows.append(dict(label=p["label"], config_hash=paper_hash(p["config"]), settings=(p.get("about") or {}).get("settings"), queue=(p.get("about") or {}).get("queue"), orders=len(z[f"{i}_orders"]), fills=len(z[f"{i}_fills"]), status=p["status"], reason=p["reason"],
                                 net=float(e["cash"] + e["pos"] / q * mid * tv["tick"] / scale - e["fees"] - e["impact"])))
    k = d.get("quality") or {}
    bad = {n: k[n] for n in ("gaps", "trade_gaps", "duplicates", "malformed", "invalid", "stale", "unknown", "resyncs") if k.get(n)}
    return dict(papers=rows, issues=bad, code_hash=d.get("live_code"), engine=d.get("engine"), tape_sha=d.get("tape_sha"), raw_sha=d.get("raw_sha"), alerts=len(d.get("alerts") or []))


def _verdict(folder: Path) -> str | None:
    p = folder / "compare.json"
    return json.loads(p.read_text())["verdict"] if p.exists() else None


TRASH = ".trash"


def discard(sid: str, confirm: str, home: Path | None = None) -> dict:
    """Take a recording out of the list. Only a folder of a finished recording below data/live, only when its name was typed again, and
    it is moved to data/live/.trash, not erased: `restore` brings it back. Source data of the studies are never touched."""
    base = Path(home or recorder.HOME).resolve()
    s = Session(sid, base)  # refuses names that lead elsewhere
    if confirm != sid:
        raise ValueError("type the name of the recording to confirm")
    if s.info.get("status") == "recording" and recorder.in_use(s.folder):
        raise ValueError("this recording is still running; end it first")
    if s.folder.is_symlink() or s.folder.resolve().parent != base:
        raise ValueError("this is not a recording of this terminal")
    to = base / TRASH / f"{sid}.{time.time_ns()}"
    to.parent.mkdir(exist_ok=True)
    s.folder.rename(to)
    return dict(id=sid, kept_as=f"data/live/{TRASH}/{to.name}")


def discarded(home: Path | None = None) -> list[dict]:
    base = Path(home or recorder.HOME) / TRASH
    return [dict(id=f.name.rsplit(".", 1)[0], name=f.name, at=int(f.name.rsplit(".", 1)[1]), bytes=sum(x.stat().st_size for x in f.iterdir())) for f in sorted(base.glob("*.*"), reverse=True)] if base.exists() else []


def restore(name: str, home: Path | None = None) -> dict:
    base = Path(home or recorder.HOME)
    f = base / TRASH / name
    sid = name.rsplit(".", 1)[0]
    if "/" in name or ".." in name or not f.is_dir():
        raise FileNotFoundError(f"nothing of this name was put aside: {name}")
    if (base / sid).exists():
        raise ValueError(f"{sid} exists already")
    f.rename(base / sid)
    return dict(id=sid)


def _rebuild(folder: Path, cls, symbol: str, begin: list) -> dict:
    """A crash leaves the files at different moments. The raw messages are the truth: the tape is made from them again, and what had
    been written of it before the crash must be its beginning."""
    ev, meta = np.fromfile(folder / "events.part", EVENT_DTYPE), np.fromfile(folder / "meta.part", recorder.META)
    _, began, state, cut = begin
    norm = cls.normalizer(cls.__new__(cls), symbol)
    before = ev[ev["ts"] < cut]
    norm.restore(state, _core.slice_events(before, cut, cut - 1))
    lines = recorder.read_lines(folder)
    next(lines)
    made, recv, line = feed_raw(norm, lines)
    disk = ev[len(before):]
    n = min(len(disk), len(made))
    out = np.zeros(len(before) + len(made), recorder.META)
    out["recv"], out["line"] = np.concatenate([np.full(len(before), began, np.int64), recv]), np.concatenate([np.zeros(len(before), np.int64), line])
    np.concatenate([before, made]).tofile(folder / "events.part")
    out.tofile(folder / "meta.part")
    return dict(events=len(made), on_disk=len(disk), compared=n, different=int((disk[:n] != made[:n]).sum()), meta_on_disk=len(meta))


def recover(home: Path | None = None, active: tuple = ()) -> list[str]:
    """Recordings that were cut off (power, crash) still hold everything that reached the disk. Turn them into sessions."""
    out = []
    for f in sorted(Path(home or recorder.HOME).glob("*/session.json")):
        d, folder = json.loads(f.read_text()), f.parent
        if d.get("status") != "recording" or folder.name in active or recorder.in_use(folder):
            continue
        begin = next(recorder.read_lines(folder), None)
        size = (folder / "events.part").stat().st_size if (folder / "events.part").exists() else 0
        if begin is None or size < 40:
            f.write_text(json.dumps(d | dict(status="empty")))
            continue
        cls = VENUES[d["venue"]]
        i = cls.instrument(d["symbol"])
        kept = _rebuild(folder, cls, d["symbol"], begin) if size // EVENT_DTYPE.itemsize >= d.get("before", 0) else dict(events=0)  # no book to start from
        if not kept["events"]:
            f.write_text(json.dumps(d | dict(status="empty")))
            continue
        ins = Instrument(i.symbol, i.tick, i.price_scale, i.qty_scale, 1, i.quote, "coins")
        recorder.seal(folder, ins, d["venue"], {}, [], d | dict(cut=begin[3], ended=None, recovered=kept, level=i.level, quality={}, latency={}, incidents=[], audits=[]))
        out.append(folder.name)
    return out


# ------------------------------------------------------------------- raw -> tape
def feed_raw(norm: Normalizer, lines) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Give a normalizer the recorded inputs in their order. Returns (events, receive times, number of the raw line)."""
    ev, rc, ln = [], [], []
    for i, x in enumerate(lines, 1):
        kind, t = x[0], x[1]
        if kind == "data":
            norm.message(t, json.loads(x[2]))
        elif kind == "snapshot":
            norm.snapshot(x[3], t, json.loads(x[2]))
        elif kind == "advance":
            norm.flush(t)
            norm.advance(x[2])
        elif kind == "open":
            norm.opened(t)
        elif kind == "close":
            norm.closed(t, x[2])
        elif kind == "bad":
            norm.malformed(t)
        elif kind == "invalidate":
            norm.invalidate(t, x[2])
        elif kind == "end":
            norm.flush(t, True)
        a, b = norm.take()
        if len(a):
            ev.append(a)
            rc.append(b)
            ln.append(np.full(len(a), i, np.int64))
    return (np.concatenate(ev), np.concatenate(rc), np.concatenate(ln)) if ev else (*norm.take(), np.zeros(0, np.int64))


def normalize_again(s: Session) -> tuple[np.ndarray, Normalizer, int]:
    """The market tape after the start of the recording, made again from the raw messages."""
    lines = recorder.read_lines(s.folder)
    kind, _, state, cut = next(lines)
    if kind != "begin":
        raise ValueError("the raw file does not start with an opening state")
    cls = VENUES[s.info["venue"]]
    norm = cls.normalizer(cls.__new__(cls), s.info["symbol"])
    norm.restore(state, _core.slice_events(s.dataset.events, cut, cut - 1))
    return feed_raw(norm, lines)[0], norm, cut


# --------------------------------------------------------------- live vs replay
def compare(s: Session, log=lambda *a: None) -> dict:
    """Everything that was computed live, computed again from the files. Differences are listed, not averaged away."""
    t = time.perf_counter()
    ds, ins, rows = s.dataset, s.dataset.instrument, []
    ev = ds.events

    def add(name: str, live, again, worst: float, n: int, bad: int, unit: str = "", what: str = "", ok: bool | None = None, first: dict | None = None) -> None:
        """`first`: the first difference, with its moment and both values."""
        rows.append(dict(metric=name, live=live, replay=again, worst=float(worst), compared=int(n), different=int(bad), unit=unit, what=what, status="ok" if (bad == 0 if ok is None else ok) else "bad", first=first if bad else None))

    # 1. raw messages -> tape
    if s.info["tape_sha"] != ds.sha:
        add("Market tape, hash", s.info["tape_sha"], ds.sha, 1, 1, 1, what="The file is not the one that was recorded")
    fresh, norm, cut = normalize_again(s)
    old = ev[ev["ts"] >= cut]
    same = len(fresh) == len(old) and fresh.tobytes() == old.tobytes()
    add("Market tape from raw messages", len(old), len(fresh), 0 if same else 1, len(old), 0 if same else max(1, abs(len(fresh) - len(old)), int((fresh[:len(old)] != old[:len(fresh)]).sum())), "events", "All received messages went through the normalizer again", first=_first(old, fresh))
    q0, q1 = s.info["quality"], norm.q.as_dict()
    keys = [k for k in q1 if k in q0 and k not in ("crossed", "locked", "events", "unconfirmed", "confirmed")]
    if keys:
        add("Data-quality counters", sum(q0[k] for k in keys), sum(q1[k] for k in keys), 0, len(keys), sum(q0[k] != q1[k] for k in keys), "counts", "Gaps, duplicates, malformed, stale and late messages, snapshots")
    log("tape")

    # 2. tape -> market state, once per second, with the tools of the historical studies
    tick, q = ins.tick, ins.qty_scale
    if (kept := s.info.get("recovered")):
        add("Tape on disk at the crash", kept["on_disk"], kept["events"], kept["different"], kept["compared"], kept["different"], "events", "What had been written before the crash, against the tape made from the raw messages")
        return _finish(s, rows, [], t)
    x = s.samples
    keep = x["at"] <= ev["ts"][-1]
    at = x["at"][keep]
    feats = dict(windows=[10, 50, 100, 500])
    r = _core.LiveMarket(feats, tick)
    got = r.feed(ev)
    g = {k: got[k] for k in ("at", "px", "sz", "x")}
    if len(at):
        i = np.searchsorted(g["at"], at)
        have = (i < len(g["at"])) & (g["at"][np.minimum(i, len(g["at"]) - 1)] == at)
        i = i[have]
        a = {k: x[k][keep][have] for k in ("px", "sz", "x")}
        b = {k: g[k][i] for k in ("px", "sz", "x")}
        n = len(i)

        def num(name, u, v, unit, tol=0.0, what=""):
            d = np.abs(np.asarray(u, float) - np.asarray(v, float))
            j = np.flatnonzero(d > tol)
            add(name, float(np.mean(u)) if n else None, float(np.mean(v)) if n else None, d.max(initial=0.0), n, len(j), unit, what, first=dict(ts=int(at[have][j[0]]), field=name, live=float(np.asarray(u)[j[0]]), replay=float(np.asarray(v)[j[0]])) if len(j) else None)
        same = (a["px"] == b["px"]).all(1) & (a["sz"] == b["sz"]).all(1)
        j = np.flatnonzero(~same)
        def level(j):  # which price or size is the first that differs
            for k, name in (("px", "price"), ("sz", "size")):
                if len(c := np.flatnonzero(a[k][j] != b[k][j])):
                    return dict(ts=int(at[have][j]), field=f"{name} of {'bid' if c[0] < 10 else 'ask'} level {c[0] % 10 + 1}", live=float(a[k][j][c[0]]), replay=float(b[k][j][c[0]]))
        add("Book state, ten levels a side", n, int(same.sum()), 0 if not len(j) else 1, n, len(j), "seconds", "Every price and size of the ten best levels, exactly", first=level(j[0]) if len(j) else None)
        mid = lambda z: (z["px"][:, 0] + z["px"][:, 10]) / 2 / tick  # noqa: E731
        num("Mid price", mid(a), mid(b), "ticks", what="At every full second")
        num("Spread", (a["px"][:, 10] - a["px"][:, 0]) / tick, (b["px"][:, 10] - b["px"][:, 0]) / tick, "ticks")
        num("Depth, ten levels", a["sz"].sum(1) / q, b["sz"].sum(1) / q, "units", 1e-9)
        for name, k in (("Order book imbalance", "imb1"), ("Imbalance, five levels", "imb5"), ("Microprice", "micro_dev"), ("Order flow imbalance (OFI)", "ofi_w1"), ("Trade imbalance", "trade_imb_w1"), ("Volatility", "vol"), ("Traded volume rate", "volume_rate")):
            num(name, a["x"][:, NAMES.index(k)], b["x"][:, NAMES.index(k)], "", 1e-9)
        # second, independent way for the same numbers: the functions behind every historical series
        ts, m2, _ = _core.feature_series(ev, feats, tick, int(at[0]), int(at[-1]) + 1, SEC)
        j = np.isin(ts, at[have])
        k = np.isin(at[have], ts)
        d = np.abs(m2[j] - mid(a)[k])
        add("Mid price, second method", float(mid(a)[k].mean()) if k.any() else None, float(m2[j].mean()) if j.any() else None, d.max(initial=0.0), int(j.sum()), int((d > 0).sum()), "ticks", "feature_series(), the function behind the historical series")
    log("state")

    # 3. flow per second
    t0 = int(x["t0"][0]) + int(x["first"][0]) * SEC
    fl = x["flow"]
    cell = (ev["ts"] - t0) // SEC
    hit = np.isin(ev["type"], (EXECUTE, TRADE)) & ((ev["flags"] & 3) == 0) & (cell >= 1) & (cell < len(fl) - 1) & (ev["ts"] >= cut)
    size = ev["qty"] / q
    whole = slice(1, max(1, len(fl) - 1))  # the first and the last second are cut by the recording
    for name, col, side in (("Aggressive buying", 0, -1), ("Aggressive selling", 1, 1)):
        m = hit & (ev["side"] == side)
        v = np.bincount(cell[m].astype(int), size[m], len(fl))[whole] if len(fl) > 2 else np.zeros(0)
        u = fl[whole, col] if len(fl) > 2 else np.zeros(0)
        d = np.abs(u - v)
        j = np.flatnonzero(d > 1e-9)
        add(name, float(u.sum()), float(v.sum()), d.max(initial=0.0), len(u), len(j), "units", "Sum per second", first=dict(ts=int(t0 + (j[0] + 1) * SEC), field=name, live=float(u[j[0]]), replay=float(v[j[0]])) if len(j) else None)
    if len(fl) > 2:
        again, seen = aggressive_orders(cell[hit], ev["ts"][hit], ev["side"][hit], len(fl))[whole], fl[whole, 2] + fl[whole, 3]
        j = np.flatnonzero(again != seen)
        add("Trades", float(seen.sum()), float(again.sum()), np.abs(again - seen).max(initial=0), len(seen), len(j), "orders", "Aggressive orders per second", first=dict(ts=int(t0 + (j[0] + 1) * SEC), field="Trades", live=float(seen[j[0]]), replay=float(again[j[0]])) if len(j) else None)
    log("flow")

    # 4. paper accounts, through the engine of the historical studies
    accounts = []
    for i, p in enumerate(s.papers):
        live = s.paper(i)
        row = dict(label=p["label"], start=p["start"], orders=len(live["orders"]), fills=len(live["fills"]), commands=len(p["controls"]))
        if not p["on_tape"]:
            row |= dict(status="skipped", why="started before the recording: its first minutes are not on the tape")
            accounts.append(row)
            continue
        r = replay(ds, p["config"], p["controls"], p["start"], p["end"])
        diff, first = {}, None
        for k in ARRAYS:
            u, v = live[k], getattr(r, k)
            if k == "equity":  # live, the clock also moves without events; the last point is the same moment in both
                u, v = (np.concatenate([z[:-1][z["ts"][:-1] <= p["end"]], z[-1:]]) for z in (u, v))
            diff[k] = 0 if u.tobytes() == v.tobytes() else max(1, abs(len(u) - len(v)))
            if diff[k] and first is None:
                first = dict(array=k) | (_first(u, v) or {})
        net = lambda e: float(e["cash"] + e["pos"] / q * e["mid"] * ins.tick_value - e["fees"] - e["impact"])  # noqa: E731
        row |= dict(status="ok" if not any(diff.values()) else "bad", first=first, why="" if not any(diff.values()) else "differs in " + ", ".join(k for k, v in diff.items() if v), net_live=net(live["equity"][-1]), net_replay=net(r.equity[-1]), orders_replay=len(r.orders), fills_replay=len(r.fills))
        accounts.append(row)
    done = [a for a in accounts if a["status"] != "skipped"]
    if done:
        add("Paper orders", sum(a["orders"] for a in done), sum(a["orders_replay"] for a in done), 0, len(done), sum(a["status"] == "bad" for a in done), "orders", "Every order with its queue, times and state, byte for byte", first=next((a["first"] | dict(account=a["label"]) for a in done if a.get("first")), None))
        add("Paper fills", sum(a["fills"] for a in done), sum(a["fills_replay"] for a in done), 0, len(done), sum(a["status"] == "bad" for a in done), "fills", "Every fill with price, size, fee and queue, byte for byte")
        add("Paper P&L", sum(a["net_live"] for a in done), sum(a["net_replay"] for a in done), max(abs(a["net_live"] - a["net_replay"]) for a in done), len(done), sum(abs(a["net_live"] - a["net_replay"]) > 1e-9 for a in done), ins.currency)
    log("accounts")

    # 5. the exchange's own snapshots, taken while the session ran
    for a in s.info.get("audits", []):
        if a["different"] is not None:
            add(AUDIT, a["total"], a["total"] - a["different"], a["different"], a["total"], a["different"], a["what"], "Independent list of the exchange against our book")
    return _finish(s, rows, accounts, t)


def aggressive_orders(cell: np.ndarray, ts: np.ndarray, side: np.ndarray, n: int) -> np.ndarray:
    """Aggressive orders per second. One order can hit several resting ones, all with the same time stamp. A buy and a sell in the same
    millisecond are two orders: stamps of price-level feeds are no finer than that."""
    k = np.unique(np.stack([cell, ts, side], 1).astype(np.int64), axis=0)
    return np.bincount(k[:, 0], minlength=n)


def _first(a: np.ndarray, b: np.ndarray) -> dict | None:
    """First row in which two tables differ: its number, its moment, the field and both values. Rows are compared byte by byte, as in the
    verdict; comparing numbers would call every missing value a difference."""
    n, a, b = min(len(a), len(b)), np.ascontiguousarray(a), np.ascontiguousarray(b)
    raw = lambda x: x[:n].view(np.uint8).reshape(n, -1)  # noqa: E731
    i = np.flatnonzero((raw(a) != raw(b)).any(1)) if n else np.zeros(0, int)
    if not len(i):
        return dict(row=n, field="length", live=len(a), replay=len(b)) if len(a) != len(b) else None
    if a.dtype.names is None:
        return dict(row=int(i[0]))
    x, y = a[i[0]], b[i[0]]
    f = next(f for f in a.dtype.names if x[f].tobytes() != y[f].tobytes())
    t = next((k for k in ("ts", "ts_decision") if k in a.dtype.names), None)
    return dict(row=int(i[0]), ts=int(x[t]) if t else None, field=f, live=float(x[f]), replay=float(y[f]))


def _finish(s: Session, rows: list, accounts: list, t: float) -> dict:
    # Two questions: does the replay equal what was seen live, and did the live book equal the exchange's?
    bad = [r["metric"] for r in rows if r["status"] == "bad"]
    replayed = [m for m in dict.fromkeys(bad) if m != AUDIT]
    verdict = ("REPLAY REPRODUCES THE SESSION" if not replayed else "REPLAY DIFFERS: " + ", ".join(replayed)) + (". An audit against the exchange found differences" if AUDIT in bad else "")
    out = dict(id=s.id, verdict=verdict, rows=rows, accounts=accounts, seconds=time.perf_counter() - t,
               not_compared=["Measured delays belong to the moment they were measured in. They are stored with the session, but no replay can measure them again."] + (["This recording was cut off and recovered: what the live engine showed was not stored."] if s.info.get("recovered") else []))
    (s.folder / "compare.json").write_text(json.dumps(out, indent=1, default=float))
    return out


__all__ = ["Session", "sessions", "summary", "discard", "discarded", "restore", "compare", "normalize_again", "feed_raw", "HORIZONS_NS"]
