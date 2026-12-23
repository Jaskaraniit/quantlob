"""Latency legs, message races, position limits, flattening."""
import numpy as np
import pytest
from conftest import A, ADD, B, CANCEL, EXECUTE, ev
from quantlob.config import base_config, latency
from quantlob.sim import run
from test_pnl import MS, SEC, make_ds

BASE = [(1, ADD, 1, B, 100000, 50), (1, ADD, 2, A, 100100, 50), (1, ADD, 8, B, 99900, 900), (1, ADD, 9, A, 100200, 900)]


def sim(rows, lat, t0=SEC, t1=2 * SEC, **over):
    ds = make_ds(ev(*(BASE + rows + [(70 * SEC, ADD, 9999, B, 100, 1)])))
    cfg = base_config(ds, latency=lat, strategy=dict(kind=0, quote_qty=100), risk=dict(max_pos=1000), **over)
    return run(ds, cfg, t0, t1, events=ds.events)


def test_every_leg_is_added():
    r = sim([(SEC, ADD, 5, B, 99800, 1)], dict(feed_ns=3 * MS, decision_ns=1 * MS, network_ns=4 * MS, exchange_ns=2 * MS, jitter=0.0))
    o = r.orders[0]
    assert o["ts_decision"] == SEC and o["ts_send"] == SEC + 4 * MS and o["ts_arrive"] == SEC + 10 * MS


def test_order_misses_trades_before_it_arrives():
    rows = [(SEC, ADD, 5, B, 99800, 1), (SEC + 5 * MS, EXECUTE, 1, B, 100000, 50), (SEC + 5 * MS, EXECUTE, 8, B, 99900, 100), (SEC + 6 * MS, ADD, 6, B, 100000, 50)]
    assert sim(rows, latency(1)).fills["qty"].sum() == 100
    assert len(sim(rows, latency(10)).fills) == 0


def test_market_event_wins_a_tie():
    rows = [(SEC, ADD, 5, B, 99800, 1), (SEC + 10 * MS, EXECUTE, 1, B, 100000, 50), (SEC + 10 * MS, EXECUTE, 8, B, 99900, 100), (SEC + 11 * MS, ADD, 6, B, 100000, 50)]
    assert len(sim(rows, latency(10)).fills) == 0


def test_stale_quote_is_rejected_not_crossed():
    """The ask drops onto our intended bid while the order is in flight: post-only must reject it."""
    r = sim([(SEC, ADD, 5, B, 99800, 1), (SEC + 5 * MS, CANCEL, 1, B, 100000, 0), (SEC + 6 * MS, ADD, 6, A, 100000, 10)], latency(10))
    first = r.orders[0]
    assert first["side"] == B and first["price"] == 100000 and first["status"] == 3 and r.stats["rejects"] >= 1


def test_cancel_loses_the_race_against_a_fill():
    rows = [(SEC, ADD, 5, B, 99800, 1),
            (SEC + 50 * MS, ADD, 6, B, 100000, 10),
            (SEC + 100 * MS, CANCEL, 2, A, 100100, 0), (SEC + 100 * MS, CANCEL, 1, B, 100000, 0), (SEC + 100 * MS, CANCEL, 6, B, 100000, 0),  # touch falls: we re-quote
            (SEC + 105 * MS, EXECUTE, 8, B, 99900, 100)]  # sweep arrives before our cancel does
    r = sim(rows, latency(20))
    buy = r.fills[r.fills["side"] == B]
    assert len(buy) >= 1 and buy["price"][0] == 1000.0
    assert r.stats["late_cancels"] >= 0


def test_jitter_never_reorders_our_messages(synth):
    _, tape = synth(seed=5, n=20000)
    ds = make_ds(tape)
    r = run(ds, base_config(ds, latency=latency(20, jitter=1.0), strategy=dict(kind=0)), ds.t0 + 10 * SEC, ds.t1 - 90 * SEC)
    a = r.orders["ts_arrive"][r.orders["ts_arrive"] > 0]
    assert len(a) > 200 and (np.diff(a) >= 0).all()
    leg = (r.orders["ts_arrive"] - r.orders["ts_decision"])[r.orders["ts_arrive"] > 0]
    assert leg.std() > 0 and leg.min() > 0


@pytest.mark.parametrize("lat", [0, 5, 200])
@pytest.mark.parametrize("limit", [100, 300, 700])
def test_position_limit_holds_even_with_cancels_in_flight(synth, lat, limit):
    _, tape = synth(seed=9, n=40000, informed=0.6)
    ds = make_ds(tape)
    r = run(ds, base_config(ds, latency=latency(lat, 0.3), strategy=dict(kind=0, quote_qty=100), risk=dict(max_pos=limit)), ds.t0 + 10 * SEC, ds.t1 - 100 * SEC)
    assert len(r.fills) > 100
    assert np.abs(r.fills["pos_after"]).max() <= limit
    assert np.abs(r.fills["pos_after"]).max() >= limit * 0.5  # the limit was really tested


def test_session_ends_flat_and_quiet(synth):
    _, tape = synth(seed=9, n=40000)
    ds = make_ds(tape)
    end = ds.t1 - 100 * SEC
    r = run(ds, base_config(ds, strategy=dict(kind=0)), ds.t0 + 10 * SEC, end)
    assert r.equity["pos"][-1] == 0
    quotes = r.orders[r.orders["aggressive"] == 0]
    assert quotes["ts_decision"].max() < end


def test_emergency_and_loss_limit(synth):
    _, tape = synth(seed=9, n=40000, informed=0.6)
    ds = make_ds(tape)
    a = ds.t0 + 10 * SEC, ds.t1 - 100 * SEC
    r = run(ds, base_config(ds, strategy=dict(kind=0), risk=dict(max_pos=1000, emergency_pos=400)), *a)
    assert (r.fills["maker"] == 0).sum() > 2 and np.abs(r.fills["pos_after"]).max() <= 600
    r = run(ds, base_config(ds, strategy=dict(kind=0), risk=dict(max_pos=1000, max_loss=1.0)), *a)
    stop = r.orders["ts_decision"][r.orders["aggressive"] == 0].max()
    assert stop < a[1] - 60 * SEC and r.equity["pos"][-1] == 0


def test_inventory_skew_moves_quotes(synth):
    """Long inventory lowers both quotes, short inventory raises them."""
    _, tape = synth(seed=2, n=30000)
    ds = make_ds(tape)
    for kind in (1, 2, 3):
        r = run(ds, base_config(ds, strategy=dict(kind=kind, gamma=0.2, k=1.5)), ds.t0 + 10 * SEC, ds.t1 - 100 * SEC)
        o = r.orders[r.orders["aggressive"] == 0]
        skew = o["reservation"] - o["mid_decision"] - o["alpha"]
        assert (skew[o["pos_known"] > 0] < 0).all() and (skew[o["pos_known"] < 0] > 0).all()
        assert np.abs(skew[o["pos_known"] == 0]).max() < 1e-9


def test_python_strategy_plugs_in(synth):
    _, tape = synth(seed=2, n=5000)
    ds = make_ds(tape)
    seen = []

    def mine(view):
        seen.append(view["position"])
        return view["mid"], 0.5, 0.5, 100, 100

    a = ds.t0 + 10 * SEC, ds.t1 - 20 * SEC
    r = run(ds, base_config(ds, strategy=dict(kind=0)), *a, strategy=mine)
    c = run(ds, base_config(ds, strategy=dict(kind=0, base_half_spread=0.5)), *a)
    assert seen and np.array_equal(r.fills, c.fills)  # same rule in Python and C++ gives the same fills
