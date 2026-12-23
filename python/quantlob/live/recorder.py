"""Keeps a live session: every message as received, every canonical event, one-second samples, paper accounts, interruptions.

    data/live/<id>/
        raw.jsonl.gz     one line per input of the normalizer, in order: messages, snapshots, openings, closings, clock advances
        events.npy/.json the canonical market tape: a Dataset like any recorded day
        meta.npy         for every event its receive time and the number of the raw line it came from
        samples.npz      what the live engine computed once per second
        paper.npz/.json  orders, fills, P&L path, configuration and commands of every paper account
        session.json     what, when, data quality, latencies, interruptions, hashes

Writing happens in its own thread. The market never waits for the disk.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import queue
import threading
import time
from pathlib import Path

import numpy as np

from ..data.dataset import EVENT_DTYPE, Dataset, Instrument

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parents[3]
HOME = ROOT / "data/live"
META = np.dtype([("recv", "<i8"), ("line", "<u4")])


SAVE_S = 5.0


def in_use(folder: Path) -> bool:
    """Is somebody still writing this recording?"""
    f = folder / "events.part"
    if not f.exists():
        return False
    if fcntl is None:  # no such locks on Windows: a file that changed in the last minute is in use
        return time.time() - f.stat().st_mtime < 60
    with open(f, "rb") as h:
        try:
            fcntl.flock(h, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
    return False


class Recorder:
    def __init__(self, folder: Path, ins: Instrument, venue: str, began: int, state: dict, before: np.ndarray, cut: int, level: str = ""):
        """`before`: market tape of the minutes before the recording, so that a strategy started now finds its warm-up on the tape.
        `cut`: first moment that follows from the raw lines."""
        folder.mkdir(parents=True, exist_ok=False)
        self.folder, self.ins, self.venue, self.began, self.cut = folder, ins, venue, began, cut
        self.lines = self.raw_bytes = self.events = 0
        self.failed = ""
        self.q: queue.SimpleQueue = queue.SimpleQueue()
        self.busy_ns = 0
        self.raw = gzip.open(folder / "raw.jsonl.gz", "wb", compresslevel=1)
        self.ev, self.meta = open(folder / "events.part", "wb"), open(folder / "meta.part", "wb")
        if fcntl:
            fcntl.flock(self.ev, fcntl.LOCK_EX | fcntl.LOCK_NB)  # ends with this process, however it ends: see `in_use`
        # What everything later depends on is on the disk before the first message is accepted.
        self.raw.write((json.dumps(["begin", began, state, cut], separators=(",", ":")) + "\n").encode())
        m = np.zeros(len(before), META)
        m["recv"] = began
        self.ev.write(before.tobytes())
        self.meta.write(m.tobytes())
        for f in (self.raw, self.ev, self.meta):
            f.flush()
        self.lines, self.events = 1, len(before)
        self.thread = threading.Thread(target=self._write, name=f"record {folder.name}", daemon=True)
        self.thread.start()
        (folder / "session.json").write_text(json.dumps(dict(id=folder.name, venue=venue, symbol=ins.symbol, level=level, status="recording", began=began, before=len(before))))  # a crash leaves a trace, see `recover`

    # --------------------------------------------------------------- inputs
    def _line(self, x: list) -> None:
        self.q.put(("raw", x))
        self.lines += 1

    def message(self, kind: str, recv: int, text: str) -> None:
        self._line([kind, recv, text])

    def snapshot(self, sent: int, recv: int, text: str) -> None:
        self._line(["snapshot", recv, text, sent])

    def advance(self, recv: int, ts: int) -> None:
        self._line(["advance", recv, ts])

    def add(self, ev: np.ndarray, recv: np.ndarray) -> None:
        """Canonical events. They belong to the last raw line."""
        if len(ev):
            m = np.zeros(len(ev), META)
            m["recv"], m["line"] = recv, max(0, self.lines - 1)
            self.events += len(ev)
            self.q.put(("events", ev.tobytes(), m.tobytes()))

    # -------------------------------------------------------------- writing
    def _write(self) -> None:
        saved = time.monotonic()
        while True:
            x = self.q.get()
            if x is None:
                return
            t = time.perf_counter_ns()
            try:
                if time.monotonic() - saved > SAVE_S:  # a crash costs the last seconds, not the last megabyte
                    saved = time.monotonic()
                    for f in (self.raw, self.ev, self.meta):
                        f.flush()
                if x[0] == "raw":
                    b = (json.dumps(x[1], separators=(",", ":")) + "\n").encode()
                    self.raw_bytes += len(b)
                    self.raw.write(b)
                else:
                    self.ev.write(x[1])
                    self.meta.write(x[2])
            except (OSError, ValueError) as e:  # a full disk must not stop the market data, but it must be seen
                self.failed = f"{type(e).__name__}: {e}"
            self.busy_ns += time.perf_counter_ns() - t

    def size(self) -> int:
        return sum(f.stat().st_size for f in self.folder.iterdir())

    def status(self) -> dict:
        return dict(id=self.folder.name, began=self.began, events=self.events, messages=self.lines, bytes=self.size(), waiting=self.q.qsize(), failed=self.failed)

    # ------------------------------------------------------------------ end
    def close(self, ended: int, samples: dict[str, np.ndarray], accounts: list, about: dict) -> dict:
        self._line(["end", ended, ""])
        self.q.put(None)
        self.thread.join(60)
        for f in (self.raw, self.ev, self.meta):
            f.close()
        return seal(self.folder, self.ins, self.venue, samples, accounts, about | dict(began=self.began, cut=self.cut, ended=ended, lines=self.lines, raw_bytes=self.raw_bytes, failed=self.failed))


def seal(folder: Path, ins: Instrument, venue: str, samples: dict, accounts: list, about: dict) -> dict:
    """Turn the open files of a recording into a dataset."""
    ev = np.fromfile(folder / "events.part", EVENT_DTYPE)
    np.save(folder / "meta.npy", np.fromfile(folder / "meta.part", META)[:len(ev)])
    if not len(ev):
        raise ValueError("nothing was recorded: the book never came into sync")
    ds = Dataset("events", ev, ins, int(ev["ts"][0]), int(ev["ts"][-1]), source=f"{venue} public feed, recorded live by QUANTLOB")
    ds.save(folder)
    for f in ("events.part", "meta.part"):
        (folder / f).unlink()
    np.savez_compressed(folder / "samples.npz", **samples)
    arrays, papers = {}, []
    for i, a in enumerate(accounts):
        r = a.result()
        for k in ("orders", "fills", "equity", "mids_after"):
            arrays[f"{i}_{k}"] = getattr(r, k)
        arrays[f"{i}_features"] = r.extra["features"]
        papers.append(dict(label=a.label, family=a.family, start=a.start, config={k: v for k, v in a.config.items()}, controls=a.controls, end=a.end, status=a.status, reason=a.reason, by=a.by, about=a.about, on_tape=a.warm_from >= ds.t0))
    np.savez_compressed(folder / "paper.npz", **arrays)
    (folder / "paper.json").write_text(json.dumps(papers, indent=1, default=float))
    from ..research.experiments import engine_version
    from .deploy import live_code
    doc = about | dict(engine=engine_version(), live_code=live_code(), id=folder.name, venue=venue, symbol=ins.symbol, status="complete", events=len(ev), t0=ds.t0, t1=ds.t1, tape_sha=ds.sha, raw_sha=hashlib.sha256((folder / "raw.jsonl.gz").read_bytes()).hexdigest()[:16],
                       size=sum(f.stat().st_size for f in folder.iterdir()), accounts=[p["label"] for p in papers])
    (folder / "session.json").write_text(json.dumps(doc, indent=1, default=float))
    return doc


def read_lines(folder: Path):
    """Raw lines of a recording, also of one that was cut off in the middle."""
    try:
        with gzip.open(folder / "raw.jsonl.gz", "rb") as f:
            for line in f:
                yield json.loads(line)
    except (EOFError, ValueError):
        return
