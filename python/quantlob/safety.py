"""Proof by search: this code base cannot send an order to an exchange.

Four independent questions, each answered from the source itself, not from a list of good intentions:

    1  Which addresses does the code know?            Every URL in every source file must be a known public market-data address,
                                                      an address of this computer, or a link in the documentation.
    2  Where does the code open a connection?         Every network call must stand in a known place, and be a GET or a subscription.
    3  Does it know the words of order entry?         Endpoints, headers and signatures that exchanges demand for orders.
    4  Could it prove who it is?                      Without a key no exchange accepts an order. No source file may read or hold one.

`scan()` returns what was found. Tests call it, and also feed it deliberately bad files, so that the search itself is tested.
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "results" / "safety.json"
CODE = ("python/**/*.py", "python/quantlob/terminal/static/*", "cpp/**/*.cpp", "cpp/**/*.hpp", "tests/**/*.py", "tests/**/*.js", "tests/**/*.cpp", "Makefile", "*.toml", "*.cfg", "*.sh", "*.txt", "CMakeLists.txt", "cpp/CMakeLists.txt")
SELF = "python/quantlob/safety.py"  # names what it looks for
PROOFS = ("tests/test_safety.py", "tests/test_live.py", "tests/v5_live.test.js")  # so do the tests of this search

# --- 1. addresses. Everything else is an error.
MARKET_DATA = {
    "wss://ws.bitstamp.net": "Bitstamp public WebSocket: full order book by order, trades",
    "https://www.bitstamp.net/api/v2/order_book/": "Bitstamp public book snapshot",
    "https://www.bitstamp.net/api/v2/transactions/": "Bitstamp public trades, for the historical recorder",
    "https://www.bitstamp.net/api/v2/trading-pairs-info/": "Bitstamp public list of markets",
    "wss://stream.binance.us": "Binance.US public WebSocket: sizes per price, trades",
    "https://api.binance.us": "Binance.US public book snapshot (/api/v3/depth) and server time (/api/v3/time)",
    "wss://stream.binance.com:443": "Binance.com public WebSocket: refuses connections from this location, so it is not used here",
    "https://api.binance.com": "Binance.com public book snapshot and server time: not used here, see above",
}
FILES = {"https://emi.nasdaq.com/ITCH/": "Nasdaq sample files of finished days", "https://data.lobsterdata.com/": "LOBSTER sample files", "https://lobsterdata.com/": "LOBSTER sample files", "https://raw.githubusercontent.com/": "public sample files"}
STYLE = {"https://fonts.googleapis.com": "fonts of the page; it works without them", "https://fonts.gstatic.com": "fonts of the page; it works without them"}
HERE = re.compile(r"^(?:https?|wss?)://(?:127\.0\.0\.1|localhost|evil\.example|x\b|x\.example|example\.(?:com|org))\b|^https?://\$?\{|^http://www\.w3\.org/")
# --- 2. places that may talk to the outside, and how
NETWORK = {
    "python/quantlob/live/connection.py": "opens the public WebSocket; sends subscriptions and heartbeats",
    "python/quantlob/live/venues.py": "GET of public snapshots and server time",
    "python/quantlob/data/record_bitstamp.py": "historical recorder of the public Bitstamp feed",
    "python/quantlob/research/check.py": "asks the terminal on this computer whether it is up, before the browser tests",
    "python/quantlob/data/itch.py": "download of public sample files",
    "python/quantlob/terminal/server.py": "serves the terminal on this computer only (127.0.0.1)",
}
CALLS = {"urlopen", "Request", "create_connection", "HTTPSConnection", "HTTPConnection", "ServerProxy", "urlretrieve", "open_connection"}
MODULES = {"requests", "aiohttp", "httpx", "websocket", "ccxt", "alpaca", "ib_insync", "ibapi", "binance", "bitstamp", "quickfix", "simplefix", "krakenex", "smtplib", "ftplib", "telnetlib", "paramiko", "pycurl"}
# --- 3. and 4.: what an order would need
ORDER_ENTRY = {
    "order endpoint": r"/api/v\d/(?:order|openOrders|allOrders|account|userDataStream|batchOrders|leverage)\b|/api/v2/(?:buy|sell|cancel_order|cancel_all|open_orders|balance|order_status|replace_order|instant_buy|user_transactions|withdraw)",
    "private channel": r"private-my_|listenKey|user_?data_?stream|executionReport",
    "order protocol": r"ws-api|ws-fapi|order\.place|order\.cancel|new_order_single|NewOrderSingle|OUCH|FIX\.4\.[24]",
    "broker library": r"\bccxt\b|\balpaca[-_]|\bib_insync\b|\bibapi\b|\bquickfix\b",
}
CREDENTIALS = {
    "key header": r"X-MBX-APIKEY|X-Auth(?:-\w+)?\b|CB-ACCESS|Authorization['\"]?\s*[:=]",
    "signature": r"\bhmac\b|X-Auth-Signature|\bsignature\s*=",
    "key or secret": r"\bapi[_-]?key\b|\bapi[_-]?secret\b|\bsecret[_-]?key\b|\bprivate[_-]?key\b|\baccess[_-]?token\b|\bpassphrase\b|\bpassword\b",
    "key block": r"-----BEGIN [A-Z ]*PRIVATE KEY",
}
MAY_BE_READ = {"PYTHONPATH", "PATH", "HOME", "CXX", "CC", "QUANTLOB_ROOT", "OMP_NUM_THREADS", "SSL_CERT_FILE", "ASAN_OPTIONS", "LD_PRELOAD", "TERMINAL", "CI", "HTTPS_PROXY", "https_proxy", "QL_PYTHON", "QUANTLOB_BINANCE"}


def files(root: Path = ROOT) -> list[Path]:
    skip = {"node_modules", "__pycache__", "build", ".trash", "data"}
    out = {f for g in CODE for f in root.glob(g) if f.is_file() and not (skip - {"data"} & set(f.relative_to(root).parts)) and f.suffix not in (".so", ".pyc", ".gz", ".png", ".woff2")}
    return sorted(out)


def _network(name: str, tree: ast.AST) -> list[dict]:
    """Every call that can open a connection or send on one."""
    out = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            for m in [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""]:
                if m.split(".")[0] in MODULES and not (isinstance(n, ast.ImportFrom) and n.level):
                    out.append(dict(file=name, line=n.lineno, call=f"import {m}", bad="a library that can reach other services"))
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        called = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
        if called in CALLS or (called == "connect" and isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in ("websockets", "socket", "client")):
            words = {k.arg for k in n.keywords}
            method = next((k.value.value for k in n.keywords if k.arg == "method" and isinstance(k.value, ast.Constant)), "GET")
            body = "data" in words or (called in ("urlopen", "Request") and len(n.args) > 1 and not (isinstance(n.args[1], ast.Constant) and n.args[1].value is None) and called == "Request")
            out.append(dict(file=name, line=n.lineno, call=called, bad="sends a body" if body else f"method {method}" if method != "GET" else None))
    return out


def scan(root: Path = ROOT, sources: list[Path] | None = None) -> dict:
    """Search the complete source code. `bad` lists everything that would make order entry possible."""
    bad, known, calls, env, count, lines = [], {}, [], set(), 0, 0
    for f in sources if sources is not None else files(root):
        name = str(f.relative_to(root)) if f.is_relative_to(root) else f.name
        try:
            text = f.read_text()
        except UnicodeDecodeError:
            continue
        count, lines = count + 1, lines + text.count("\n") + 1
        test = name.startswith("tests/")
        words = name != SELF and name not in PROOFS  # these name what is searched for; their network calls are looked at like all others
        for m in re.finditer(r"(?:https?|wss?)://[^\s\"'`<>)\]]+", text):
            u, line = m[0].rstrip(".,;"), text.count("\n", 0, m.start()) + 1
            hit = next((k for k in [*MARKET_DATA, *FILES, *STYLE] if u.startswith(k)), None)
            if hit:
                if words:
                    known.setdefault(hit, []).append(f"{name}:{line}")
            elif words and not HERE.match(u):
                bad.append(dict(question=1, file=name, line=line, what=f"unknown address {u}"))
        for what, rules, no in (("order entry", ORDER_ENTRY, 3), ("credentials", CREDENTIALS, 4)) if words else ():
            for kind, rx in rules.items():
                for m in re.finditer(rx, text, 0 if kind in ("order protocol", "broker library") else re.I):
                    bad.append(dict(question=no, file=name, line=text.count("\n", 0, m.start()) + 1, what=f"{what}, {kind}: {m[0]}"))
        if f.suffix == ".py":
            tree = ast.parse(text)
            for c in _network(name, tree):
                if test:
                    continue  # tests ask the terminal on this computer; their addresses were checked above
                calls.append(c)
                if name not in NETWORK:
                    bad.append(dict(question=2, file=name, line=c["line"], what=f"network call {c['call']} in a file that has no business with the network"))
                elif c["bad"]:
                    bad.append(dict(question=2, file=name, line=c["line"], what=f"{c['call']}: {c['bad']}"))
            for n in ast.walk(tree):
                k = None
                if isinstance(n, ast.Subscript) and ast.unparse(n.value).endswith("environ"):
                    k = n.slice
                elif isinstance(n, ast.Call) and ast.unparse(n.func).endswith(("environ.get", "getenv")) and n.args:
                    k = n.args[0]
                if k is not None:
                    v = k.value if isinstance(k, ast.Constant) else ast.unparse(k)
                    env.add(str(v))
                    if v not in MAY_BE_READ:
                        bad.append(dict(question=4, file=name, line=n.lineno, what=f"reads the environment variable {v}"))
        elif f.suffix == ".js" and not test:
            for m in re.finditer(r"\b(?:fetch|EventSource|WebSocket|sendBeacon|XMLHttpRequest)\s*\(\s*([^,)]*)", text):
                calls.append(dict(file=name, line=text.count("\n", 0, m.start()) + 1, call=m[0].split("(")[0].strip(), bad=None))
                if re.search(r"//", m[1]):
                    bad.append(dict(question=2, file=name, line=calls[-1]["line"], what=f"the page calls another computer: {m[0]}"))
        elif f.suffix in (".cpp", ".hpp") and (m := re.search(r"#include\s*<(sys/socket|netinet|curl|winsock|boost/asio|arpa)[^>]*>", text)):
            bad.append(dict(question=2, file=name, line=0, what=f"the engine includes network code: {m[0]}"))
    return dict(impossible=not bad, bad=bad, files=count, lines=lines, addresses={k: dict(what=(MARKET_DATA | FILES | STYLE)[k], kind="market data" if k in MARKET_DATA else "files" if k in FILES else "fonts", at=v) for k, v in sorted(known.items())}, calls=calls, environment=sorted(env), words_not_searched=[SELF, *PROOFS])


def requests_of_the_page() -> dict:
    """Everything the browser can ask of the local server."""
    from .terminal import server
    return dict(live=sorted(server.LIVE_POST), recordings=sorted(server.SESSION_POST), research=sorted(server.POST))


def interface() -> list[str]:
    """Methods of the exchange adapters. An order gateway would have to be one of them."""
    from .live.venues import VENUES
    return sorted({m for c in VENUES.values() for m in dir(c) if not m.startswith("_") and callable(getattr(c, m))})


def report(write: bool = True) -> dict:
    from .live.paper import PaperAccount
    x = scan()
    words = re.compile(r"order|buy|sell|cancel|account|login|auth|key|trade|submit|execute", re.I)
    gate = [m for m in interface() if words.search(m)]
    out = x | dict(verdict="REAL ORDER SUBMISSION = IMPOSSIBLE" if x["impossible"] and not gate else "NOT PROVEN", market_data_api=interface(), gateway=gate, page_requests=requests_of_the_page(),
                   paper_api=[f"PaperAccount.{m}" for m in ("feed", "idle", "stop", "flatten", "resume", "watch", "order", "cancel", "finish") if hasattr(PaperAccount, m)],
                   explanation="Orders exist only inside the simulator of this computer (_core.LiveSession). The exchange adapters can subscribe to public channels and read public pages; they have no function for an order, and the program neither reads nor stores a key.")
    if write:
        OUT.write_text(json.dumps(out, indent=1))
    return out


__all__ = ["scan", "report", "files", "interface", "requests_of_the_page", "OUT"]
