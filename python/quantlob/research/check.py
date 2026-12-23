"""Run every test suite and record what happened. The terminal shows this record; nothing in it is typed in by hand."""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..safety import report as safety
from ..terminal.export import records
from .experiments import ROOT, engine_version

TESTS = ROOT / "tests"


def _env() -> dict:
    return {**os.environ, "PYTHONPATH": str(ROOT / "python"), "OMP_NUM_THREADS": "1"}


def _python(f: Path) -> dict:
    doc = (ast.get_docstring(ast.parse(f.read_text())) or f.stem).split("\n\n")[0].replace("\n", " ")
    with tempfile.TemporaryDirectory() as d:
        t = time.perf_counter()
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", str(f), f"--junitxml={d}/r.xml"], cwd=ROOT, env=_env(), capture_output=True, text=True)
        s = time.perf_counter() - t
        x = Path(d, "r.xml")
        a = ET.parse(x).getroot().find("testsuite").attrib if x.exists() else dict(tests=1, failures=1, errors=0, skipped=0)
    bad, skip = int(a["failures"]) + int(a["errors"]), int(a["skipped"])
    if bad:
        print(r.stdout[-3000:])
    return dict(key=f.stem.removeprefix("test_"), name=f.stem.removeprefix("test_").replace("_", " "), kind="Python and C++", passed=int(a["tests"]) - bad - skip, failed=bad, skipped=skip, seconds=s, what=doc)


def _node(key: str, name: str, what: str, args: list[str], env: dict | None = None) -> dict:
    if not shutil.which("node"):
        return dict(key=key, name=name, kind="JavaScript", passed=0, failed=0, skipped=1, seconds=0.0, what=what + " (node is not installed)")
    t = time.perf_counter()
    r = subprocess.run(["node", *args], cwd=ROOT, env={**_env(), **(env or {})}, capture_output=True, text=True)
    out = r.stdout + r.stderr
    if "Cannot find module 'playwright'" in out:
        return dict(key=key, name=name, kind="JavaScript", passed=0, failed=0, skipped=1, seconds=0.0, what=what + " (playwright is not installed)")
    good, bad = len(re.findall(r"^ok ", out, re.M)), len(re.findall(r"^FAIL", out, re.M))
    if r.returncode and not bad:
        bad = 1
    if bad:
        print(out[-3000:])
    return dict(key=key, name=name, kind="JavaScript", passed=good, failed=bad, skipped=0, seconds=time.perf_counter() - t, what=what)


def _types() -> dict:
    """The page is plain JavaScript with type comments; the TypeScript compiler checks them without producing anything."""
    what, t = "The page's JavaScript passes the TypeScript compiler's type check.", time.perf_counter()
    if not shutil.which("tsc"):
        return dict(key="types", name="browser: types", kind="JavaScript", passed=0, failed=0, skipped=1, seconds=0.0, what=what + " (tsc is not installed)")
    src = sorted((ROOT / "python/quantlob/terminal/static").glob("*.js"))
    r = subprocess.run(["tsc", "--noEmit", "--allowJs", "--checkJs", "--target", "es2023", "--lib", "es2023,dom,dom.iterable", "--strict", "false", *map(str, src)], capture_output=True, text=True)
    n = r.stdout.count("error TS")
    if n:
        print(r.stdout[-3000:])
    return dict(key="types", name="browser: types", kind="JavaScript", passed=len(src) if not n else 0, failed=n, skipped=0, seconds=time.perf_counter() - t, what=what)


def _sanitizers() -> dict:
    t = time.perf_counter()
    r = subprocess.run(["make", "-j2", "asan"], cwd=ROOT, env={**os.environ, "PY": sys.executable}, capture_output=True, text=True)
    if r.returncode:
        print((r.stdout + r.stderr)[-3000:])
    n = re.search(r"(\d+) passed", r.stdout)
    return dict(key="asan", name="sanitizers", kind="C++", passed=int(n[1]) + 1 if n and not r.returncode else 0, failed=int(r.returncode != 0), skipped=0, seconds=time.perf_counter() - t,
                what="The native benchmark and the book, queue, P&L, latency, tape, streaming and terminal tests on a build with address and undefined-behavior sanitizers.")


def run_checks() -> int:
    """Suites do not depend on each other, so three run at a time. The browser suites share one server, which computes one thing at a
    time, so they run one after the other."""
    proof = safety()  # first, because the browser suites look at its result in the terminal
    records()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = subprocess.Popen([sys.executable, "-m", "quantlob", "serve", "--port", str(port)], cwd=ROOT, env=_env(), stdout=subprocess.DEVNULL)
    url = {"QL_URL": f"http://127.0.0.1:{port}/"}
    try:
        for _ in range(240):
            try:
                urllib.request.urlopen(url["QL_URL"] + "api/health", timeout=2).read()
                break
            except OSError:
                time.sleep(0.5)
        def browser() -> list[dict]:
            return [_node("screens", "browser: screens", "Every screen on every market in a real browser: nothing missing, nothing cut off, no script error.", ["tests/terminal.test.js", "screens"], url),
                    _node("use", "browser: use", "Replay, linking, shortcuts, exports, PDF, server and demo mode.", ["tests/terminal.test.js", "use"], url),
                    _node("markets", "browser: markets", "Market browser, sessions, missing data, comparison, cross-market screens, report, regime filter and drill-down.", ["tests/terminal.test.js", "markets"], url),
                    _node("sizes", "browser: sizes", "Phone, tablet, laptop and wide desktop.", ["tests/terminal.test.js", "sizes"], url),
                    _node("live_ui", "browser: live", "Live and paper screens on a recorded exchange that loses its line, falls silent and comes back; recording, replay, comparison, files.", ["tests/live_ui.test.js"], {"PYTHON": sys.executable}),
                    _node("v5", "browser: laboratory", "Hierarchy, command center, market state, time line, order inspector, strategy state, model validation, provenance, against the data themselves.", ["tests/v5.test.js"], url),
                    _node("v5_live", "browser: operations", "Observatory, alerts, accounts, limits, deployment, session manager on a failing exchange; and every request the page makes: none to an exchange, none with a key.", ["tests/v5_live.test.js"], {"PYTHON": sys.executable})]
        jobs = [
            browser,
            lambda: [_sanitizers()],
            lambda: [_types()],
            lambda: [_node("market", "browser: engine", "Book, queue positions, live orders and P&L rebuilt in the browser equal the C++ engine at random moments of every session.", ["tests/market.test.js"])],
            *[lambda f=f: [_python(f)] for f in sorted(TESTS.glob("test_*.py"))]]
        with ThreadPoolExecutor(3) as ex:
            web, asan, types, market, *py = ex.map(lambda j: j(), jobs)
    finally:
        srv.terminate()
        srv.wait()
    out = [x for part in (*py, market, web, types, asan) for x in part]
    print(f"{proof['verdict']}: {proof['files']} files, {len(proof['bad'])} findings")
    for x in out:
        print(f"{'FAIL' if x['failed'] else 'skip' if not x['passed'] else 'ok  '}  {x['name']:22s} {x['passed']:4d} passed {x['failed']:3d} failed {x['skipped']:3d} skipped {x['seconds']:7.1f} s")
    bad = sum(x["failed"] for x in out) + (not proof["impossible"])
    (ROOT / "results/tests.json").write_text(json.dumps(dict(when=time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), engine=engine_version(), suites=out), indent=1))
    records()
    print(f"{sum(x['passed'] for x in out)} passed, {bad} failed, {sum(x['skipped'] for x in out)} skipped")
    return int(bad > 0)
