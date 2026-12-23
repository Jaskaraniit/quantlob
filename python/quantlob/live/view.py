"""A recorded live session as a study day of the terminal: the same pieces as any historical session, made from the recorded files.

Paper accounts are not taken from the recording. They are run again on the recorded tape and have to equal the recorded ones,
byte for byte, before anything is shown.
"""
from __future__ import annotations

from collections import OrderedDict
from functools import cached_property
from threading import RLock

from ..data.dataset import SEC
from ..published import study_file
from ..research import analysis, hawkes
from ..terminal.explain import explain
from ..terminal.frames import TAIL_S, View, window_seconds
from .paper import replay
from .quality import MS
from .sessions import Session

PREFIX = "live_"


class SessionView(View):
    def __init__(self, key: str):  # deliberately without the study registry of View.__init__
        self.key = self.name = key
        self.day, self.test = "", False
        self.session = s = Session(key.removeprefix(PREFIX))
        self.ds = s.dataset
        self.lock, self.runs = RLock(), OrderedDict()
        self.t0 = max(int(s.info["cut"]), self.ds.t0) // SEC * SEC
        self.t1 = self.ds.t1
        if self.t1 - self.t0 < 3 * SEC:
            raise FileNotFoundError(f"{key} is shorter than three seconds")
        self.end = self.t1 + TAIL_S * SEC
        self.study = f"{s.info['venue']}_{s.info['symbol'].lower()}"
        self.has_study = study_file(self.study).exists()

    @cached_property
    def doc(self) -> dict:
        """What the one-second series need from a study. Measured on this session, because it is about this session."""
        T, ev = (self.t1 - self.t0) / SEC, self.events
        flow = hawkes.streams(ev, self.t0, self.t1)
        p = {k: hawkes.fit(t, T) for k, t in flow.items()}
        try:
            thr = analysis.regime_thresholds(self.ds, self.t0, self.t1)
        except (ValueError, IndexError):
            thr = dict(vol=0.0, trend=0.0, depth=0.0, spread=0.0)
        return dict(calibration=dict(features=dict(windows=[10, 50, 100, 500]), hawkes=p), regime_thresholds=thr, primary=next(iter(self.ids()), ""), day_clock=True)

    @cached_property
    def window_s(self) -> int:
        return window_seconds(len(self.events) / ((self.t1 - self.t0) / SEC))

    @property
    def free(self) -> bool:
        return True

    def ids(self) -> dict[str, str]:
        out = {}
        for i, p in enumerate(self.session.papers):
            if p["on_tape"]:
                n = p["family"] if p["family"] not in out else f"{p['family']} {i + 1}"
                out[n] = f"{self.key}~{i}"
        return out

    def outcome(self, rid: str) -> list:
        with self.lock:
            if rid in self.runs:
                self.runs.move_to_end(rid)
                return self.runs[rid]
            if rid not in self.ids().values():
                raise FileNotFoundError(f"unknown run {rid}")
            i = int(rid.split("~")[1])
            p, was = self.session.papers[i], self.session.paper(i)
            r = replay(self.ds, p["config"], p["controls"], p["start"], p["end"])
            bad = [k for k in ("orders", "fills") if getattr(r, k).tobytes() != was[k].tobytes()]
            if bad:
                raise AssertionError(f"{rid}: the replay differs from the recorded account in {', '.join(bad)}")
            r.t1 = max(p["end"], p["start"] + SEC)
            lat = p["config"]["latency"]
            rec = dict(id=rid, created="", role="paper account, recorded live", note=str(p["about"].get("settings", "")), dataset=dict(name=self.key, sha=self.ds.sha), window=[int(r.t0), int(r.t1)], strategy=p["family"], latency=lat,
                       latency_ms=sum(lat[k] for k in ("feed_ns", "decision_ns", "network_ns", "exchange_ns")) / MS, queue_model=p["about"].get("queue", ""), seed=p["config"]["seed"], engine="live", config={k: v for k, v in r.config.items() if k != "controls"}, results=r.metrics, stats=r.stats, primary=i == 0)
            self.runs[rid] = [rec, r, None]
            while len(self.runs) > 5:
                self.runs.popitem(last=False)
            return self.runs[rid]

    def result(self, rid: str):
        with self.lock:
            out = self.outcome(rid)
            if out[2] is None:
                out[2] = explain(out[1], out[1].orders["ts_decision"], self.session.paper(int(rid.split("~")[1]))["features"])
            return tuple(out)

    def text(self, kind: str, rid: str = "", k: int = 0, level: int = 7, near=None) -> str:
        return super().text(kind, rid, k, level, None)

    def meta(self) -> dict:
        i, ins, ids = self.session.info, self.ds.instrument, self.ids()
        return dict(name=self.key, study=self.study if self.has_study else None, day=None, live_session=self.session.id, symbol=ins.symbol, market=ins.symbol, venue=i["venue"].upper(), asset="Crypto spot", label="recorded live session", source="recorded live", free=True, demo=False, sha=self.ds.sha, events=int(len(self.ds)),
                    level=i.get("level"), instrument=dict(symbol=ins.symbol, tick=ins.tick_value, qty_scale=ins.qty_scale, unit=ins.unit, currency=ins.currency), day_clock=True, t0=int(self.t0), t1=int(self.t1), primary=next(iter(ids), ""), experiments=ids, window_s=self.window_s, windows=self.windows, stats=dict(spread_ticks=10),
                    days=[], split=dict(train=[int(self.t0)] * 2, validation=[int(self.t0)] * 2, test=[int(self.t0), int(self.t1)]))


__all__ = ["SessionView", "PREFIX"]
