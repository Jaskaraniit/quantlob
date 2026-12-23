"""Data audit: every check runs on the normalized events the engine really uses."""
from __future__ import annotations

import numpy as np

from .. import _core
from .dataset import ADD, CANCEL, CLEAR, EXECUTE, F_BY_ID, F_SNAPSHOT, F_SYNTH, MODIFY, SEC, TRADE, TYPE_NAMES, Dataset

OK, WARN, BAD = "ok", "warn", "bad"
DAY = 86400 * SEC


def audit(ds: Dataset, snapshots: list[dict] | None = None) -> dict:
    ev, n = ds.events, len(ds)
    ts, typ, fl = ev["ts"], ev["type"], ev["flags"]
    book = _core.OrderBook()
    rejected = book.apply(ev)
    state = book.validate()
    bts, px, _ = _core.book_series(ev, 1, 0)
    two = (px[:, 0] > 0) & (px[:, 1] > 0)
    crossed, locked = int((px[two, 0] > px[two, 1]).sum()), int((px[two, 0] == px[two, 1]).sum())
    a, b = ds.meta.get("market_open") or ts[0], ds.meta.get("market_close") or ts[-1]
    gaps = np.diff(ts[(ts >= a) & (ts <= b)]) / SEC  # silence before the open says nothing about the recording
    big = np.argsort(gaps)[-5:][::-1]
    adds = ev[(typ == ADD)]
    x = _core.export_events(ev)
    dup = int((((x["kind"] & 7) == ADD) & (x["kind"] & 64 == 0) & (ev["qty"] > 0)).sum())  # refused by the book: that id was still resting
    again = len(adds) - len(np.unique(adds["id"])) - dup
    synth = int((fl & F_SYNTH > 0).sum())
    late = int((fl & F_BY_ID > 0).sum())
    price_bad = int(((ev["price"] <= 0) & np.isin(typ, (ADD, MODIFY, TRADE))).sum())
    c = _core.audit_events(ev)
    grid = int((adds["price"] % ds.instrument.tick != 0).sum())
    neg = int((ev["qty"] < 0).sum() + (adds["qty"] <= 0).sum())
    q, rows = ds.meta, []

    def add(name: str, value, status: str, what: str) -> None:
        rows.append(dict(check=name, value=value, status=status, what=what))

    level = lambda k, warn: OK if k == 0 else WARN if k <= warn * n else BAD  # noqa: E731
    add("Events", n, OK, "Normalized events after cleaning")
    add("Time order", int((np.diff(ts) < 0).sum()), level(int((np.diff(ts) < 0).sum()), 0), "Events stamped earlier than the one before")
    add("Longest silence, s", round(float(gaps.max()), 3), OK if gaps.max() < 30 else WARN, "Longest time without any event during trading hours")
    add("Duplicate order ids", dup, level(dup, 1e-4), "New orders under an id that is still resting")
    add("Orders that came back", again, OK, "Orders that left the visible book and re-entered it under the same id")
    add("Rejected events", int(rejected), level(int(rejected), 1e-4), "Events that name an order the book does not hold")
    add("Negative or zero sizes", neg, level(neg, 0), "Sizes that cannot exist")
    add("Invalid prices", price_bad, level(price_bad, 0), "Orders or trades without a positive price")
    ref = c["cancel_never"] + c["modify_never"] + c["execute_never"]
    add("Invalid order ids", c["zero_id"], level(c["zero_id"], 0), "Order messages without an order number")
    add("Cancel before add", c["cancel_never"], level(c["cancel_never"], 1e-4), "Cancels of an order that never appeared")
    add("Modify before add", c["modify_never"], level(c["modify_never"], 1e-4), "Changes to an order that never appeared")
    add("Orphan executions", c["execute_never"], level(c["execute_never"], 1e-4), "Executions of an order that never appeared")
    add("Messages after the end of an order", c["cancel_gone"] + c["modify_gone"] + c["execute_gone"], level(c["cancel_gone"] + c["modify_gone"] + c["execute_gone"], 1e-4), "Cancels, changes or executions of an order that had already left")
    add("Impossible executions", c["execute_oversize"], level(c["execute_oversize"], 1e-4), "Executions larger than what was left of the order")
    add("Quantity inconsistencies", c["cancel_oversize"], level(c["cancel_oversize"], 1e-4), "Cancels larger than what was left of the order")
    add("Contradicting messages", c["wrong_side"] + c["wrong_price"], level(c["wrong_side"] + c["wrong_price"], 1e-4), "Side or price differs from the order it names")
    add("Executions behind the best price", c["execute_behind_touch"], OK if c["execute_behind_touch"] <= 0.02 * max(1, int((typ == EXECUTE).sum())) else WARN, f"Of {int((typ == EXECUTE).sum()):,}. Hidden or price-sliding orders can explain a few")
    lost = q.get("orphan_executions", 0) + q.get("orphan_cancels", 0) + q.get("orphan_replaces", 0) + ref
    add("Missing events", lost, level(lost, 1e-4), "Messages in the vendor file that refer to an order nobody announced")
    add("Off-grid prices", grid, level(grid, 1e-3), "Orders priced between ticks")
    add("Crossed books", crossed, level(crossed, 1e-3), "Moments at which the best bid was above the best ask")
    add("Locked books", locked, level(locked, 1e-2), "Moments at which the best bid equalled the best ask")
    add("Book invariants", state or "hold", OK if not state else BAD, "Level sizes, queue order and links after the last event")
    if "touch_match" in q:
        miss = q["rows_checked"] - q["rows_touch_ok"]
        add("Touch mismatches", miss, OK if miss <= 1e-4 * q["rows_checked"] else BAD, f"Rows whose best quotes differ from the vendor's own book, of {q['rows_checked']:,}")
        add("Executions at queue head", f"{100 * q['exec_at_head_rate']:.1f}%", OK if q["exec_at_head_rate"] > 0.95 else WARN, "Executions that hit the first order of the rebuilt queue")
        add("Reconstruction repairs", synth, OK if synth < 0.02 * n else WARN, "Events inserted because the vendor file only covers ten levels")
        add("Late-revealed orders", late, OK if late < 0.01 * n else WARN, "Orders whose place was inferred from their id")
        add("Trading halts", q.get("halts", 0), OK if not q.get("halts") else WARN, "Halt messages in the vendor file")
    if "market_open" in q:
        a, b = q["market_open"], q["market_close"]
        ok = a and b and ts[0] <= a < b <= ts[-1] and ts[0] // DAY == ts[-1] // DAY
        add("Session boundaries", "inside one day" if ok else "not found", OK if ok else BAD, "The exchange announced open and close, and no event belongs to another day")
        add("Vendor checksum", q.get("checksum", "none"), OK if "verified" in q.get("checksum", "") else WARN, "The day file arrived complete")
        n_halt = sum(s in "HPQ" for t, s in q.get("halts", []) if a and a < t < b)
        add("Trading halts", n_halt, OK if not n_halt else WARN, "Halts and pauses announced during the session")
        add("Side inferred", q.get("inferred_at_mid", 0), OK, f"Hidden trades exactly at the mid, of {q.get('hidden_trades', 0):,}: the feed no longer states their side")
    else:
        ok = ts[0] // DAY == ts[-1] // DAY or ds.instrument.unit == "coins"
        add("Session boundaries", "one recording" if ok else "crossed", OK if ok else BAD, "One uninterrupted session; the vendor file does not announce open and close")
    if "repaired_gaps" in q:
        g = q["repaired_gaps"]
        add("Connection gaps repaired", len(g), OK if not g else WARN, "Feed interruptions bridged with the next full snapshot: " + (", ".join(f"{x['seconds']:.1f} s" for x in g) or "none"))
        add("Aggressive orders folded", q["aggressive_orders_removed"], OK, "Orders that traded on arrival and never rested")
    for i, c in enumerate(snapshots or []):
        miss = c["orders_in_snapshot"] - round(c["match"] * c["orders_in_snapshot"]) + abs(c["orders_in_book"] - c["orders_in_snapshot"])
        add(f"Exchange snapshot {i + 1}", f"{miss} of {c['orders_in_snapshot']:,}", OK if miss == 0 else BAD, "Orders that differ from an independent snapshot taken during the recording")
    sec = ((ts - ts[0]) // (60 * SEC)).astype(int)
    hist, edges = np.histogram(np.log10(np.maximum(gaps[gaps > 0], 1e-9)), 40)
    return dict(rows=rows, worst=BAD if any(r["status"] == BAD for r in rows) else WARN if any(r["status"] == WARN for r in rows) else OK,
                types={TYPE_NAMES[t]: int((typ == t).sum()) for t in (ADD, CANCEL, MODIFY, EXECUTE, TRADE, CLEAR)}, snapshot_events=int((fl & F_SNAPSHOT > 0).sum()),
                per_minute=np.bincount(sec), gaps=[dict(at=int(ts[np.searchsorted(ts, a) + i]), seconds=float(gaps[i])) for i in big], gap_hist=dict(hist=hist, edges=edges))
