"""The terminal for everybody: the same screens behind a server that cannot be told to do anything.

    python -m quantlob serve --public --host 0.0.0.0 --port 8080 [--live] [--paper]

What a visitor can reach, and nothing else:

    GET   the files of the site; /health; with --live, the state and the stream of the markets that the operator opened
    POST  one simulation at a time on the synthetic market, a few per minute, every number inside fixed bounds

Markets are opened, and paper strategies started, by the command line and by nobody else. There is no path from a request to a file outside
the site, to a program, to a recording, or to an exchange. Order entry does not exist in this program at all, see safety.py.
"""
from __future__ import annotations

import gzip
import json
import signal
import threading
import time
from collections import deque
from functools import lru_cache
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .. import about
from ..live.paper import NotReady
from ..research.demo import NAME as DEMO
from . import server

MARKETS = ("bitstamp:BTCUSD", "bitstamp:ETHUSD")
PAPER = ("fixed", "inventory_aware", "signal")
LIMITS = dict(max_loss=50.0, max_notional=2000.0)  # virtual dollars per account
SIMULATIONS_PER_MINUTE, STREAMS, REQUESTS = 30, 40, 64
READ_ONLY = "This public copy is read-only. On your own computer everything can be changed: python -m quantlob serve"
TYPES = server.TYPES | {".png": "image/png", ".svg": "image/svg+xml", ".json": "application/json", ".pdf": "application/pdf", ".txt": "text/plain; charset=utf-8", ".xml": "application/xml", ".webp": "image/webp"}
SAFE = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "SAMEORIGIN",
        "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'"}


@lru_cache(maxsize=80)
def squeeze(body: bytes) -> bytes:
    return gzip.compress(body, 5)


class Desk:
    """What the operator switched on. Opens the markets, keeps them open, and starts the paper accounts once each book is right."""

    def __init__(self, site: Path, live: bool = False, paper: bool = False, markets: tuple[str, ...] = MARKETS):
        self.site, self.live, self.paper, self.markets = Path(site).resolve(), live or paper, paper, markets
        self.runs: deque[float] = deque()
        self.began, self.streams, self.gate, self.door = time.time(), 0, threading.Lock(), threading.BoundedSemaphore(REQUESTS)
        self.waiting: dict[tuple[str, str], str] = {(k, f): "waiting for the book" for k in markets for f in PAPER} if paper else {}

    def start(self) -> None:
        if not self.live:
            return
        h = server.hub()
        h.viewers += 1  # the operator watches too: the markets stay open when no page is
        for k in self.markets:
            h.call(h.open(k))
        if self.paper:
            threading.Thread(target=self._strategies, name="public desk", daemon=True).start()

    def _strategies(self) -> None:
        while self.waiting:
            for key, family in list(self.waiting):
                try:
                    server.hub().start(key, family, limits=LIMITS, resume=True)
                    del self.waiting[key, family]
                except (NotReady, KeyError, ValueError) as e:
                    self.waiting[key, family] = str(e.args[0] if e.args else e)
            time.sleep(5)

    def may_simulate(self) -> bool:
        """At most so many per minute, for all visitors together."""
        with self.gate:
            t = time.monotonic()
            while self.runs and self.runs[0] < t - 60:
                self.runs.popleft()
            if len(self.runs) >= SIMULATIONS_PER_MINUTE:
                return False
            self.runs.append(t)
            return True


def state(desk: Desk | None = None) -> dict:
    """Answer of /health. No paths, no settings of the machine, no names."""
    from ..data.adapters import available
    a = about.about()
    out = dict(status="ok", engine=dict(available=True, version=a["engine"]), data=dict(synthetic_market=available(DEMO), published_results=a["data"]), version=a["version"], commit=a["commit"], execution="PAPER ONLY", mode="public, read-only" if desk else "local")
    if desk:
        h = server._hub
        out |= dict(uptime_s=int(time.time() - desk.began), live=dict(enabled=desk.live, markets={k: m.book_status for k, m in list(h.markets.items())} if h else {}), paper=dict(enabled=desk.paper))
    return out


class Handler(server.Handler):
    desk: Desk
    server_version, sys_version = "quantlob", ""

    def end_headers(self) -> None:
        for k, v in SAFE.items():
            self.send_header(k, v)
        super().end_headers()

    def _say(self, x, code: int = 200) -> None:
        self._json(x, code)

    def do_GET(self) -> None:
        with self.desk.door if "/live/stream" not in self.path else threading.Lock():
            self._get()

    do_HEAD = do_GET

    def _send(self, body: bytes, kind: str = "application/json", code: int = 200) -> None:
        """Texts are sent compressed where the browser takes it: a study is 800 kB of numbers, or 170 kB of gzip."""
        zipped = len(body) > 1400 and kind.split(";")[0] in ("text/html", "text/css", "text/javascript", "application/json", "image/svg+xml") and "gzip" in self.headers.get("Accept-Encoding", "")
        body = squeeze(body) if zipped else body
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache" if kind.startswith(("text", "application/json")) else "public, max-age=86400")
        if zipped:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    def _get(self) -> None:
        u, d = urlparse(self.path), self.desk
        path = u.path.removeprefix("/terminal") if u.path.startswith("/terminal/api/") else u.path
        if path == "/health":
            return self._say(state(d))
        if path == "/api/health":
            return self._say(server.health() | dict(live=d.live, public=True))
        if path == "/api/system":
            return self._say(server.health() | dict(live=d.live) | (dict(system=server._hub.system()) if server._hub is not None else {}))
        if path in ("/api/live/sessions", "/api/session/discarded"):
            return self._say([])
        if path == "/api/live/status" and d.live:
            return self._say(self._status())
        if path == "/api/live/stream" and d.live:
            return self._stream(u.query)
        if path.startswith("/api/"):
            return self._say({"error": READ_ONLY if d.live else "This public copy has no live data. " + READ_ONLY}, 404)
        f = (d.site / path.lstrip("/")).resolve()
        if f.is_relative_to(d.site) and f.is_dir():
            if not path.endswith("/"):
                self.send_response(301)
                self.send_header("Location", path + "/")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            f = f / "index.html"
        if f.is_relative_to(d.site) and f.is_file():
            return self._send(f.read_bytes(), TYPES.get(f.suffix, "application/octet-stream"))
        missing = d.site / "404.html"
        self._send(missing.read_bytes() if missing.exists() else b"not found", TYPES[".html"], 404)

    def _status(self) -> dict:
        s = server.hub().status()
        s.pop("errors", None)
        return s

    def _stream(self, query: str) -> None:
        q, d = {k: v[0][:60] for k, v in parse_qs(query).items()}, self.desk
        with d.gate:
            if d.streams >= STREAMS:
                return self._say({"error": "too many viewers at the moment"}, 503)
            d.streams += 1
        try:
            self._live(q.get("key", ""), q.get("account", ""), q.get("windows", ""))
        finally:
            with d.gate:
                d.streams -= 1

    def do_POST(self) -> None:
        d, size = self.desk, self.headers.get("Content-Length") or "0"
        if not size.isdigit() or int(size) > 5_000:
            self.close_connection = True
            return self._say({"error": "request too large"}, 413)
        body = self.rfile.read(int(size))
        path = urlparse(self.path).path.removeprefix("/terminal")
        try:
            q = json.loads(body or b"{}")
            if not isinstance(q, dict):
                raise ValueError("a JSON object is needed")
            if path == "/api/live/open" and d.live and q.get("key") in server.hub().markets:  # already open: nothing happens
                return self._say(self._status())
            if path != "/api/simulate":
                return self._say({"error": READ_ONLY}, 403)
            if q.get("dataset") != DEMO:
                return self._say({"error": "Here only the synthetic market can be simulated."}, 403)
            if not d.may_simulate():
                return self._say({"error": "Many simulations are running. Try again in a minute."}, 429)
            with server._work:
                self._say(server.simulate(q))
        except (KeyError, ValueError, FileNotFoundError) as e:
            self._say({"error": str(e.args[0] if e.args else e)}, 400)
        except Exception:  # noqa: BLE001  details stay on the server
            self._say({"error": "the simulation failed"}, 500)


def serve(port: int = 8080, host: str = "0.0.0.0", site: Path | None = None, live: bool = False, paper: bool = False) -> None:
    site = Path(site or server.SITE)
    if not (site / "index.html").exists():
        raise FileNotFoundError("the site is not built: python scripts/build_site.py")
    desk = Desk(site, live, paper)
    http = ThreadingHTTPServer((host, port), type("Bound", (Handler,), dict(desk=desk)))
    http.daemon_threads = True

    def leave(*_) -> None:
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, leave)
    print(f"QUANTLOB, public and read-only, on port {port}. Live data: {'on' if desk.live else 'off'}. Paper strategies: {'on' if paper else 'off'}.", flush=True)
    try:
        desk.start()
        http.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        http.server_close()
        if server._hub is not None:
            server._hub.stop()
        print("stopped", flush=True)


__all__ = ["serve", "state", "Desk", "Handler", "READ_ONLY"]
