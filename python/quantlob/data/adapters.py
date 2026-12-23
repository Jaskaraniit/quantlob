"""Vendor adapters: raw files -> normalized events.

To add a vendor, subclass DataAdapter, implement `load`, and register the class.
The rest of the system only ever sees `Dataset`.
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from .. import _core
from .dataset import (ADD, ASK, BID, CANCEL, CLEAR, EXECUTE, F_SNAPSHOT, MODIFY, SEC, TRADE, Dataset, Instrument, make_events)

if TYPE_CHECKING:  # pandas is loaded only where raw files are parsed: prepared data opens 150 ms sooner without it
    import pandas as pd

REGISTRY: dict[str, type["DataAdapter"]] = {}


def register(cls: type["DataAdapter"]) -> type["DataAdapter"]:
    REGISTRY[cls.vendor] = cls
    return cls


class DataAdapter(ABC):
    vendor = ""

    @abstractmethod
    def load(self, *args, **kw) -> Dataset: ...


def _events(ts, typ, oid, side, price, qty, flags=0) -> np.ndarray:
    ev = make_events(len(ts))
    ev["ts"], ev["type"], ev["id"], ev["side"], ev["price"], ev["qty"], ev["flags"] = ts, typ, oid, side, price, qty, flags
    return ev


@register
class LobsterAdapter(DataAdapter):
    """LOBSTER message + orderbook file pair (NASDAQ)."""
    vendor = "lobster"

    def load(self, message: Path, orderbook: Path, symbol: str, tick: int = 100, reconcile: bool = True) -> Dataset:
        ev, st = _core.normalize_lobster(str(message), str(orderbook), reconcile)
        st["touch_match"] = st["rows_touch_ok"] / max(1, st["rows_checked"])
        st["exec_at_head_rate"] = st["exec_at_head"] / max(1, st["exec_total"])
        return Dataset(f"lobster_{symbol}", ev, Instrument(symbol, tick, 1e4), int(ev["ts"][0]), int(ev["ts"][-1]),
                       source=f"LOBSTER sample, NASDAQ, {Path(message).name}", meta=st)


@register
class DatabentoAdapter(DataAdapter):
    """Databento MBO records, as CSV or as a DataFrame from `databento` (`to_df()`).

    Databento's Trade and Fill actions do not change the book; the matching Cancel or
    Modify does. Fill becomes EXECUTE here and the Cancel it causes is dropped.
    Trades without a Fill (hidden liquidity) become TRADE.
    """
    vendor = "databento"

    def load(self, src, symbol: str, tick: float = 0.01, price_scale: float = 1e4) -> Dataset:
        import pandas as pd
        df = src.reset_index() if isinstance(src, pd.DataFrame) else pd.read_csv(src)
        ts = df["ts_event"]
        ts = ts.astype("int64") if pd.api.types.is_integer_dtype(ts) else pd.to_datetime(ts, utc=True).dt.as_unit("ns").astype("int64")
        px = df["price"]
        # raw DBN prices are integers in units of 1e-9
        px = px.astype("int64") * 1e-9 if pd.api.types.is_integer_dtype(px) else px.astype(float)
        px = np.rint(px.fillna(0) * price_scale).astype("int64").to_numpy()
        act, side = df["action"].astype(str).to_numpy(), df["side"].astype(str).to_numpy()
        oid, size = df["order_id"].to_numpy(np.uint64), df["size"].to_numpy(np.int64)
        ts = ts.to_numpy()
        sgn = {"B": BID, "A": ASK}
        out: list[tuple] = []
        i, n = 0, len(df)
        while i < n:
            j = i
            while j < n and ts[j] == ts[i]:
                j += 1
            filled: dict[int, int] = {}
            fill_at: dict[int, int] = {}
            for k in range(i, j):
                if act[k] == "F":
                    fill_at[px[k]] = fill_at.get(px[k], 0) + size[k]
            for k in range(i, j):
                a, o, s = act[k], int(oid[k]), sgn.get(side[k], 0)
                if a == "A":
                    out.append((ts[k], ADD, o, s, px[k], size[k], 0))
                elif a == "F":
                    out.append((ts[k], EXECUTE, o, s, px[k], size[k], 0))
                    filled[o] = filled.get(o, 0) + size[k]
                elif a == "T":  # side is the aggressor's
                    covered = min(size[k], fill_at.get(px[k], 0))
                    if covered:
                        fill_at[px[k]] -= covered
                    if size[k] > covered and s:
                        out.append((ts[k], TRADE, 0, -s, px[k], size[k] - covered, 0))
                elif a == "C":
                    q = size[k] - min(size[k], filled.get(o, 0))
                    filled[o] = filled.get(o, 0) - (size[k] - q)
                    if q > 0:
                        out.append((ts[k], CANCEL, o, s, px[k], q, 0))
                elif a == "M":
                    out.append((ts[k], MODIFY, o, s, px[k], size[k], 0))
                elif a == "R":
                    out.append((ts[k], CLEAR, 0, 0, 0, 0, 0))
            i = j
        ev = _events(*map(np.array, zip(*out)))
        return Dataset(f"databento_{symbol}", ev, Instrument(symbol, int(round(tick * price_scale)), price_scale), int(ev["ts"][0]),
                       int(ev["ts"][-1]), source="Databento MBO")


@register
class CsvAdapter(DataAdapter):
    """Generic CSV: ts_ns,type,order_id,side,price,qty with type ADD/CANCEL/MODIFY/EXECUTE/TRADE/CLEAR and side B/S.

    `side` is the side of the resting order. CANCEL qty is the size removed (0 = all).
    """
    vendor = "csv"
    TYPES = {"ADD": ADD, "CANCEL": CANCEL, "MODIFY": MODIFY, "EXECUTE": EXECUTE, "TRADE": TRADE, "CLEAR": CLEAR}

    def load(self, path: Path, symbol: str, tick: float = 0.01, price_scale: float = 1e4, qty_scale: float = 1.0) -> Dataset:
        import pandas as pd
        df = pd.read_csv(path)
        typ = df["type"].str.upper().map(self.TYPES)
        if typ.isna().any():
            raise ValueError(f"unknown event types: {sorted(df['type'][typ.isna()].unique())}")
        side = df["side"].astype(str).str.upper().str[0].map({"B": BID, "S": ASK, "A": ASK}).fillna(0)
        ev = _events(df["ts_ns"].to_numpy(np.int64), typ.to_numpy(np.uint8), df["order_id"].to_numpy(np.uint64), side.to_numpy(np.int8),
                     np.rint(df["price"] * price_scale).to_numpy(np.int64), np.rint(df["qty"] * qty_scale).to_numpy(np.int64))
        return Dataset(f"csv_{symbol}", ev, Instrument(symbol, int(round(tick * price_scale)), price_scale, qty_scale), int(ev["ts"][0]),
                       int(ev["ts"][-1]), source=str(path))

    @staticmethod
    def dump(ds: Dataset, path: Path) -> None:
        names = {v: k for k, v in CsvAdapter.TYPES.items()}
        e, ins = ds.events, ds.instrument
        import pandas as pd
        pd.DataFrame({"ts_ns": e["ts"], "type": [names[t] for t in e["type"]], "order_id": e["id"],
                      "side": np.where(e["side"] == BID, "B", "S"), "price": e["price"] / ins.price_scale,
                      "qty": e["qty"] / ins.qty_scale}).to_csv(path, index=False)


@register
class BitstampAdapter(DataAdapter):
    """Files written by record_bitstamp.py (public L3 feed).

    Aggressive orders appear on the feed as orders that are created, change price while
    they trade, and disappear, all with one timestamp. They never rested, so they are
    removed; only an unfilled remainder becomes an ADD. The feed clock has millisecond
    resolution: latencies below about 1 ms cannot be told apart on this data.

    After a reconnect the feed has a gap of a few seconds, followed by a new full snapshot with
    order ids. Gaps up to `max_gap_s` are repaired: the difference between our book and the new
    snapshot is applied at the snapshot's time, so orders that survived keep their queue place.
    MODEL ASSUMPTION: trades inside the gap are unknown, so an order that vanished counts as
    cancelled. Longer gaps are never joined; `load` then uses the longest part.
    """
    vendor = "bitstamp"
    COLS = ["recv", "us", "kind", "id", "side", "price", "amount", "traded", "buy_id", "sell_id"]

    def load(self, path: Path, symbol: str, price_scale: float = 100, tick: int = 1, snapshot: Path | None = None,
             max_gap_s: float = 10) -> Dataset:
        df = read_partial_gz(path, self.COLS)
        chain = self.longest_chain(self.stretches(df, snapshot), max_gap_s)
        if not chain:
            raise ValueError("recording has no stretch that starts with a snapshot")
        book, parts, meta = _core.OrderBook(), [], {"rows": 0, "trades": 0, "aggressive_orders_removed": 0, "remainders_added": 0}
        for _, _, a, b in chain:
            g = df.iloc[a:b]
            start, ev, m = self._stretch(g, snapshot, price_scale)
            if parts:
                start = self._repair(book, start)
            for part in (start, ev):
                book.apply(part)
                parts.append(part)
            for k, v in m.items():
                meta[k] += v
        ev, t0, t1 = np.concatenate(parts), chain[0][0] * 1000, chain[-1][1] * 1000
        new = df[df["kind"] == "C"]
        meta |= {"reconnects": max(0, int((df["kind"] == "R").sum()) - 1), "minutes": (t1 - t0) / 6e10,
                 "repaired_gaps": [{"at_minute": (y[0] - chain[0][0]) / 6e7, "seconds": (y[0] - x[1]) / 1e6} for x, y in zip(chain, chain[1:])],
                 "feed_delay_ms_median": float(np.median(new["recv"] / 1e6 - new["us"] / 1e3))}
        return Dataset(f"bitstamp_{symbol}", ev, Instrument(symbol, tick, price_scale, 1e8, 1, unit="coins"), t0,
                       int(ev["ts"][-1]), source=f"Bitstamp public L3 feed, {Path(path).name}", meta=meta)

    @staticmethod
    def _repair(book, snap: np.ndarray) -> np.ndarray:
        """Events that turn `book` into the book shown by the snapshot `snap` (an array of ADDs)."""
        ts, bb, ba = int(snap["ts"][0]), book.best(BID)[0], book.best(ASK)[0]
        have = {o: (s, px, q) for s in (BID, ASK) for px, _, _ in book.depth(s, 10**6) for o, q in book.queue(s, px)}
        want = set(snap["id"].tolist())
        out = [(ts, CANCEL, o, s, px, q, F_SNAPSHOT) for o, (s, px, q) in have.items() if o not in want]
        for e in snap:
            o, s, px, q = int(e["id"]), int(e["side"]), int(e["price"]), int(e["qty"])
            if o not in have:
                # An order that improves on the old best price may have traded with ours, so it counts as a real arrival.
                inside = px > bb if s == BID else px < ba
                out.append((ts, ADD, o, s, px, q, 0 if inside else F_SNAPSHOT))
            elif have[o] != (s, px, q):
                out.append((ts, MODIFY, o, s, px, q, F_SNAPSHOT))
        return _events(*map(np.array, zip(*out))) if out else snap[:0]

    def _stretch(self, df: pd.DataFrame, snapshot: Path | None, price_scale: float) -> tuple[np.ndarray, np.ndarray, dict]:
        """(snapshot as ADDs, later events, counts) of one unbroken stretch."""
        import pandas as pd
        snap = df[df["kind"] == "S"]
        if snap.empty:  # start from a separately saved REST snapshot
            js = json.loads(Path(snapshot).read_text())
            snap = pd.DataFrame([(int(js["microtimestamp"]), int(o), s, float(px), float(a))
                                 for s, k in ((0, "bids"), (1, "asks")) for px, a, o in js[k]],
                                columns=["us", "id", "side", "price", "amount"])
        snap_us = int(snap["us"].iloc[0])
        # The feed is stamped in whole milliseconds, snapshots in microseconds: a snapshot can still list an order
        # whose deletion carries an earlier stamp. Order ids are never reused, so such an order is dead.
        snap = snap[~snap["id"].isin(df.loc[(df["kind"] == "D") & (df["us"] <= snap_us), "id"])]
        tr = df[df["kind"] == "T"]
        aggr = np.where(tr["side"] == 0, tr["buy_id"], tr["sell_id"]).astype(np.uint64)
        aggr_keys = set(zip(aggr.tolist(), tr["us"].tolist()))

        d = df[df["kind"].isin(["C", "H", "D"]) & (df["us"] > snap_us)].copy()
        d["row"] = np.arange(len(d))
        d = d.sort_values(["us", "row"], kind="stable")
        d["aggr"] = [k in aggr_keys for k in zip(d["id"].tolist(), d["us"].tolist())]

        rest, ag = d[~d["aggr"]], d[d["aggr"]]
        q = lambda s: np.rint(s * 1e8).astype(np.int64)  # noqa: E731
        p = lambda s: np.rint(s * price_scale).astype(np.int64)  # noqa: E731
        kind, traded, amount = rest["kind"].to_numpy(), q(rest["traded"].to_numpy()), q(rest["amount"].to_numpy())
        typ = np.select([kind == "C", traded > 0, kind == "H"], [ADD, EXECUTE, MODIFY], CANCEL).astype(np.uint8)
        size = np.select([typ == ADD, typ == EXECUTE, typ == MODIFY], [amount, traded, amount], 0)
        side = np.where(rest["side"].to_numpy() == 0, BID, ASK)
        ev = _events(rest["us"].to_numpy() * 1000, typ, rest["id"].to_numpy(np.uint64), side, p(rest["price"].to_numpy()), size)
        rows = rest["row"].to_numpy().astype(float)

        # unfilled remainder of aggressive orders: rests at the limit price it was created with
        extra = []
        for (oid, us), g in ag.groupby(["id", "us"], sort=False):
            last, first = g.iloc[-1], g.iloc[0]
            if last["kind"] != "D" and last["amount"] > 0 and first["kind"] == "C":
                extra.append((us * 1000, ADD, oid, BID if last["side"] == 0 else ASK, int(round(first["price"] * price_scale)),
                              int(round(last["amount"] * 1e8)), 0, last["row"] + 0.5))
        if extra:
            x = list(zip(*extra))
            ev = np.concatenate([ev, _events(*map(np.array, x[:7]))])
            rows = np.concatenate([rows, np.array(x[7])])
            ev = ev[np.lexsort((rows, ev["ts"]))]
        s0 = _events(np.full(len(snap), snap_us * 1000), ADD, snap["id"].to_numpy(np.uint64),
                     np.where(snap["side"].to_numpy() == 0, BID, ASK), p(snap["price"].to_numpy()), q(snap["amount"].to_numpy()), F_SNAPSHOT)
        return s0, ev, {"rows": len(df), "trades": len(tr), "aggressive_orders_removed": len(set(ag["id"])), "remainders_added": len(extra)}

    @staticmethod
    def stretches(df: pd.DataFrame, snapshot: Path | None = None) -> list[tuple[int, int, int, int]]:
        """(snapshot time, last event time, first row, end row), in microseconds, of every stretch between reconnects that can be replayed."""
        cuts = np.flatnonzero((df["kind"] == "R").to_numpy()).tolist()
        cuts = ([0] if not cuts or cuts[0] > 0 else []) + cuts + [len(df)]
        out = []
        for a, b in zip(cuts, cuts[1:]):
            g = df.iloc[a:b]
            live = g.loc[g["kind"].isin(["C", "H", "D"]), "us"]
            if live.empty:
                continue
            s = g.loc[g["kind"] == "S", "us"]
            t = int(s.iloc[0]) if len(s) else int(json.loads(Path(snapshot).read_text())["microtimestamp"]) if snapshot is not None else None
            if t is not None and live.min() <= t < live.max():  # events before the snapshot prove that nothing was missed
                out.append((t, int(live.max()), a, b))
        return out

    @staticmethod
    def longest_chain(stretches: list, max_gap_s: float = 10) -> list:
        """The longest run of stretches whose gaps are all short enough to repair."""
        chains = []
        for x in stretches:
            if chains and 0 < x[0] - chains[-1][-1][1] <= max_gap_s * 1e6:
                chains[-1].append(x)
            else:
                chains.append([x])
        return max(chains, key=lambda c: c[-1][1] - c[0][0], default=[])

    @staticmethod
    def check_against_snapshot(ds: Dataset, snapshot: Path) -> dict:
        """Compare the reconstructed book with an independent REST snapshot, order by order."""
        snap = json.loads(Path(snapshot).read_text())
        ts = int(snap["microtimestamp"]) * 1000
        if not ds.t0 < ts < ds.t1:
            raise ValueError("snapshot is outside the recording")
        ev = ds.events[ds.events["ts"] <= ts]
        book = _core.OrderBook()
        bad = book.apply(ev)
        want = {int(o): (s, int(round(float(px) * ds.instrument.price_scale)), int(round(float(a) * 1e8)))
                for s, k in ((BID, "bids"), (ASK, "asks")) for px, a, o in snap[k]}
        have = {}
        for s in (BID, ASK):
            for px, _, _ in book.depth(s, 10**6):
                for o, qty in book.queue(s, px):
                    have[o] = (s, px, qty)
        same = sum(have.get(o) == v for o, v in want.items())
        return {"orders_in_snapshot": len(want), "orders_in_book": len(have), "identical": same,
                "match": same / len(want), "events_not_applied": bad, "invariants": book.validate() or "ok",
                "best_bid_match": book.best(BID)[0] == max(v[1] for v in want.values() if v[0] == BID),
                "best_ask_match": book.best(ASK)[0] == min(v[1] for v in want.values() if v[0] == ASK)}


def read_partial_gz(path: Path, cols: list[str]) -> pd.DataFrame:
    """Read a gzip CSV that may still be growing (its last block can be incomplete)."""
    import io
    import zlib

    import pandas as pd
    d, out = zlib.decompressobj(31), []
    raw = Path(path).read_bytes()
    while raw:
        try:
            out.append(d.decompress(raw))
        except zlib.error:
            break
        raw = d.unused_data
        d = zlib.decompressobj(31)
    text = b"".join(out)
    text = text[: text.rfind(b"\n") + 1]
    return pd.read_csv(io.BytesIO(text), names=cols, dtype={"id": np.uint64, "buy_id": "UInt64", "sell_id": "UInt64", "kind": str})


def snapshot_checks(name: str, root: Path | None = None) -> list[dict]:
    """Compare a recording with every independent snapshot (check_<pair>*.json) that was taken while it ran."""
    raw, ds, out = (root or Path(__file__).resolve().parents[3] / "data") / "raw/bitstamp", load_dataset(name, root), []
    for f in sorted(raw.glob(f"check_{name.split('_', 1)[1]}*.json")):
        if ds.t0 < int(json.loads(f.read_text())["microtimestamp"]) * 1000 < ds.t1:
            out.append(BitstampAdapter.check_against_snapshot(ds, f))
    return out


def demo_market(name: str = "demo_SYNTH") -> Dataset:
    """DEMO DATA: a synthetic market. Random order flow with self-exciting market orders goes through the matching engine, so queues,
    trades and priority are consistent, but no price or trade in it ever happened. Most market orders trade towards a hidden value, so
    passive fills suffer adverse selection as real ones do. Free of any data license."""
    cmds = _core.generate_flow(dict(seed=2027, n=220_000, start_ts=10 * 3600 * SEC, start_price=500_000, limit_rate=8.0, cancel_rate=0.35, mo_mu=1.6, mo_alpha=2.0, mo_beta=5.0,
                                    informed=0.9, value_vol=1.2, depth_decay=0.25, max_lots=6, marketable=0.02))
    ev = _core.run_commands(cmds)[0]
    return Dataset(name, ev, Instrument("DEMO", 100, 1e4), int(ev["ts"][0]), int(ev["ts"][-1]), source="DEMO DATA: synthetic order flow, not a real market", synthetic=True,
                   meta=dict(commands=len(cmds)))


def available(name: str, root: Path | None = None) -> bool:
    """Can load_dataset open this market on this computer?"""
    root = root or Path(__file__).resolve().parents[3] / "data"
    vendor, sym = name.split("_", 1)
    if vendor == "itch":
        return any((root / "normalized").glob(f"{name}_????-??-??.npy"))
    return vendor == "demo" or (root / "normalized" / f"{name}.npy").exists() or any((root / "raw" / vendor).glob(f"*{sym}_*"))


def load_dataset(name: str, root: Path | None = None, refresh: bool = False) -> Dataset:
    """Load a prepared dataset by name (e.g. lobster_MSFT, bitstamp_btcusd), building it from raw files when needed."""
    root = root or Path(__file__).resolve().parents[3] / "data"
    cache = root / "normalized" / f"{name}.npy"
    if cache.exists() and not refresh:
        return Dataset.load(cache)
    vendor, sym = name.split("_", 1)
    if vendor == "itch":
        from .sessions import SessionSet
        files = sorted((root / "normalized").glob(f"{name}_????-??-??.npy"))
        if not files:
            raise FileNotFoundError(f"no Nasdaq session installed for {sym}; run python -m quantlob.data.itch 2025-12-08 {sym}")
        return SessionSet(name, files)
    if vendor == "lobster":
        msg = next((root / "raw/lobster").glob(f"{sym}_*_message_*.csv"), None)
        if msg is None:
            raise FileNotFoundError(f"no LOBSTER files for {sym}; run scripts/download_lobster.sh")
        ds = LobsterAdapter().load(msg, Path(str(msg).replace("_message_", "_orderbook_")), sym)
    elif vendor == "bitstamp":
        files = sorted((root / "raw/bitstamp").glob(f"bitstamp_{sym}_*.csv.gz"))
        sn = root / f"raw/bitstamp/snapshot_{sym}.json"
        sn = sn if sn.exists() else None

        def length(f: Path) -> int:
            c = BitstampAdapter.longest_chain(BitstampAdapter.stretches(read_partial_gz(f, BitstampAdapter.COLS), sn))
            return c[-1][1] - c[0][0] if c else 0
        best = max(((length(f), f) for f in files), default=(0, None))
        if best[0] == 0:
            raise FileNotFoundError(f"no usable Bitstamp recording for {sym}; run record_bitstamp.py")
        ds = BitstampAdapter().load(best[1], sym, snapshot=sn)
    elif vendor == "demo":
        ds = demo_market(name)
    else:
        raise KeyError(f"no automatic loader for vendor {vendor!r}")
    ds.save(root / "normalized")
    return ds
