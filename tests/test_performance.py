"""Speed and memory, as properties of the code rather than of this machine: what must not grow with the day, and wide limits for the rest."""
import time

import numpy as np
import pytest
from live_fixture import SEC, Player, account
from test_monitor import tape

from quantlob import _core
from quantlob.live.monitor import KEEP_S


def best(f, n=5):
    t = []
    for _ in range(n):
        a = time.perf_counter()
        f()
        t.append(time.perf_counter() - a)
    return min(t)


@pytest.fixture(scope="module")
def day():
    return tape(400_000)


def test_a_late_window_costs_no_more_than_an_early_one(day):
    x = _core.EventIndex(day, 20_000)
    late, early, w = int(day["ts"][-5000]), int(day["ts"][25_000]), 2 * SEC
    a, b, plain = best(lambda: x.slice(late, late + w)), best(lambda: x.slice(early, early + w)), best(lambda: _core.slice_events(day, late, late + w))
    assert a < 6 * b + 2e-3 and a < plain / 2, f"index {a * 1e3:.2f} ms, from the start of the day {plain * 1e3:.2f} ms"


def test_the_engine_is_fast(day):
    from quantlob.config import base_config
    from quantlob.data.dataset import Cut, Instrument
    ds = Cut(day, Instrument("T", 1, 100, 1.0, 1, "USD", "shares"))
    c = base_config(ds) | dict(t_start=int(day["ts"][1000]), t_end=int(day["ts"][-1000]))
    s = best(lambda: _core.simulate(day, c, [1000], None), 3)
    assert len(day) / s > 1e6, f"{len(day) / s / 1e6:.1f} million events per second"


def test_a_view_needs_no_features_of_every_event(monkeypatch):
    """Features of every market event were gigabytes on a large day. A screen needs those of our own orders only, which the engine notes."""
    from quantlob.terminal import frames
    from quantlob.terminal.export import dataset_names
    name = next(n for n in ("lobster_MSFT", "demo_SYNTH", "bitstamp_ethusd") if n in dataset_names())
    calls = []
    monkeypatch.setattr(frames._core, "MarketTape", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("features of the whole day")))
    v = frames.View(name)
    rid = v.ids()[v.doc["primary"]]
    assert v.text("orders", rid, 0) and v.text("market", name, 0) and not calls
    rec, r, w = v.result(rid)
    assert "order_features" not in r.extra and len(w["signal"]) == len(r.orders), "and they are dropped once the quotes are explained"


def test_first_window_does_not_wait_for_the_index():
    from quantlob.terminal import frames
    from quantlob.terminal.export import dataset_names
    name = next(n for n in ("bitstamp_ethusd", "lobster_MSFT", "demo_SYNTH") if n in dataset_names())
    v = frames.View(name)
    v.events
    assert v.quick() is None, "the index is being made, the first window is cut directly"
    a = v.text("market", name, 0)
    v._making.join(20)
    assert v.quick() is v.index and v.text("market", name, 0) == a, "and both ways give the same bytes"


def test_live_chain_keeps_up_and_its_memory_is_bounded():
    p = Player("bitstamp", ("BTCUSD",))
    p.at(8, lambda p: [account(p.one, f, spread_mult=0.05, key=f) for f in ("fixed", "inventory_aware")])
    t = time.perf_counter()
    m = p.run().one
    used, live = time.perf_counter() - t, (p.clock.t - p.start) / SEC
    assert used < live / 3, f"{live:.0f} s of market took {used:.1f} s"
    s = m.stage["total"].summary()
    assert m.stage["book"].summary()["p50"] < 5e6 and s["n"] > 1000
    assert m.monitor.rows.maxlen == KEEP_S and m.monitor.alerts.log.maxlen and m.incidents.maxlen and all(np.shares_memory(x.v, x.v) and len(x.v) == x.n for x in m.stage.values())
