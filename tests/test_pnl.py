"""P&L, fees and attribution: hand-computed cases plus identities on busy runs."""
import numpy as np
import pytest
from conftest import A, ADD, B, EXECUTE, ev
from quantlob.config import FEES, base_config, latency
from quantlob.data.dataset import Dataset, Instrument
from quantlob.metrics import attribution, bucket_pnl, compute_metrics, markouts, max_drawdown
from quantlob.sim import run

SEC = 10**9
MS = 10**6


def make_ds(events, tick=100):
    return Dataset("t", events, Instrument("T", tick, 1e4), int(events["ts"][0]), int(events["ts"][-1]))


@pytest.fixture
def one_round_trip():
    """Buy 100 at 10.00 from a sweep, sell 100 at 10.01, both as maker; mid is 10.005 until 3 s, then 10.015."""
    e = ev((1, ADD, 1, B, 99900, 500), (1, ADD, 2, A, 100200, 500), (1, ADD, 3, B, 100000, 10), (1, ADD, 4, A, 100100, 10),
           (1 * SEC, ADD, 5, B, 99800, 1),  # wakes the strategy: it joins 10.00 / 10.01 behind 10 shares
           (2 * SEC, EXECUTE, 3, B, 100000, 10), (2 * SEC, EXECUTE, 1, B, 99900, 100),  # sweep through our bid
           (2 * SEC + 5, ADD, 6, B, 100000, 10),
           (3 * SEC, EXECUTE, 4, A, 100100, 10), (3 * SEC, EXECUTE, 2, A, 100200, 100),  # sweep through our ask
           (60 * SEC, ADD, 7, B, 99700, 1), (90 * SEC, ADD, 8, B, 99700, 1))
    return make_ds(e)


def test_round_trip_by_hand(one_round_trip):
    cfg = base_config(one_round_trip, latency=latency(0), fees=FEES["nasdaq_base"], strategy=dict(kind=0, base_half_spread=0.5, quote_qty=100),
                      risk=dict(max_pos=100), impact=dict(eta=0.0))
    r = run(one_round_trip, cfg, SEC, 3 * SEC + 1, events=one_round_trip.events)
    f = r.fills
    assert f["side"].tolist() == [1, -1] and f["price"].tolist() == [1000.0, 1001.0] and f["qty"].tolist() == [100, 100]
    assert f["reason"].tolist() == [1, 1]  # both were trade-throughs
    # rebates 2 * 100 * 0.0020; SEC fee 0.224 bps of 1001; TAF 100 * 0.000119
    fees = -0.40 + 0.224e-4 * 1001.0 + 0.0119
    a = attribution(r)
    assert a["fees"] == pytest.approx(-fees)
    assert a["net"] == pytest.approx(100 * 0.01 - fees)
    assert a["spread_capture"] == pytest.approx(0.5 + 0.5)
    assert r.equity["pos"][-1] == 0


@pytest.mark.parametrize("kind", [0, 1, 2, 3])
@pytest.mark.parametrize("queue", [0, 1, 3, 4])
def test_attribution_adds_up_to_accounting(synth, kind, queue):
    """attribution() itself raises on a mismatch; here it is also checked against a cash ledger rebuilt from fills."""
    _, tape = synth(seed=11, n=60000, informed=0.4)
    ds = make_ds(tape)
    cfg = base_config(ds, fees=FEES["nasdaq_base"], queue=dict(kind=queue), risk=dict(max_pos=600, emergency_pos=500),
                      strategy=dict(kind=kind, gamma=0.1, k=2.0, spread_mult=0.5, weights=dict(imb1=0.5), size_coef=0.5), impact=dict(eta=1.0, signal_kappa=0.3))
    r = run(ds, cfg, ds.t0 + 20 * SEC, ds.t1 - 100 * SEC)
    f = r.fills
    assert len(f) > (200 if kind == 0 else 15)
    assert kind != 0 or (f["maker"] == 0).any()
    a = attribution(r)
    cash = -(f["side"] * f["qty"] * f["price"]).sum() * 0.01
    pos = (f["side"] * f["qty"]).sum()
    assert pos == r.equity["pos"][-1]
    assert a["net"] == pytest.approx(cash + pos * r.equity["mid"][-1] * 0.01 - f["fee"].sum() - f["impact"].sum(), rel=1e-9)
    assert bucket_pnl(r).sum() == pytest.approx(a["net"])
    assert a["gross"] == pytest.approx(a["spread_capture"] + a["adverse_selection"] + a["inventory"] + a["slippage"])
    for h in (1, 100, 10000):  # moving the horizon only shifts money between two buckets
        b = attribution(r, h)
        assert b["net"] == pytest.approx(a["net"]) and b["adverse_selection"] + b["inventory"] == pytest.approx(a["adverse_selection"] + a["inventory"])


def test_fee_signs():
    ds = make_ds(ev((1, ADD, 1, B, 1000, 1), (1, ADD, 2, A, 1100, 1)))
    for name, c in FEES.items():
        assert c.get("taker_per_unit", 0) >= 0 and c.get("taker_bps", 0) >= 0, name
    assert base_config(ds, fees=FEES["zero"])["fees"] == {}


def test_taker_walks_the_book_and_pays_impact():
    """Emergency flattening of a long position crosses the spread level by level."""
    rows = [(1, ADD, 1, B, 99900, 30), (1, ADD, 9, B, 99800, 500), (1, ADD, 2, A, 100200, 500), (1, ADD, 3, B, 100000, 10), (1, ADD, 4, A, 100100, 10),
            (SEC, ADD, 5, B, 99700, 1), (2 * SEC, EXECUTE, 3, B, 100000, 10), (2 * SEC, EXECUTE, 9, B, 99800, 100)]
    rows += [(3 * SEC + i * SEC, ADD, 100 + i, B, 99600, 1) for i in range(100)]
    ds = make_ds(ev(*rows))
    cfg = base_config(ds, latency=latency(0), fees=FEES["nasdaq_base"], strategy=dict(kind=0, quote_qty=100), risk=dict(max_pos=100), impact=dict(eta=1.0))
    r = run(ds, cfg, SEC, 3 * SEC, events=ds.events)
    t = r.fills[r.fills["maker"] == 0]
    assert t["price"].tolist() == [999.0, 998.0] and t["qty"].tolist() == [30, 70]
    assert (t["fee"] > 0).all() and (t["impact"] >= 0).all()
    assert compute_metrics(r)["pnl_slippage"] < 0 and r.equity["pos"][-1] == 0


def test_markouts_have_the_right_sign():
    rows = [(1, ADD, 1, B, 99900, 500), (1, ADD, 2, A, 100200, 500), (1, ADD, 3, B, 100000, 10), (1, ADD, 4, A, 100100, 10), (SEC, ADD, 5, B, 99700, 1),
            (2 * SEC, EXECUTE, 3, B, 100000, 10), (2 * SEC, EXECUTE, 1, B, 99900, 100),
            (2 * SEC + 200 * MS, ADD, 6, A, 100000, 10),  # price drops after our buy
            (80 * SEC, ADD, 7, B, 99700, 1)]
    ds = make_ds(ev(*rows))
    r = run(ds, base_config(ds, latency=latency(0), strategy=dict(kind=0, quote_qty=100), risk=dict(max_pos=100)), SEC, 2 * SEC + 1, events=ds.events)
    m = markouts(r, r.fills["maker"] == 1)
    mid0, price = 1000.5, 1000.0
    assert m["vs_price"]["ticks"][0] == pytest.approx((999 + 1001) / 2 - price)  # 1 ms: the sweep moved the bid down
    assert m["vs_mid"]["ticks"][4] == pytest.approx((999 + 1001) / 2 - mid0)  # 100 ms
    assert m["vs_mid"]["ticks"][5] == pytest.approx((999 + 1000) / 2 - mid0)  # 500 ms: after the drop


def test_drawdown_counts_the_start():
    assert max_drawdown(np.array([-5.0, -3.0, -8.0])) == 8 and max_drawdown(np.array([1.0, 4.0, 2.0])) == 2
