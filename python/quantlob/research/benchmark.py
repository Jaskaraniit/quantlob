"""Speed on a real NASDAQ day and on a synthetic stream, with the Python reference engine for scale."""
from __future__ import annotations

import json
import platform
import resource
import subprocess
import time
from pathlib import Path

import numpy as np

from .. import _core
from ..config import base_config, latency, merge
from ..data.adapters import load_dataset
from ..data.dataset import SEC, Dataset
from ..data.markets import Universe
from ..reference import RefSim
from ..sim import RunResult, compile_tape, run, traded_volume
from .experiments import ROOT, Registry, engine_version


def _best(fn, n=5) -> float:
    out = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        out.append(time.perf_counter() - t)
    return min(out)


def largest_day() -> dict | None:
    """The busiest installed session: does the speed of a small day hold when the book is large and the day has millions of messages?"""
    u = Universe()
    s = max((s for m in u.markets for s in u.sessions(m) if s.source == "itch"), key=lambda s: s.info["events_n"], default=None)
    if s is None:
        return None
    ds = Dataset.load(s.file, mmap=True)
    ev, n = np.array(ds.events), len(ds)
    cfg = merge(base_config(ds, latency=latency(1.0)), {"strategy.kind": 0, "t_start": ds.t0 + 1500 * SEC, "t_end": ds.t1 - 1200 * SEC})
    book, sim = _best(lambda: _core.OrderBook().apply(ev), 2), _best(lambda: _core.simulate(ev, cfg, [SEC]), 2)
    return dict(dataset=f"{s.market}, {s.day}", events=n, book_events_per_s=n / book, sim_events_per_s=n / sim, sim_seconds=sim, day_seconds=(ds.t1 - ds.t0) / SEC)


def run_benchmark() -> dict:
    # first, while this process is still small: Linux hands the parent's peak memory on to a child process
    native = json.loads(subprocess.run([str(ROOT / "build/bench"), "1000000"], capture_output=True, text=True, check=True).stdout)
    ds = load_dataset("lobster_MSFT")
    ev, n = ds.events, len(ds)
    cfg = merge(base_config(ds, latency=latency(1.0)), {"strategy.kind": 0, "t_start": ds.t0 + 900 * SEC, "t_end": ds.t1 - 900 * SEC})
    holder = {}
    book = _best(lambda: _core.OrderBook().apply(ev), 9)
    sim = _best(lambda: holder.update(r=_core.simulate(ev, cfg, [SEC])))
    o, peak = holder["r"]["stats"]["orders"], resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    t0 = ds.t0 + 1800 * SEC
    cut = ds.window(t0, t0 + 600 * SEC, warmup_s=5, tail_s=1)
    py = _best(lambda: RefSim(100, 0.5, 100, 1000, t0, t0 + 600 * SEC, 400_000, 100_000, 500_000).run(cut), 1)
    cc = _best(lambda: _core.simulate(cut, merge(cfg, {"t_start": t0, "t_end": t0 + 600 * SEC}), [SEC]))
    # many configurations on one window: the market is compiled once, then every run reads the tape
    study = json.loads((ROOT / "results/lobster_MSFT.json").read_text())
    frozen = Registry().load(study["test"]["experiments"][study["primary"]])["config"]
    win = (ds.t0 + 900 * SEC, ds.t1 - 900 * SEC)
    tape, vol = compile_tape(ev, frozen), traded_volume(ev, *win)
    compiled = _best(lambda: compile_tape(ev, frozen), 3)
    one = _best(lambda: holder.update(s=run(ds, frozen, *win, events=ev, tape=tape, volume=vol)))
    live = _best(lambda: run(ds, frozen, *win, events=ev, volume=vol))
    r: RunResult = holder["s"]

    def metrics() -> None:
        r.__dict__.pop("metrics", None)
        assert r.metrics
    tiny = ev[:1]
    idle = merge(cfg, {"t_start": int(tiny["ts"][0]), "t_end": int(tiny["ts"][0]) + 1})
    boundary = _best(lambda: [_core.simulate(tiny, idle, [SEC]) for _ in range(200)]) / 200
    cpu = next((x.split(":")[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines() if x.startswith("model name")), platform.processor())
    out = dict(engine=engine_version(), cpu=cpu, threads=1, real=dict(dataset="MSFT, full NASDAQ day", events=n, book_events_per_s=n / book, sim_events_per_s=n / sim, sim_seconds=sim,
               orders=o, orders_per_s=o / sim), synthetic=native, python_reference_events_per_s=len(cut) / py, speedup_over_python=py / cc,
               sweep_events_per_s=n / one, tape_compile_ms=compiled * 1e3, frozen_sim_events_per_s=n / live, decisions_per_s=r.stats["decisions"] / one,
               boundary_us=boundary * 1e6, metrics_ms=_best(metrics) * 1e3, peak_memory_mb=peak)
    holder.clear()
    if big := largest_day():
        out["large"] = big
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results/benchmark.json").write_text(json.dumps(out, indent=1))
    from ..terminal.export import records
    records()
    return out
