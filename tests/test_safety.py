"""REAL ORDER SUBMISSION = IMPOSSIBLE. The search through the source code, tests of the search itself, and a whole paper session on a
connection that writes down every byte that leaves."""
import json
import re
import socket
import urllib.request

import pytest
from live_fixture import Playback, settings

from quantlob import safety
from quantlob.live.hub import LiveHub
from quantlob.live.venues import VENUES


# ------------------------------------------------------------- the search
def test_no_way_to_send_an_order():
    x = safety.scan()
    assert not x["bad"], x["bad"][:5]
    assert len(x["words_not_searched"]) == 4 and all("safety" in f or "live" in f for f in x["words_not_searched"]), "only this search and its tests may name what is forbidden"
    assert x["impossible"] and x["files"] > 100 and x["lines"] > 20_000
    assert any(f.name == "live.js" for f in safety.files()) and any(f.suffix == ".cpp" for f in safety.files()) and any(f.name == "hub.py" for f in safety.files())


def test_every_address_is_public_market_data():
    x = safety.scan()["addresses"]
    live = {k for k, v in x.items() if v["kind"] == "market data"}
    assert live and all(re.search(r"bitstamp\.net|binance\.(us|com)", k) for k in live)
    for k in live:
        assert not re.search(r"order(?!_book)|private|account|user", k), k


BAD = {
    1: ("a.py", 'URL = "https://api.exchange.example-broker.com/v1"\n'),
    2: ("b.py", 'import urllib.request\nurllib.request.urlopen("http://127.0.0.1/x", data=b"1")\n'),
    3: ("c.js", 'fetch("/api/v3/order", { method: "POST" });\n'),
    4: ("d.py", 'import os\nK = os.environ["BITSTAMP_KEY"]\n'),
}


@pytest.mark.parametrize("question", BAD)
def test_the_search_finds_what_must_not_be_there(tmp_path, question):
    name, text = BAD[question]
    f = tmp_path / name
    f.write_text(text)
    x = safety.scan(tmp_path, [f])
    assert not x["impossible"] and question in {b["question"] for b in x["bad"]}


@pytest.mark.parametrize("line", ['h = {"X-MBX-APIKEY": k}', 'import hmac', 'api_key = "1"', 'secret_key = "2"', 'import ccxt', 'x = "listenKey"', 'x = "/api/v2/buy/"', 'x = "private-my_orders_btcusd"', 'password = "a"', 'x = "NewOrderSingle"',
                                  'import requests', 'x = "-----BEGIN RSA PRIVATE KEY"', 'x = "/api/v2/cancel_order/"', 'headers = {"Authorization": t}'])
def test_the_search_finds_every_known_trace(tmp_path, line):
    f = tmp_path / "x.py"
    f.write_text(line + "\n")
    assert not safety.scan(tmp_path, [f])["impossible"], line


def test_a_request_with_a_body_is_found_even_in_an_allowed_file(tmp_path):
    f = tmp_path / "python/quantlob/live/venues.py"
    f.parent.mkdir(parents=True)
    f.write_text('import urllib.request\nr = urllib.request.Request("https://api.binance.us/x", method="DELETE")\n')
    assert any("DELETE" in b["what"] for b in safety.scan(tmp_path, [f])["bad"])


def test_adapters_have_no_order_function():
    assert not [m for m in safety.interface() if re.search(r"order|buy|sell|cancel|account|login|auth|submit|execute", m, re.I)]
    for cls in VENUES.values():
        assert not hasattr(cls, "send")
    r = safety.report(write=False)
    assert r["verdict"] == "REAL ORDER SUBMISSION = IMPOSSIBLE" and r["gateway"] == [] and "PaperAccount.order" in r["paper_api"]


def test_the_page_can_only_ask_for_paper():
    from quantlob.terminal import server
    x = safety.requests_of_the_page()
    assert set(x["live"]) == {"open", "close", "start", "command", "kill", "record", "settings", "compare"} and set(x["recordings"]) == {"discard", "restore"} and set(x["research"]) == set(server.POST)


# ------------------------------------------------------ what really leaves
def test_nothing_but_subscriptions_leaves_during_a_paper_session(monkeypatch):
    """Strategies trade, a person places and cancels orders by hand, everything is flattened and stopped. The only bytes that go out are
    subscriptions to public channels, and the only pages asked for are public book snapshots."""
    outside = []
    real = socket.socket.connect
    monkeypatch.setattr(socket.socket, "connect", lambda s, a: outside.append(a) or (real(s, a) if isinstance(a, str) or a[0] in ("127.0.0.1", "localhost", "::1") else (_ for _ in ()).throw(OSError("no outside in this test"))))
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: outside.append(("urlopen", str(a[0]))) or (_ for _ in ()).throw(OSError("no outside in this test")))
    world, sent, asked = {}, [], []

    def make(cls):
        b = world["x"] = Playback("bitstamp", 1.0, 3.0)
        a = b.adapter(cls)
        dial, fetch = a.line.dialer, a.fetch

        async def dialer(url):
            ws = await dial(url)
            send = ws.send

            async def spy(text):
                sent.append(text)
                await send(text)
            ws.send = spy
            return ws
        a.line.dialer = dialer
        a.fetch = lambda url: asked.append(url) or fetch(url)
        return a
    hub = LiveHub(dict(bitstamp=VENUES["bitstamp"]), make=make, clock=lambda: world["x"].clock() if world else 1, audits=False)
    hub.settings = lambda m, source: dict(label="test", families={f: settings(spread_mult=0.05) for f in ("fixed", "inventory_aware")})
    try:
        from test_live_hub import until
        m = hub.call(hub.open("bitstamp:BTCUSD"))
        until(lambda: m.healthy, 25, "book")
        for f in ("fixed", "inventory_aware"):
            hub.start("bitstamp:BTCUSD", f, latency_ms=1, limits=dict(max_quotes_s=0, max_msgs_s=0))
        until(lambda: sum(a.book.n for a in m.accounts.values()) > 3, 25, "paper fills")
        mid = m.row()["mid"]
        m.command("fixed", "limit", side=1, qty=10**6, price=int(mid * 100) - 5000)
        m.command("fixed", "market", side=-1, qty=10**6)
        m.command("fixed", "flatten")
        m.command(None, "stop")
        n = sum(len(a.live.orders(0)) for a in m.accounts.values())
    finally:
        hub.stop()
    assert n > 10, "there were paper orders that could have been sent"
    said = [json.loads(t) for t in sent]
    assert said and all(x["event"] in ("bts:subscribe", "bts:unsubscribe", "bts:heartbeat") for x in said), sent[:5]
    assert all(set(x.get("data") or {}) <= {"channel"} and not str((x.get("data") or {}).get("channel", "")).startswith("private") for x in said)
    assert asked and all(re.fullmatch(r"https://www\.bitstamp\.net/api/v2/order_book/btcusd/\?group=2", u) for u in asked), asked[:3]
    assert not [a for a in outside if not isinstance(a, str) and a[0] not in ("127.0.0.1", "localhost", "::1")], outside
