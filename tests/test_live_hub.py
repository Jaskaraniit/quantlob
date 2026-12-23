"""Connections, many markets on one line, the stream to the browser, the server. Against an exchange that plays back a recording and can fail."""
import asyncio
import json
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from live_fixture import Playback, Player, account, book_of, settings

from quantlob.live import connection as C
from quantlob.live.hub import LiveHub
from quantlob.live.paper import NotReady
from quantlob.live.stream import Viewer
from quantlob.live.venues import NotConfigured

HERE = Path(__file__).parent


def until(ok, seconds=20.0, what=""):
    t = time.monotonic()
    while time.monotonic() - t < seconds:
        if ok():
            return time.monotonic() - t
        time.sleep(0.02)
    raise AssertionError(f"did not happen within {seconds} s: {what}")


# ------------------------------------------------------- connection manager
class Line:
    """A connection whose other end is written in the test."""

    def __init__(self, script):
        self.script, self.sent, self.closed, self.pong = list(script), [], False, True

    async def recv(self):
        if not self.script:
            await asyncio.sleep(3600)
        x = self.script.pop(0)
        if isinstance(x, Exception):
            raise x
        await asyncio.sleep(0)
        return x

    async def send(self, t):
        self.sent.append(t)

    async def ping(self):
        f = asyncio.get_running_loop().create_future()
        if self.pong:
            f.set_result(None)
        return f

    async def close(self):
        self.closed = True


def drive(lines, seconds=0.25, **kw):
    """Run a manager against a list of lines (or exceptions for calls that fail). Returns (manager, what it reported, waits)."""
    got, waits, dialed = [], [], []

    async def dial(url):
        x = lines[len(dialed)] if len(dialed) < len(lines) else Line([])
        dialed.append(url)
        if isinstance(x, Exception):
            raise x
        return x

    async def pause(s):
        waits.append(s)
        await asyncio.sleep(0)

    async def main():
        c = C.Connection(lambda: "wss://x", lambda: ["hello"], lambda *a: got.append((a[0], a[2])), dialer=dial, pause=pause, **kw)
        c.start()
        await asyncio.sleep(seconds)
        h = c.health()
        await c.stop()
        return c, h
    c, h = asyncio.run(main())
    return h, got, waits, dialed, c


def test_connects_subscribes_and_connects_again():
    a, b = Line(["one", "two", ConnectionError("reset by peer")]), Line(["three"])
    h, got, waits, dialed, c = drive([a, b])
    assert got[:6] == [("open", ""), ("data", "one"), ("data", "two"), ("close", "ConnectionError: reset by peer"), ("open", ""), ("data", "three")]
    assert a.sent[0] == "hello" and b.sent[0] == "hello" and a.closed and h["status"] == "CONNECTED" and h["reconnects"] == 1 and h["failures"] == 1 and len(waits) == 1
    assert c.status == "DISCONNECTED" and b.closed


def test_waits_longer_after_every_failed_call():
    _, got, waits, dialed, _ = drive([OSError("no route")] * 5)
    assert len(dialed) >= 6 and [g for g in got if g[0] == "close"] == [("close", "closed by us")], "a line that never opened cannot close"
    assert all(0.8 * b <= w <= 1.2 * b for w, b in zip(waits[:5], C.Connection.BACKOFF_S))


def test_silence_and_missing_pongs_end_a_connection():
    h, got, _, dialed, _ = drive([Line(["x"])], silence_s=0.05)
    assert ("close", "ConnectionError: no message for 0.05 s") in got and len(dialed) >= 2
    mute = Line(["x"])
    mute.pong = False
    old, C.Connection.PONG_S = C.Connection.PONG_S, 0.03

    async def end():
        mute.closed = True
        mute.script.insert(0, ConnectionError("closed"))
    mute.close = end
    try:
        _, got, _, dialed, c = drive([mute], silence_s=0.08)
    finally:
        C.Connection.PONG_S = old
    assert mute.closed and len(dialed) >= 2 and any(why == "no answer to a ping" for _, _, why in c.history)


def test_round_trip_is_measured():
    h, *_ = drive([Line(["x"])])
    assert h["clock"]["rtt_ms"] is not None and h["clock"]["rtt_ms"] < 100


# ----------------------------------------------------------------------- hub
@pytest.fixture
def world():
    """A hub whose exchanges are recordings, played four times as fast."""
    made = []

    def make(venue="bitstamp", speed=4.0, start=3.0, **kw):
        x = Playback(venue, speed, start)
        h = LiveHub(make=x.adapter, clock=x.clock, audits=False)
        made.append(h)
        for k, v in kw.items():
            setattr(h, k, v)
        return h, x
    yield make
    for h in made:
        h.stop()
        assert not h.markets and not h.venues


def test_two_markets_share_one_connection(world):
    h, x = world()
    h.call(h.open("bitstamp:BTCUSD"))
    h.call(h.open("bitstamp:ETHUSD"))
    a, b = h.markets["bitstamp:BTCUSD"], h.markets["bitstamp:ETHUSD"]
    until(lambda: a.healthy and b.healthy, what="both books")
    assert len(x.sockets) == 1 and len([u for u in x.asked if u.startswith("wss")]) == 1
    n = a.count
    until(lambda: a.count > n + 200)
    assert a.row()["mid"] > 10 * b.row()["mid"], "two books, two prices"
    subs = [json.loads(t)["data"]["channel"] for t in x.sockets[0].sent if "bts:subscribe" in t]
    assert set(subs) == {"live_orders_btcusd", "live_trades_btcusd", "live_orders_ethusd", "live_trades_ethusd"}
    h.call(h.close("bitstamp:ETHUSD"))
    assert list(h.markets) == ["bitstamp:BTCUSD"] and x.sockets[0].open and any("unsubscribe" in t for t in x.sockets[0].sent)
    h.call(h.close("bitstamp:BTCUSD"))
    assert not h.venues and not x.sockets[0].open


def test_lost_line_stops_the_strategy_and_the_book_comes_back(world):
    h, x = world()
    m = h.call(h.open("bitstamp:BTCUSD"))
    until(lambda: m.healthy)
    a, b = account(m), account(m, "inventory_aware", spread_mult=0.05)
    m.resume_after = True
    m.command("inventory_aware", "stop")
    until(lambda: a.view(1)["orders"] > 3)
    x.refuse = 2
    x.cut()
    until(lambda: not m.connected, 5)
    assert m.book_status == "NO CONNECTION" and a.status == "STOPPED" and a.by == "feed"
    with pytest.raises(NotReady):
        h.start("bitstamp:BTCUSD", "fixed")
    until(lambda: m.healthy, 25, "a new line, a new snapshot, a valid book")
    assert m.norm.q.snapshots == 2 and h.venues["bitstamp"].line.failures == 3
    until(lambda: a.status == "RUNNING", 5)
    assert b.status == "STOPPED"
    what = [i["what"] for i in m.incidents]
    assert what.index("feed unhealthy") < what.index("disconnected") + 2 and what[-1] in ("feed healthy", "connected") or "feed healthy" in what[-3:]


@pytest.mark.parametrize("damage,counter", [(lambda t: None, "gaps"), (lambda t: t[: len(t) // 2], "malformed")])
def test_lost_or_broken_message_leads_to_a_resync(world, damage, counter):
    h, x = world()
    m = h.call(h.open("bitstamp:BTCUSD"))
    until(lambda: m.healthy)
    x.damage = [damage]
    until(lambda: getattr(m.norm.q, counter) > 0, 10)
    until(lambda: m.healthy and m.norm.q.resyncs == 1, 25)
    assert x.sockets[-1].open and len(x.sockets) == 1, "a new snapshot is enough, the line stays"
    x.damage = []
    time.sleep(0.3)
    want = json.loads(x.books.at("BTCUSD", x.clock()))
    top = book_of(m, 3)
    assert abs(top[1][0][0] / 100 - float(want["bids"][0][0])) < 60


def test_silent_exchange_is_stale(world):
    h, x = world(speed=6.0)
    m = h.call(h.open("bitstamp:BTCUSD"))
    until(lambda: m.healthy)
    a = account(m)
    until(lambda: a.view(1)["orders"] > 2)
    x.mute = True
    until(lambda: m.stale, 10)
    assert a.status == "STOPPED" and a.reason == "STALE MARKET DATA" and not m.healthy and m.connected
    x.mute = False
    until(lambda: m.healthy, 25)
    assert m.norm.q.resyncs == 1 and a.status == "STOPPED"


def test_binance_procedure(world):
    h, x = world("binance")
    m = h.call(h.open("binance:BTCUSDT"))
    until(lambda: m.healthy, 25)
    assert m.clocks.as_dict()["hi_ms"] is not None, "this exchange answers time requests"
    x.damage = [lambda t: None if "depthUpdate" in t else t] * 6
    until(lambda: m.norm.q.gaps > 0, 10)
    until(lambda: m.healthy, 25)
    with pytest.raises(KeyError, match="order-level"):
        h.start("binance:BTCUSDT", "fixed", source="live", queue="fifo")
    with pytest.raises(KeyError, match="no historical study"):
        h.start("binance:BTCUSDT", "fixed", source="study")
    with pytest.raises(NotReady, match="two minutes"):
        h.start("binance:BTCUSDT", "fixed", source="live")


def test_what_cannot_be_opened(world):
    h, _ = world()
    with pytest.raises(NotConfigured, match="DATA SOURCE NOT CONFIGURED"):
        h.call(h.open("nasdaq:MSFT"))
    for k in ("nowhere:BTCUSD", "bitstamp:XYZ"):
        with pytest.raises(KeyError):
            h.call(h.open(k))
    assert not h.markets and h.status()["execution"] == "PAPER ONLY"


# -------------------------------------------------------- the browser's book
def test_browser_book_equals_the_engine(tmp_path):
    """The page gets a full picture and then only news. Its own book must stay equal to the engine's, order by order."""
    p = Player("bitstamp", ("BTCUSD",))
    m = p.one
    msgs, checks = [], []

    class Hub:
        markets, venues = {"bitstamp:BTCUSD": m}, {"bitstamp": p.a}
    v = Viewer(Hub, "bitstamp:BTCUSD", "fixed")

    def look(p):
        x = v.news() if not v.fresh else None
        msgs.append(x or v.hello())
        d = {s: [(int(px), int(q), int(n)) for px, q, n in m.core.depth(s, 12)] for s in (1, -1)}
        first = d[1][0][0]
        checks.append(dict(at=len(msgs) - 1, count=m.count, book=d, queue=[int(q) for _, q in m.core.queue(1, first)][:40], trades=int(m.per_s[:, 2].sum() + m.per_s[:, 3].sum())))
    p.at(12, lambda p: account(m))
    for k in range(120):
        p.at(15 + 0.3 * k, look)
    p.run()
    assert msgs[0]["type"] == "hello" and all(x["type"] == "tick" for x in msgs[1:]) and sum("run" in x for x in msgs) > 10
    (tmp_path / "live.json").write_text(json.dumps(dict(messages=msgs, checks=checks), default=float))
    out = subprocess.run(["node", str(HERE / "live.test.js"), str(tmp_path / "live.json")], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stdout[-3000:] + out.stderr[-3000:]
    assert "120 checks" in out.stdout


def test_viewer_starts_over_when_it_fell_behind():
    p = Player("bitstamp", ("BTCUSD",)).run(until=20)
    m = p.one

    class Hub:
        markets, venues = {"bitstamp:BTCUSD": m}, {"bitstamp": p.a}
    v = Viewer(Hub, "bitstamp:BTCUSD")
    assert v.hello()["type"] == "hello" and v.news()["type"] == "tick"
    m.log.drop(5000)
    m.log_from += 5000
    v.count = 5
    assert v.news() is None and v.fresh and v.hello()["type"] == "hello"
    Hub.markets = {}
    assert v.news() == dict(type="gone", key="bitstamp:BTCUSD")


# -------------------------------------------------------------------- server
@pytest.fixture
def web(world, monkeypatch, tmp_path):
    from quantlob.live.market import LiveMarket
    from quantlob.terminal import server
    h, x = world()
    monkeypatch.setattr(server, "_hub", h)
    monkeypatch.setattr(LiveMarket, "home", tmp_path)
    monkeypatch.setattr(server, "_finish", lambda sid: None)
    monkeypatch.setattr(h, "settings", lambda m, source: dict(label="test", families={f: settings(spread_mult=0.05) for f in ("fixed", "inventory_aware")}))
    s = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{s.server_address[1]}"

    def post(path, q, **head):
        r = urllib.request.Request(f"{base}/api/live/{path}", json.dumps(q).encode(), {"Content-Type": "application/json", **head})
        try:
            return json.loads(urllib.request.urlopen(r, timeout=30).read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read()) | dict(code=e.code)
    yield post, base, h, x
    s.shutdown()


def test_server_runs_a_paper_session(web):
    post, base, h, _ = web
    key = "bitstamp:BTCUSD"
    assert post("command", dict(key=key, op="stop"))["code"] == 400
    assert post("open", dict(key=key))["execution"] == "PAPER ONLY"
    m = h.markets[key]
    until(lambda: m.healthy)
    assert "error" in post("start", dict(key=key, strategy="martingale")) and "error" in post("start", dict(key=key, strategy="fixed", latency_ms=-1)) and "error" in post("start", dict(key=key, strategy="fixed", limits=dict(max_loss=-5)))
    r = post("start", dict(key=key, strategy="fixed", latency_ms=1, record=True, limits=dict(max_loss=50)))
    assert r["key"] == "fixed" and r["about"]["latency"] == "MODELED, chosen by hand" and m.recorder
    lines, frames = urllib.request.urlopen(f"{base}/api/live/stream?key={key}&account=fixed", timeout=20), []
    for x in lines:
        if x.startswith(b"data: "):
            frames.append(json.loads(x[6:]))
            if len(frames) > 25:
                break
    lines.close()
    assert frames[0]["type"] == "hello" and any("run" in f for f in frames) and frames[-1]["accounts"]["fixed"]["orders"] > 0 and frames[-1]["book"] == "SYNCED"
    q = post("command", dict(key=key, account="fixed", op="limit", side="BUY", size=0.001, price=100.0))
    assert q == dict(accounts=dict(fixed="RUNNING"))
    n = m.accounts["fixed"].view(1)["resting"]
    assert "error" in post("command", dict(key=key, account="nobody", op="stop")) and "error" in post("command", dict(key=key, account="fixed", op="withdraw")) and n is not None
    assert post("kill", {}) == dict(stopped=1) and m.accounts["fixed"].status == "STOPPED"
    until(lambda: m.accounts["fixed"].view(1)["open"] == 0, 5)
    before = m.count
    until(lambda: m.count > before, 5, "market data go on after a stop")
    assert m.recorder, "and so does the recording"
    d = post("record", dict(key=key, on=False))
    assert d["finished"].startswith("bitstamp_BTCUSD_") and d["recording"] is None
    assert post("settings", dict(key=key, resume=True, stale_s=9)) == dict(resume=True, stale_s=9)


def test_server_refuses_other_sites(web):
    post, *_ = web
    assert post("kill", {}, Origin="http://example.com")["code"] == 403
    assert post("order", {})["code"] == 403
