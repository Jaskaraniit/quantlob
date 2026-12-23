"""Record Bitstamp's public order-level (L3) feed to disk.

Writes one gzip CSV per pair per file rotation:

    recv_ns, exch_us, kind, order_id, side, price, amount, amount_traded, buy_id, sell_id

kind: C=order_created  H=order_changed  D=order_deleted  T=trade  S=snapshot order
      R=reconnect marker (the book must be rebuilt from the next snapshot)

The raw feed is recorded unfiltered; cleaning happens in the adapter so that a
bug in the cleaning logic never costs data.
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import ssl
import time
import urllib.request
from pathlib import Path

import websockets

WS = "wss://ws.bitstamp.net"
REST = "https://www.bitstamp.net/api/v2/order_book/{pair}/?group=2"
KIND = {"order_created": "C", "order_changed": "H", "order_deleted": "D"}


def fetch_snapshot(pair: str) -> dict:
    with urllib.request.urlopen(REST.format(pair=pair), timeout=20) as r:
        return json.load(r)


class PairWriter:
    def __init__(self, out: Path, pair: str, rotate_s: int):
        self.out, self.pair, self.rotate_s = out, pair, rotate_s
        self.f = None
        self.opened = 0.0
        self.n = 0

    def write(self, line: str) -> None:
        if self.f is None:
            stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
            self.f = gzip.open(self.out / f"bitstamp_{self.pair}_{stamp}.csv.gz", "at", compresslevel=1)
            self.opened = time.time()
        self.f.write(line)
        self.n += 1

    def maybe_rotate(self) -> bool:
        """Close the file when it is old enough; the caller must then re-snapshot."""
        if self.f is not None and time.time() - self.opened > self.rotate_s:
            self.close()
            return True
        return False

    def close(self) -> None:
        if self.f is not None:
            self.f.close()
            self.f = None


async def snapshot(pair: str, w: PairWriter) -> None:
    await asyncio.sleep(2.0)  # let the diff stream start first so the snapshot overlaps it
    for attempt in range(8):  # a recording without a snapshot cannot be replayed, so insist
        try:
            snap = await asyncio.to_thread(fetch_snapshot, pair)
            break
        except Exception as e:
            print(f"{pair}: snapshot attempt {attempt + 1} failed: {type(e).__name__}: {e}", flush=True)
            await asyncio.sleep(2.0 * (attempt + 1))
    else:
        raise RuntimeError(f"{pair}: no snapshot after 8 attempts")
    now, us = time.time_ns(), snap["microtimestamp"]
    for side, key in ((0, "bids"), (1, "asks")):
        for price, amount, oid in snap[key]:
            w.write(f"{now},{us},S,{oid},{side},{price},{amount},0,,\n")


async def record(pairs: list[str], out: Path, seconds: float, rotate_s: int) -> None:
    out.mkdir(parents=True, exist_ok=True)
    writers = {p: PairWriter(out, p, rotate_s) for p in pairs}
    end = time.time() + seconds
    backoff = 1.0
    ctx = ssl.create_default_context()
    while time.time() < end:
        try:
            async with websockets.connect(WS, ssl=ctx, max_size=None, open_timeout=20, ping_interval=20) as ws:
                for p in pairs:
                    for ch in ("live_orders", "live_trades"):
                        await ws.send(json.dumps({"event": "bts:subscribe", "data": {"channel": f"{ch}_{p}"}}))
                    writers[p].write(f"{time.time_ns()},0,R,0,0,0,0,0,,\n")
                tasks = [asyncio.create_task(snapshot(p, writers[p])) for p in pairs]
                backoff = 1.0
                while time.time() < end:
                    for t in tasks:
                        if t.done() and t.exception():
                            raise t.exception()  # reconnect instead of recording an unusable file
                    m = json.loads(await asyncio.wait_for(ws.recv(), 30))
                    ev, d = m.get("event"), m.get("data")
                    recv = time.time_ns()
                    if ev == "bts:request_reconnect":
                        break
                    if ev == "trade":
                        p = m["channel"].rsplit("_", 1)[1]
                        writers[p].write(
                            f"{recv},{d['microtimestamp']},T,{d['id']},{d['type']},{d['price_str']},{d['amount_str']},0,"
                            f"{d['buy_order_id']},{d['sell_order_id']}\n")
                    elif ev in KIND:
                        p = m["channel"].rsplit("_", 1)[1]
                        writers[p].write(
                            f"{recv},{d['microtimestamp']},{KIND[ev]},{d['id']},{d['order_type']},{d['price_str']},"
                            f"{d['amount_str']},{d.get('amount_traded', 0)},,\n")
                        if writers[p].maybe_rotate():
                            tasks.append(asyncio.create_task(snapshot(p, writers[p])))
                for t in tasks:
                    t.cancel()
        except Exception as e:  # network errors only end the connection, not the recording
            print(f"{time.strftime('%H:%M:%S')} reconnect after {type(e).__name__}: {e}", flush=True)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)
    for w in writers.values():
        w.close()
        print(w.pair, w.n, "rows")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pairs", default="btcusd,ethusd")
    ap.add_argument("--out", type=Path, default=Path("data/raw/bitstamp"))
    ap.add_argument("--seconds", type=float, default=3600)
    ap.add_argument("--rotate", type=int, default=10**9, help="seconds per file")
    a = ap.parse_args()
    asyncio.run(record(a.pairs.split(","), a.out, a.seconds, a.rotate))
