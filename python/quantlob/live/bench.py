"""How fast is the live chain, and when does it break? Messages of one exchange, given to the real chain, faster and faster.

Everything here is MEASURED on the computer that runs it. The input are 75 seconds of Bitstamp messages (tests/fixtures), or, where that
recording is not installed, 75 seconds of synthetic messages in the same format (synthetic.py). The result says which.
"""
from __future__ import annotations

import gzip
import json
import os
import platform
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

from . import synthetic
from .hub import ROOT
from .market import LiveMarket
from .paper import FAMILIES, make_config, split_latency
from .quality import SEC
from .venues import BitstampAdapter

FIXTURE = ROOT / "tests" / "fixtures" / "live_bitstamp.jsonl.gz"
SPEEDS = (1, 10, 30, 60, 100, 150)
OUT = ROOT / "results" / "livebench.json"


class Chain:
    """Adapter, normalizers, books, analytics, paper accounts, recorder: what the hub runs, without the network."""

    def __init__(self, symbols=("BTCUSD", "ETHUSD"), accounts: int = 0, record: Path | None = None):
        if FIXTURE.exists():
            with gzip.open(FIXTURE, "rt") as f:
                self.rows = [json.loads(x) for x in f]
        else:
            self.rows = synthetic.rows("bitstamp")
        self.t = self.rows[0][0]
        self.a = BitstampAdapter(clock=lambda: self.t)
        self.a.symbols = list(symbols)
        self.m = {s: LiveMarket(self.a.instrument(s), self.a.normalizer(s), clock=lambda: self.t) for s in symbols}
        self.accounts, self.record = accounts, record
        self.a._receive("open", self.t, "")
        # up to the first full books the messages are given one after the other
        i = 0
        while any(m.norm.state != "SYNCED" for m in self.m.values()):
            r = self.rows[i]
            self.t, i = r[0], i + 1
            if r[1] == "WS":
                self.a._receive("data", r[0], r[4])
                self.handle(self.a.waiting())
            elif r[2] in self.m:
                self.m[r[2]].take_snapshot(r[3], r[0], r[4])
        self.rows = [r for r in self.rows[i:] if r[1] == "WS" and any(s.lower() in r[4] for s in symbols)]
        for m in self.m.values():
            m.home = record or m.home
            if record:
                m.record(True)
            for k in range(accounts):
                f = FAMILIES[k % 4]
                cfg = make_config(m.instrument, f, dict(strategy=dict(base_half_spread=1.0, gamma=0.05, k=0.05, A=1.0, spread_mult=0.05, max_depth_ticks=5000, **(dict(weights=dict(imb1=1.0, ofi_w1=1.0)) if f == "signal" else {}))),
                                  mid=m.row()["mid"], latency=split_latency(0.4, 0.1, 0.4, 0.1), limits=dict(max_loss=1e9))
                m.start_account(f"{f} {k}", f, cfg)

    def handle(self, inbox: list) -> None:
        for s, m in self.m.items():
            mine = [x for x in inbox if x.symbol == s]
            if mine:
                m.handle(mine)

    def close(self) -> None:
        if self.record:
            for m in self.m.values():
                m.record(False)


def flat_out(burst: int = 1, **kw) -> dict:
    """All messages as fast as possible, `burst` at a time (1: every message goes through the whole chain alone)."""
    c = Chain(**kw)
    e0 = sum(m.count for m in c.m.values())
    d0 = sum(a.live.state(0)["stats"]["decisions"] for m in c.m.values() for a in m.accounts.values())
    q0 = sum(m.norm.q.trade_messages for m in c.m.values())
    cpu, t = time.process_time(), time.perf_counter()
    for i in range(0, len(c.rows), burst):
        for r in c.rows[i:i + burst]:
            c.t = r[0]
            c.a._receive("data", r[0], r[4])
        c.handle(c.a.waiting())
    s, cpu = time.perf_counter() - t, time.process_time() - cpu
    w = time.perf_counter()
    c.close()
    n = len(c.rows)
    out = dict(burst=burst, accounts=c.accounts, recorded=bool(c.record), messages=n, seconds=s, messages_per_s=n / s, events_per_s=(sum(m.count for m in c.m.values()) - e0) / s, us_per_message=s / n * 1e6, cpu_share=cpu / s,
               decisions_per_s=(sum(a.live.state(0)["stats"]["decisions"] for m in c.m.values() for a in m.accounts.values()) - d0) / s if c.accounts else 0.0, trades_per_s=(sum(m.norm.q.trade_messages for m in c.m.values()) - q0) / s)
    if c.record:
        out["seal_s"] = time.perf_counter() - w
        size = sum(f.stat().st_size for f in c.record.rglob("*") if f.is_file())
        raw = sum(len(r[4]) for r in c.rows)
        out |= dict(raw_mb_per_s=raw / 1e6 / s, bytes_per_message=size / n)
    return out


def paced(speed: float, seconds: float = 8.0, **kw) -> dict:
    """The rhythm of the recording, `speed` times as fast, in real time. The delay counts from the moment a message was due."""
    c = Chain(**kw)
    rows = c.rows
    due = (np.array([r[0] for r in rows]) - rows[0][0]) / SEC / speed
    rows = rows[: int(np.searchsorted(due, seconds))]
    delay = np.zeros(len(rows))
    cpu, t0, i, most = time.process_time(), time.perf_counter(), 0, 0
    while i < len(rows):
        now = time.perf_counter() - t0
        j = int(np.searchsorted(due[: len(rows)], now, "right"))
        if j <= i:
            time.sleep(min(0.001, max(0.0, due[i] - now)))
            continue
        j = min(j, i + 2000)
        most = max(most, j - i)
        for r in rows[i:j]:
            c.t = r[0]
            c.a._receive("data", r[0], r[4])
        c.handle(c.a.waiting())
        delay[i:j] = time.perf_counter() - t0 - due[i:j]
        i = j
    s = time.perf_counter() - t0
    k = delay[len(delay) // 10:] * 1e3
    return dict(speed=speed, messages=len(rows), messages_per_s=len(rows) / due[len(rows) - 1], seconds=s, delay_ms=dict(p50=float(np.median(k)), p90=float(np.quantile(k, 0.9)), p99=float(np.quantile(k, 0.99)), max=float(k.max())), largest_burst=most,
                cpu=(time.process_time() - cpu) / s, lasted_s=float(due[len(rows) - 1]), keeps_up=bool(np.median(delay[-len(delay) // 4:]) < 0.010))  # at the end the delay is still that of a batch, not of a backlog


def _child(name: str, kw: dict) -> dict:
    """One measurement in a process of its own, so that memory and caches start fresh."""
    r = subprocess.run([sys.executable, "-m", "quantlob.live.bench", name, json.dumps(kw)], capture_output=True, text=True, env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "OMP_NUM_THREADS": "1"}, timeout=120)
    if r.returncode:
        raise RuntimeError(r.stderr[-2000:])
    return json.loads(r.stdout)


def main() -> dict:
    out: dict = dict(created=time.strftime("%Y-%m-%d %H:%M", time.gmtime()), computer=f"{platform.machine()}, {os.cpu_count()} cores, Python {platform.python_version()}", input="75 s of Bitstamp BTC/USD and ETH/USD, order by order, 30,000 messages", kind="MEASURED")
    out["chain"] = [_child("flat_out", k) for k in (dict(), dict(accounts=1), dict(accounts=4), dict(accounts=4, record=True), dict(burst=64, accounts=4, record=True))]
    for r in out["chain"]:
        print(f"{r['burst']:3d} at a time, {r['accounts']} accounts{', recorded' if r['recorded'] else '':10s}: {r['messages_per_s']:9,.0f} messages/s, {r['decisions_per_s']:9,.0f} decisions/s, {r['rss_mb']:.0f} MB")
    out["stress"] = []
    for v in SPEEDS:
        r = _child("paced", dict(speed=v, accounts=1, record=True))
        out["stress"].append(r)
        print(f"{v:4d} times real time: {r['messages_per_s']:9,.0f} messages/s, delay {r['delay_ms']['p50']:.2f} / {r['delay_ms']['p99']:.2f} ms, CPU {100 * r['cpu']:.0f}%, {'keeps up' if r['keeps_up'] else 'FALLS BEHIND'}")
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    out["browser"] = old.get("browser")  # measured by the browser tests
    OUT.write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    kw = json.loads(sys.argv[2])
    with tempfile.TemporaryDirectory() as tmp:
        if kw.pop("record", False):
            kw["record"] = Path(tmp)
        res = dict(flat_out=flat_out, paced=paced)[sys.argv[1]](**kw)
    res["rss_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(json.dumps(res))
