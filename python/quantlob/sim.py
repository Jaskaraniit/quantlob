"""Run the engine on a time window and return a result object."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cached_property
from typing import Callable, Iterable

import numpy as np

from . import _core
from .data.dataset import Dataset, Instrument

HORIZONS_MS = (1, 5, 10, 50, 100, 500, 1000, 5000, 10000, 30000)
HORIZONS_NS = [h * 1_000_000 for h in HORIZONS_MS]


@dataclass
class RunResult:
    config: dict
    instrument: Instrument
    orders: np.ndarray
    fills: np.ndarray
    equity: np.ndarray
    mids_after: np.ndarray  # [fill, horizon], ticks
    stats: dict
    market_volume: float  # units traded in the window by everybody, from the data
    t0: int
    t1: int
    extra: dict = field(default_factory=dict)

    @cached_property
    def metrics(self) -> dict:
        from .metrics import compute_metrics
        return compute_metrics(self)


EXTRAS = ("keep_features", "marks")


def compile_tape(ev: np.ndarray, *cfgs: dict) -> _core.MarketTape:
    """Rebuild book and features of a window once. The configurations must share tick and feature settings; the tape keeps
    the features that at least one of them reads."""
    keep = {"trade_imb_w1"} | {k for c in cfgs for k, w in c["strategy"].get("weights", {}).items() if w}
    return _core.MarketTape(ev, cfgs[0].get("features", {}), cfgs[0]["tick"], sorted(keep))


def traded_volume(ev: np.ndarray, t0: int, t1: int) -> int:
    m = (ev["ts"] >= t0) & (ev["ts"] < t1) & ((ev["type"] == 4) | (ev["type"] == 5))
    return int(ev["qty"][m].sum())


def run(ds: Dataset, cfg: dict, t0: int, t1: int, strategy: Callable | None = None, events: np.ndarray | None = None,
        tape: _core.MarketTape | None = None, volume: int | None = None) -> RunResult:
    """Simulate quoting in [t0, t1]. `events` may carry a pre-cut window, `tape` its compiled form and `volume` its traded
    volume, so that repeated runs on one window do not repeat that work. Results are bit-identical either way."""
    ev = ds.window(t0, t1) if events is None and (tape is None or volume is None) else events
    c = {**cfg, "t_start": int(t0), "t_end": int(t1)}
    r = _core.simulate(ev, c, HORIZONS_NS, strategy) if tape is None or strategy is not None else tape.simulate(c, HORIZONS_NS)
    c = {k: v for k, v in c.items() if k not in EXTRAS}  # what is written down on the way is no part of the configuration
    return RunResult(c, ds.instrument, r["orders"], r["fills"], r["equity"], r["mids_after"], r["stats"],
                     (traded_volume(ev, t0, t1) if volume is None else volume) / ds.instrument.qty_scale, t0, t1, {"shrinks": r["shrinks"], **{k: r[k] for k in ("order_features", "at_marks") if k in r}})


def run_many(ds: Dataset, cfgs: Iterable[dict], t0: int, t1: int, workers: int = 4, keep: Callable[[RunResult], object] = lambda r: r) -> list:
    """Run several configurations on one window in parallel (the engine releases the GIL). Order is preserved.
    The market is compiled once per feature setting and shared by all runs."""
    cfgs = list(cfgs)
    ev = ds.window(t0, t1)
    vol = traded_volume(ev, t0, t1)
    key = lambda c: json.dumps([c["tick"], c.get("features", {})], sort_keys=True, default=float)  # noqa: E731
    groups: dict[str, list[dict]] = {}
    for c in cfgs:
        groups.setdefault(key(c), []).append(c)
    tapes = {k: compile_tape(ev, *g) for k, g in groups.items() if len(g) > 2}  # compiling costs about one run
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(lambda c: keep(run(ds, c, t0, t1, events=ev, tape=tapes.get(key(c)), volume=vol)), cfgs))
