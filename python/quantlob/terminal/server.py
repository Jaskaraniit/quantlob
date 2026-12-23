"""Local server of the terminal: static files, system metrics, and the engine on demand.

Listens on 127.0.0.1 only; a server for visitors from outside is public.py, which can do much less. Simulations requested from the browser run on the VALIDATION window of the development data set;
the locked test window is not reachable from here, so trying things out cannot contaminate it.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import resource
import select
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import zipfile
from collections import OrderedDict
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np

from ..config import latency, merge
from ..data.adapters import load_dataset
from ..live.paper import NotReady
from ..live.venues import NotConfigured
from ..metrics import net_curve
from ..regression import fingerprint
from ..research.experiments import engine_version, load_study
from ..research.study import clean, reproduce
from ..research.validation import Split
from ..sim import compile_tape, run, traded_volume
from .export import SITE, build, dataset_names
from .frames import View, home, give_back

TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}
ENGINE = engine_version()
_jobs, _work = [0], threading.RLock()  # _work: one computation at a time, because a large day needs gigabytes for a moment
_waiting_jobs = [0]


@lru_cache(maxsize=1)
def development(name: str):
    """(development data, split, study, events of the validation window). The test window is physically absent."""
    if name not in dataset_names():
        raise KeyError(f"unknown dataset {name}")
    doc = load_study(home(name)[0] / f"{name}.json")
    split = Split(*(tuple(doc["split"][k]) for k in ("train", "validation", "test")))
    ds = split.development(load_dataset(name))
    ev = ds.window(*split.validation)
    return ds, split, doc, ev


def _number(q: dict, key: str, lo: float, hi: float) -> float:
    try:
        v = float(q[key])
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"{key.replace('_', ' ')}: a number is needed") from None
    if not lo <= v <= hi:
        raise ValueError(f"{key.replace('_', ' ')}: must be between {lo:g} and {hi:g}")
    return v


def simulate(q: dict) -> dict:
    ds, split, doc, ev = development(q["dataset"])
    _, reg = home(q["dataset"])
    ids = doc["test"]["experiments"]
    kind = int(_number(q, "kind", 0, 3))
    family = ("fixed", "avellaneda_stoikov", "inventory_aware", "signal")[kind]
    base = reg.load(ids[family])["config"]
    u = ds.instrument.qty_scale
    s = base["strategy"]
    cfg = merge(base, {"latency": latency(_number(q, "latency_ms", 0, 1000)), "queue.kind": int(_number(q, "queue", 0, 4)), "risk.max_pos": max(1, int(_number(q, "max_pos", 1 / u, 1e9 / u) * u)),
                       "strategy": dict(base_half_spread=_number(q, "base_half_spread", 0, 1e7), gamma=_number(q, "gamma", 1e-12, 1e4), spread_mult=_number(q, "spread_mult", 0, 100), inv_penalty=_number(q, "inv_penalty", 0, 100),
                                        quote_qty=max(1, int(_number(q, "quote_qty", 1 / u, 1e9 / u) * u)), weights={k: v * _number(q, "signal_x", -10, 10) for k, v in s.get("weights", {}).items()})})
    t = time.perf_counter()
    r = run(ds, cfg, *split.validation, events=ev)
    ms = (time.perf_counter() - t) * 1e3
    ts, net = net_curve(r)
    i = np.searchsorted(ts, np.arange(r.t0, r.t1 + 1, 60 * 10**9), side="right") - 1
    return dict(dataset=q["dataset"], window="validation", metrics=r.metrics, ms=ms, curve=net[np.maximum(i, 0)].round(4))


def engine_test(q: dict) -> dict:
    """Both engine paths on the same window, timed, and compared byte by byte."""
    ds, split, doc, ev = development(q["dataset"])
    cfg = home(q["dataset"])[1].load(doc["test"]["experiments"][doc["primary"]])["config"]
    vol = traded_volume(ev, *split.validation)

    def best(f, n=3):
        out = []
        for _ in range(n):
            t = time.perf_counter()
            x = f()
            out.append((time.perf_counter() - t) * 1e3)
        return x, min(out)

    tape, compile_ms = best(lambda: compile_tape(ev, cfg))
    a, book_ms = best(lambda: run(ds, cfg, *split.validation, events=ev, volume=vol))
    b, tape_ms = best(lambda: run(ds, cfg, *split.validation, events=ev, volume=vol, tape=tape))
    t = time.perf_counter()
    x = fingerprint(a)
    metrics_ms = (time.perf_counter() - t) * 1e3
    return dict(events=len(ev), compile_ms=compile_ms, book_ms=book_ms, tape_ms=tape_ms, metrics_ms=metrics_ms, identical=x == fingerprint(b))


# -------------------------------------------------------------- data on request
_views: OrderedDict[str, View] = OrderedDict()
_door = threading.Lock()
KEEP_EVENTS, KEEP_BYTES = 12_000_000, 256_000_000  # what stays in memory: open days, counted in messages, and finished pieces
PIECE = re.compile(r"/data/(session|exp|market|orders)/([A-Za-z0-9_@.~-]+)(?:/(\d+))?\.js")


def view(key: str) -> View:
    """A study day. The latest ones stay open with their engine runs: up to three, fewer when they are large."""
    with _door:
        if key not in _views and key.startswith("live_"):
            from ..live.view import SessionView
            _views[key] = SessionView(key)
        elif key not in _views:
            if key.partition("@")[0] not in dataset_names():
                raise FileNotFoundError(f"unknown study {key}")
            _views[key] = View(key)
        _views.move_to_end(key)
        while len(_views) > 3 or (len(_views) > 1 and sum(len(v.events) for v in _views.values()) > KEEP_EVENTS):
            _views.popitem(last=False)
        return _views[key]


def owner(run: str) -> str:
    """The view a run belongs to: runs of other days carry it in their name, registered ones are looked up."""
    if "~" in run:
        return run.partition("~")[0]
    from ..research.demo import registry as demo_registry
    from ..research.experiments import Registry
    reg = demo_registry() if run.startswith("DEMO") else Registry()
    if run not in reg.ids():
        raise FileNotFoundError(f"unknown run {run}")
    return reg.load(run)["dataset"]["name"].removesuffix("_dev")


_pieces: OrderedDict[tuple, bytes] = OrderedDict()


class Gone(Exception):
    """The page that asked was closed before its turn came."""


def piece(kind: str, key: str, k: int, waiting=lambda: True) -> bytes:
    """A data file that is not on disk, made from the installed market data in the same way as the static build makes it.
    `waiting` tells whether somebody still waits: work for closed pages would only hold up the open ones."""
    at = kind, key, k
    if (out := _pieces.get(at)) is not None:
        return out
    with _work:
        if at not in _pieces:
            if not waiting():
                raise Gone
            _pieces[at] = view(key if kind in ("session", "market") else owner(key)).text(kind, key, k, level=1).encode()
            give_back()
        _pieces.move_to_end(at)
        out = _pieces[at]
        while len(_pieces) > 1 and sum(map(len, _pieces.values())) > KEEP_BYTES:
            _pieces.popitem(last=False)
        return out


def open_view(q: dict) -> dict:
    """What the page needs to switch to another installed session: its times and the cards of its runs."""
    from .export import experiment_card
    v = view(str(q["key"]))
    if str(q["key"]).startswith("live_"):
        return dict(meta=v.meta(), cards=[experiment_card(v.outcome(i)[0]) for i in v.ids().values()])
    prim = v.ids()[v.doc["primary"]]
    cards = [experiment_card(v.outcome(i)[0]) for f, i in v.ids().items() if not f.startswith("baseline") or i == prim]
    return dict(meta=v.meta(), cards=cards)


def health() -> dict:
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return dict(ok=True, engine=ENGINE, load=os.getloadavg()[0], cores=os.cpu_count(), rss_mb=rss / (1024**2 if sys.platform == "darwin" else 1024), jobs=_jobs[0], live=importlib.util.find_spec("websockets") is not None)


POST = {"/api/simulate": simulate, "/api/enginetest": engine_test, "/api/view": open_view, "/api/reproduce": lambda q: reproduce(str(q["id"]))}


# ---------------------------------------------------------------- live markets
# PAPER is the highest level of execution. There is no request here that could reach an exchange's order entry: the live package
# has no such function, reads no credentials, and the list below is everything the page can ask for.
_hub = None


def hub():
    global _hub
    with _door:
        if _hub is None:
            from ..live.hub import LiveHub
            _hub = LiveHub()
        return _hub


def _finish(sid: str) -> None:
    """Compare a finished recording with its replay and write the report. In a process of its own: the live markets go on."""
    subprocess.Popen([sys.executable, "-m", "quantlob", "live-report", sid], env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def live_open(q: dict) -> dict:
    h = hub()
    h.call(h.open(str(q["key"])))
    return h.status()


def live_close(q: dict) -> dict:
    h = hub()
    h.call(h.close(str(q["key"])))
    return h.status()


def live_start(q: dict) -> dict:
    keys = ("source", "watch", "latency_ms", "fees", "queue", "quote_notional", "limits", "record", "resume", "seed")
    return hub().start(str(q["key"]), str(q["strategy"]), **{k: q[k] for k in keys if q.get(k) is not None})


def _market(q: dict):
    m = hub().markets.get(str(q["key"]))
    if m is None:
        raise KeyError(f"{q['key']} is not connected")
    return m


def live_command(q: dict) -> dict:
    m, op = _market(q), str(q["op"])
    if q.get("account") and q["account"] not in m.accounts:
        raise KeyError(f"no paper account {q['account']}")
    more = {}
    if op in ("limit", "market"):
        ins, side = m.instrument, {"BUY": 1, "SELL": -1}[str(q["side"]).upper()]
        more = dict(side=side, qty=round(_number(q, "size", 1 / ins.qty_scale, 1e6) * ins.qty_scale), price=round(_number(q, "price", ins.tick_value, 1e9) * ins.price_scale) if op == "limit" else 0)
    elif op == "cancel":
        more = dict(order=int(_number(q, "order", 0, 1e9)))
    elif op == "stop":
        more = dict(reason=str(q.get("reason", "stopped"))[:60])
    return dict(accounts={a.label: a.view(m.ins.tick)["status"] for a in m.command(q.get("account"), op, **more)})


def live_kill(q: dict) -> dict:
    """STOP: every simulated order of every market is cancelled and no strategy decides any more. Market data, analytics and recordings go on."""
    n = 0
    for m in list(hub().markets.values()):
        with m.lock:
            run = [k for k, a in m.accounts.items() if a.status in ("RUNNING", "WATCHING", "FLATTENING")]
            for k in run:
                m.command(k, "stop", reason="kill switch")
                n += 1
    return dict(stopped=n)


def live_record(q: dict) -> dict:
    m = _market(q)
    doc = m.record(bool(q["on"]))
    if doc:
        _finish(doc["id"])
    return dict(finished=doc and doc["id"], recording=m.recorder.status() if m.recorder else None)


def live_settings(q: dict) -> dict:
    m = _market(q)
    if "resume" in q:
        m.resume_after = bool(q["resume"])
    if "stale_s" in q:
        m.stale_s = _number(q, "stale_s", 1, 600)
    return dict(resume=m.resume_after, stale_s=m.stale_s)


def live_compare(q: dict) -> dict:
    from ..live.sessions import Session, compare
    return compare(Session(str(q["id"])))


LIVE_POST = {"open": live_open, "close": live_close, "start": live_start, "command": live_command, "kill": live_kill, "record": live_record, "settings": live_settings, "compare": live_compare}


# ------------------------------------------------------------ recordings
def session_discard(q: dict) -> dict:
    from ..live.sessions import discard
    return discard(str(q["id"]), str(q.get("confirm", "")))


def session_restore(q: dict) -> dict:
    from ..live.sessions import restore
    return restore(str(q["name"]))


SESSION_POST = {"discard": session_discard, "restore": session_restore}  # recordings are moved aside and back, never erased
LIVE_FILES = {"model.json": "application/json", "alerts.json": "application/json", "report.pdf": "application/pdf", "report.json": "application/json", "compare.json": "application/json", "seconds.csv": "text/csv", "trades.csv": "text/csv", "paper_orders.csv": "text/csv", "paper_fills.csv": "text/csv", "dataset.zip": "application/zip"}


def live_file(sid: str, name: str) -> bytes:
    from ..live.sessions import Session
    s = Session(sid)
    if name == "dataset.zip":  # everything a replay needs, on this or another computer
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            for f in ("events.npy", "events.json", "meta.npy", "raw.jsonl.gz", "samples.npz", "paper.npz", "paper.json", "session.json"):
                z.write(s.folder / f, f"data/live/{sid}/{f}")
        return out.getvalue()
    if name == "alerts.json":  # alerts and health of the feed while it was recorded
        return json.dumps(clean({k: s.info.get(k) for k in ("alerts", "health", "incidents", "audits", "latency", "quality")})).encode()
    return (s.folder / name).read_bytes()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, body: bytes, kind: str = "application/json", code: int = 200) -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):  # the page moved on before the answer was there
            self.close_connection = True

    def _json(self, x, code: int = 200) -> None:
        self._send(json.dumps(clean(x)).encode(), code=code)

    def _same_site(self) -> bool:
        """Refuse requests that another web page sends to this port."""
        host, origin = self.headers.get("Host", ""), self.headers.get("Origin")
        return host.split(":")[0] in ("127.0.0.1", "localhost") and (origin is None or urlparse(origin).netloc == host)

    def _waiting(self) -> bool:
        """Is the other end of the connection still there?"""
        try:
            ready, _, _ = select.select([self.connection], [], [], 0)
            return not ready or self.connection.recv(1, socket.MSG_PEEK) != b""
        except OSError:
            return False

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if not self._same_site():
            return self._json({"error": "not allowed"}, 403)
        if path == "/health":
            from .public import state
            return self._json(state())
        if path == "/api/health":
            return self._json(health())
        if path == "/api/live/status":
            return self._json(hub().status())
        if path == "/api/live/sessions":
            from ..live.sessions import sessions
            return self._json(sessions())
        if path == "/api/session/discarded":
            from ..live.sessions import discarded
            return self._json(discarded())
        if path == "/api/system":
            return self._json(health() | (dict(system=_hub.system()) if _hub is not None else {}) | dict(waiting=_waiting_jobs[0], cache_mb=sum(map(len, _pieces.values())) / 1e6, views=len(_views)))
        if path == "/api/live/stream":
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            return self._live(q.get("key", ""), q.get("account", ""), q.get("windows", ""))
        if (m := re.fullmatch(r"/api/live/file/([A-Za-z0-9_-]+)/([a-z_]+\.[a-z]+)", path)) and m[2] in LIVE_FILES:
            try:
                return self._send(live_file(m[1], m[2]), LIVE_FILES[m[2]])
            except FileNotFoundError:
                return self._json({"error": "this file does not exist yet"}, 404)
        f = (SITE / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
        if f.is_file() and f.is_relative_to(SITE.resolve()):
            return self._send(f.read_bytes(), TYPES.get(f.suffix, "application/octet-stream"))
        if m := PIECE.fullmatch(path):
            try:
                return self._send(piece(m[1], m[2], int(m[3] or 0), self._waiting), TYPES[".js"])
            except (Gone, BrokenPipeError, ConnectionResetError):
                return None
            except (FileNotFoundError, KeyError, ValueError) as e:
                return self._json({"error": str(e.args[0] if e.args else e)}, 404)
        self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        size = self.headers.get("Content-Length") or "0"
        if not size.isdigit() or int(size) > 100_000:
            self.close_connection = True  # the body stays unread, so the connection cannot carry another request
            return self._json({"error": "request too large"}, 413)
        body = self.rfile.read(int(size))  # always taken off the connection, or it would be read as the next request
        live = LIVE_POST.get(path.removeprefix("/api/live/")) if path.startswith("/api/live/") else None
        if path.startswith("/api/session/"):
            live = SESSION_POST.get(path.removeprefix("/api/session/"))
        if not self._same_site() or (path not in POST and live is None):
            return self._json({"error": "not allowed"}, 403)
        try:
            q = json.loads(body)
            if not isinstance(q, dict):
                raise ValueError("a JSON object is needed")
            if live is not None:  # never behind a computation: a stop has to work at once
                return self._json(live(q))
            _waiting_jobs[0] += 1
            try:
                with _work:
                    out = POST[path](q)
                    give_back()
            finally:
                _waiting_jobs[0] -= 1
            _jobs[0] += 1
            self._json(out)
        except (KeyError, ValueError, FileNotFoundError, NotReady, NotConfigured) as e:
            self._json({"error": str(e.args[0] if e.args else e)}, 400)
        except Exception as e:  # the page must learn about a failure, not wait for an answer
            traceback.print_exc()
            self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def _live(self, key: str, account: str, windows: str) -> None:
        """Server-sent events of one live market: a complete picture, then ten times a second what is new."""
        from ..live.stream import Viewer
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        h = hub()
        v = Viewer(h, key, account, windows)
        h.viewers += 1
        try:
            while True:
                t = time.monotonic()
                x = v.news() if not v.fresh else None
                if x is None:
                    x = v.hello() or dict(type="wait", status=h.status())
                self.wfile.write(f"data: {json.dumps(clean(x), separators=(',', ':'))}\n\n".encode())
                self.wfile.flush()
                if x["type"] == "gone":
                    return
                time.sleep(max(0.02, (0.1 if x["type"] != "wait" else 0.4) - (time.monotonic() - t)))
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            h.viewers -= 1
            h.last_viewer = time.monotonic()

    def log_message(self, *a) -> None:
        pass


def serve(port: int = 8765, demo: bool = False) -> None:
    if not dataset_names():  # a fresh copy: no market data, no study
        from ..research.demo import build_demo
        print("Building the synthetic market and its study, about half a minute")
        build_demo(log=lambda *a, **k: None)
    if not (SITE / "data/index.js").exists():
        print("Building the terminal")
        print(build())
    at = "/?demo" if demo else ""
    print(f"QUANTLOB terminal: http://127.0.0.1:{port}{at}  (Ctrl+C to stop)", flush=True)
    ThreadingHTTPServer.daemon_threads = True

    def leave(*_) -> None:
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, leave)
    threading.Thread(target=_rescue, daemon=True).start()
    try:
        ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if _hub is not None:  # recordings get their ending, paper strategies stop
            _hub.stop()


def _rescue() -> None:
    """Recordings that an earlier crash cut off become sessions again, and get their comparison and report."""
    from ..live.sessions import recover
    try:
        for i in recover():
            _finish(i)
    except Exception:  # noqa: BLE001  the server works without them
        traceback.print_exc()
