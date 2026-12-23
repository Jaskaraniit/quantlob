"""The public edition: nothing in it that belongs to an exchange, results that anybody can make again, and a server that takes no orders of any kind."""
import http.client
import json
import re
import shutil
import subprocess
import threading
from http.server import ThreadingHTTPServer

import numpy as np
import pytest
from conftest import ROOT

from quantlob import about, published
from quantlob.live import synthetic
from quantlob.regression import digest
from quantlob.research.experiments import engine_version
from quantlob.research.study import FAMILIES
from quantlob.terminal import public

DOCS = published.names()
DEMO = {  # digests of what was ordered, filled and earned in the synthetic study, as on the computer where it was first made
    "DEMO-2026-0003": ("5f3255e077dd13a8", "1f3b4abcdfee00d6", "d2ab2f612c42e876"),
    "DEMO-2026-0004": ("19688a3ca4cf5779", "f8a0b16bb368fdab", "d0b501f9d76479f2"),
    "DEMO-2026-0005": ("523ef919d06c71b2", "102e7288047a3986", "824d51b9c308a728"),
    "DEMO-2026-0006": ("beda4742998bf17e", "df730072372f1d0e", "ae05ba17794fddc2"),
}
PARAMETERS = {"k": 0.5225391872248145, "A": 0.28269104993416455}


def settled(r) -> tuple[str, str, str]:
    """Digests of what was ordered, filled and earned: every whole number of the orders and fills, with prices, fees, cash and mid,
    which together are the P&L at every moment. Left out are the forecasts and the parts of a quote. They follow from fitted parameters, whose 15th digit depends on the linear algebra library
    and the processor; REPRODUCIBILITY.md has the measured differences."""
    def whole(x, *more):
        return digest(np.stack([x[k].astype(np.float64) for k in x.dtype.names if (x.dtype[k].kind in "iu" and not k.startswith("pad")) or k in more], 1))
    return whole(r.orders), whole(r.fills, "price", "fee"), whole(r.equity, "mid", "cash", "fees")


def tracked() -> list[str]:
    r = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True) if shutil.which("git") else None
    if r is None or r.returncode or not r.stdout:
        pytest.skip("not a git checkout")
    return r.stdout.splitlines()


# ---------------------------------------------------------------- what is published
@pytest.mark.parametrize("name", DOCS)
def test_no_series_of_prices_is_published(name):
    m = next(m for m in published.index()["datasets"] if m["name"] == name)
    doc, cross = published.document(name), published.document("cross")["markets"][name]
    assert published.series_of_prices(doc, m["stats"]["price"], m["instrument"]["tick"]) == []
    assert published.series_of_prices(cross, m["stats"]["price"], m["instrument"]["tick"]) == []
    assert cross["print"]["profile"]["mid"] is None and "watch" not in doc


def test_the_search_for_prices_finds_them():
    day = [100.0 + i / 100 for i in range(50)]
    assert published.series_of_prices(dict(a=dict(b=day)), 100.0, 0.01) == [".a.b"]
    assert published.series_of_prices(dict(a=[x * 100 for x in day]), 100.0, 0.01) == [".a"], "in ticks as well"
    assert published.series_of_prices([dict(p=day)], 100.0, 0.01) == ["[].p"]
    assert published.series_of_prices(dict(pnl=[1.0, -2.0] * 20, few=[100.0] * 3), 100.0, 0.01) == []
    assert published.without(dict(x=1, mid=day, y=dict(reservation=day, mid=5.0))) == dict(x=1, mid=None, y=dict(reservation=None, mid=5.0))


def test_no_market_data_and_no_secret_is_tracked():
    files = tracked()
    assert [f for f in files if f.startswith("data/")] == ["data/README.md"]
    assert not [f for f in files if re.search(r"\.(npy|npz|gz|zip|pcap|zst|pem|key|p12|log)$|(^|/)\.env($|\.(?!example))|LOBSTER_SampleFile|_(message|orderbook)_\d+", f)]
    blobs = [x.split()[1] for x in subprocess.run(["git", "-C", str(ROOT), "ls-files", "-s"], capture_output=True, text=True).stdout.splitlines()]
    sizes = subprocess.run(["git", "-C", str(ROOT), "cat-file", "--batch-check=%(objectsize)"], input="\n".join(blobs), capture_output=True, text=True).stdout.split()
    assert len(sizes) == len(files) and max(map(int, sizes)) < 5_000_000, "no large file is committed, whatever the working copy holds"
    text = re.compile(r"/home/[a-z]+/|/root/|/Users/\w+/|C:\\\\Users|[\w.+-]+@(?:gmail|outlook|yahoo|hotmail|icloud|proton)\w*\.\w+|\bgh[pousr]_[A-Za-z0-9]{30,}|\bAKIA[0-9A-Z]{16}\b|\bsk-[A-Za-z0-9-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY")
    bad = [(f, m[0]) for f in files if f not in ("tests/test_public.py", "tests/test_safety.py") and not f.endswith((".webp", ".pdf", ".png")) for m in [text.search((ROOT / f).read_text(errors="replace"))] if m]
    assert not bad, bad


def test_every_published_study_belongs_to_a_registered_experiment():
    for m in published.index()["datasets"]:
        doc = published.document(m["name"])
        ids = doc["test"]["experiments"]
        for f, i in ((f, ids[f]) for f in FAMILIES):
            e = json.loads((ROOT / f"experiments/{i}/experiment.json").read_text())
            assert e["dataset"]["sha"] == m["sha"] and e["strategy"] == f and e["results"]["pnl_net"] == doc["test"]["families"][f]["metrics"]["pnl_net"], (m["name"], f)
        assert not m["headline"].startswith("ROBUST"), "no text of this project may go on saying that no edge was found"


# ------------------------------------------------------------------ reproducible
def test_the_synthetic_study_is_the_same_everywhere():
    from quantlob.research.demo import HOME
    from quantlob.terminal.frames import View
    if not (HOME / "results/demo_SYNTH.json").exists():
        pytest.skip("run: python -m quantlob demo --no-serve")
    if engine_version() != "378cc1541d6d":
        pytest.skip("another engine")
    v = View("demo_SYNTH")
    for i, want in DEMO.items():
        _, r, _ = v.result(i)
        assert settled(r) == want, i
        s = v.config(i)["strategy"]
        assert all(s[k] == pytest.approx(x, rel=1e-12) for k, x in PARAMETERS.items()), "the fit agrees far beyond any meaning"


@pytest.mark.parametrize("venue", ["bitstamp", "binance"])
def test_synthetic_messages_are_made_the_same_way_every_time(venue):
    a = synthetic.rows(venue)
    synthetic.rows.cache_clear()
    assert a == synthetic.rows(venue) and len(a) > 1500 and all(x[0] <= y[0] for x, y in zip(a, a[1:]))
    from quantlob.live.hub import LiveHub
    assert not [k for k in LiveHub().kinds if "synth" in k], "no screen can take it for an exchange"


def test_about_names_the_build():
    a = about.about()
    assert re.fullmatch(r"\d+\.\d+\.\d+", a["version"]) and re.fullmatch(r"[0-9a-f]{7,12}\+?|unknown", a["commit"]) and a["engine"] == engine_version() and re.fullmatch(r"[0-9a-f]{12}", a["data"])
    assert a["links"]["github"].split("//")[1].startswith("github.com/")
    assert f'version: {a["version"]}' in (ROOT / "CITATION.cff").read_text() and f'## {a["version"]}' in (ROOT / "CHANGELOG.md").read_text()


# ------------------------------------------------------------- the public server
@pytest.fixture(scope="module")
def web(tmp_path_factory):
    site = tmp_path_factory.mktemp("site")
    (site / "index.html").write_text("<h1>first page</h1>")
    (site / "terminal").mkdir()
    (site / "terminal/index.html").write_text("terminal " * 400)
    (site.parent / "secret.txt").write_text("not for visitors")
    desk = public.Desk(site)
    s = ThreadingHTTPServer(("127.0.0.1", 0), type("T", (public.Handler,), dict(desk=desk)))
    threading.Thread(target=s.serve_forever, daemon=True).start()

    def ask(method, path, body=None, **head):
        c = http.client.HTTPConnection("127.0.0.1", s.server_address[1], timeout=30)
        c.request(method, path, json.dumps(body) if body is not None else None, head)
        r = c.getresponse()
        return r.status, dict(r.getheaders()), r.read()
    ask.desk = desk
    yield ask
    s.shutdown()


def test_health_says_what_is_needed_and_nothing_else(web):
    code, _, body = web("GET", "/health")
    x = json.loads(body)
    assert code == 200 and x["status"] == "ok" and x["execution"] == "PAPER ONLY" and x["engine"] == dict(available=True, version=engine_version()) and x["mode"] == "public, read-only"
    assert set(x) == {"status", "engine", "data", "version", "commit", "execution", "mode", "uptime_s", "live", "paper"} and x["live"]["enabled"] is x["paper"]["enabled"] is False
    assert not re.search(r"/home|/root|/tmp|/usr|environ|passw|secret|token", body.decode(), re.I)


def test_visitors_get_the_site_and_no_other_file(web):
    assert web("GET", "/")[0] == 200 and web("GET", "/terminal/")[0] == 200
    code, head, _ = web("GET", "/terminal")
    assert code == 301 and head["Location"] == "/terminal/"
    for p in ("/../secret.txt", "/%2e%2e/secret.txt", "/terminal/../../secret.txt", "//etc/passwd", "/..%2fsecret.txt", "/terminal/data/market/itch_MSFT/0.js", "/api/live/file/x/dataset.zip", "/api/live/status", "/api/live/stream?key=bitstamp:BTCUSD", "/results/tests.json", "/python/quantlob/safety.py"):
        code, _, body = web("GET", p)
        assert code == 404 and b"not for visitors" not in body, p


def test_answers_carry_protective_headers_and_no_server_details(web):
    _, h, _ = web("GET", "/")
    assert "default-src 'self'" in h["Content-Security-Policy"] and h["X-Content-Type-Options"] == "nosniff" and "Python" not in h.get("Server", "")
    _, h, body = web("GET", "/terminal/", **{"Accept-Encoding": "gzip"})
    assert h["Content-Encoding"] == "gzip" and len(body) < 400
    assert web("HEAD", "/")[2] == b""


@pytest.mark.parametrize("path", ["live/open", "live/close", "live/start", "live/command", "live/kill", "live/record", "live/settings", "live/compare", "session/discard", "session/restore", "view", "reproduce", "enginetest", "order", "orders", "study"])
def test_nothing_can_be_changed_or_started(web, path):
    for at in (f"/api/{path}", f"/terminal/api/{path}"):
        assert web("POST", at, dict(key="bitstamp:BTCUSD", id="x", strategy="fixed", op="stop", dataset="demo_SYNTH"))[0] == 403
    from quantlob.terminal import server
    assert server._hub is None, "no connection to an exchange was opened"


def test_no_other_method_is_answered(web):
    assert all(web(m, "/api/orders", {})[0] == 501 for m in ("PUT", "DELETE", "PATCH"))


SIM = dict(dataset="demo_SYNTH", kind=0, latency_ms=1, queue=0, max_pos=1000, base_half_spread=1, gamma=0.05, spread_mult=1, inv_penalty=0, quote_qty=100, signal_x=1)


def test_simulations_are_bounded(web, monkeypatch):
    from quantlob.research.demo import HOME
    assert web("POST", "/api/simulate", SIM | dict(dataset="itch_MSFT"))[0] == 403
    assert web("POST", "/api/simulate", SIM | dict(dataset="../../x"))[0] == 403
    assert web("POST", "/api/simulate", dict(x="y" * 9000))[0] == 413
    if (HOME / "results/demo_SYNTH.json").exists():
        code, _, body = web("POST", "/api/simulate", SIM)
        assert code == 200 and json.loads(body)["metrics"]["maker_fills"] > 0
        assert web("POST", "/api/simulate", SIM | dict(gamma=1e99))[0] == 400 and web("POST", "/api/simulate", SIM | dict(latency_ms="1; rm"))[0] == 400
    web.desk.runs.clear()
    got = [web.desk.may_simulate() for _ in range(public.SIMULATIONS_PER_MINUTE + 5)]
    assert got == [True] * public.SIMULATIONS_PER_MINUTE + [False] * 5 and web("POST", "/api/simulate", SIM)[0] == 429
    web.desk.runs.clear()


def test_the_container_starts_the_read_only_server_unless_told_otherwise():
    sh = (ROOT / "docker/entrypoint.sh").read_text()
    env = dict(line.split("=", 1) for line in (ROOT / ".env.example").read_text().splitlines() if line and not line.startswith("#"))
    assert env["DEMO_MODE"] == "true" and env["LIVE_ENABLED"] == env["PAPER_ENABLED"] == "false"
    assert not [k for k, v in env.items() if v and re.search(r"KEY|SECRET|TOKEN|PASS", k)], "an example holds no value of a secret"
    assert '"${DEMO_MODE:-true}"' in sh and "--public" in sh
    assert not re.search(r"MARKET_DATA", sh), "nothing reads the reserved names"
