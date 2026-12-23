"""Signals by hand, vendor adapters, data quality on real files."""

import numpy as np
import pandas as pd
import pytest
from conftest import A, ADD, B, CANCEL, CLEAR, EXECUTE, MODIFY, TRADE, ev
from quantlob import _core
from quantlob.data.adapters import REGISTRY, BitstampAdapter, CsvAdapter, DatabentoAdapter, load_dataset, snapshot_checks
from test_pnl import SEC, make_ds

N = {n: i for i, n in enumerate(_core.feature_names)}


def feats(e, tick=1, windows=(1, 2, 3, 4), hawkes=None):
    f = dict(windows=list(windows)) | ({"hawkes": hawkes} if hawkes else {})
    ts, mid, x = _core.feature_series(e, f, tick, 0, 10**18, 0)
    return ts, mid, x


def test_microprice_and_imbalance():
    _, mid, x = feats(ev((1, ADD, 1, B, 100, 30), (1, ADD, 2, A, 102, 10)))
    assert x[-1, N["imb1"]] == pytest.approx(0.5)
    micro = (10 * 100 + 30 * 102) / 40  # heavy bid pulls the price towards the ask
    assert mid[-1] + x[-1, N["micro_dev"]] == pytest.approx(micro)


def test_order_flow_imbalance():
    e = ev((1, ADD, 1, B, 100, 30), (1, ADD, 2, A, 102, 10), (2, ADD, 3, B, 100, 20), (3, ADD, 4, B, 101, 5), (4, CANCEL, 2, A, 102, 4))
    _, _, x = feats(e, windows=(1, 3, 3, 3))
    w1 = x[:, N["ofi_w0"]]
    assert w1[1] == pytest.approx(20 / (0.5 * (50 + 10)))  # +20 bid size
    assert w1[2] == pytest.approx(5 / (0.5 * (5 + 10)))  # new best bid counts in full
    assert w1[3] == pytest.approx(4 / (0.5 * (5 + 6)))  # shrinking ask is buying pressure


def test_trade_imbalance_uses_the_aggressor_side():
    e = ev((1, ADD, 1, B, 100, 30), (1, ADD, 2, A, 102, 50), (2, EXECUTE, 2, A, 102, 10), (3, EXECUTE, 1, B, 100, 5), (4, TRADE, 0, A, 101, 5))
    _, _, x = feats(e, windows=(1, 3, 3, 3))
    assert x[1:, N["trade_imb_w0"]].tolist() == [1.0, -1.0, 1.0]
    assert x[-1, N["trade_imb_w1"]] == pytest.approx((10 - 5 + 5) / 20)


def test_hawkes_intensity_recursion():
    h = [[0.5, 2.0, 3.0]] + [[0, 0, 1]] * 3
    e = ev((1, ADD, 1, B, 100, 30), (1, ADD, 2, A, 102, 50), (SEC, EXECUTE, 2, A, 102, 1), (2 * SEC, EXECUTE, 2, A, 102, 1))
    _, _, x = feats(e, hawkes=h)
    assert x[-1, N["hawkes_buy"]] == pytest.approx(0.5 + 2.0 * (1 + np.exp(-3.0)))


def test_volatility_of_a_random_walk():
    """Mid moves one tick up or down every second: sigma is 1 tick per sqrt(second)."""
    rng = np.random.default_rng(0)
    p, rows = 10000, [(1, ADD, 1, B, 9999, 5), (1, ADD, 2, A, 10001, 5)]
    for i in range(1, 3000):
        p += rng.choice([-1, 1])
        rows += [(i * SEC, MODIFY, 1, B, p - 1, 5), (i * SEC, MODIFY, 2, A, p + 1, 5)]
    _, _, x = feats(ev(*rows))
    assert x[1000:, N["vol"]].mean() == pytest.approx(1.0, abs=0.05)


def test_csv_round_trip(synth, tmp_path):
    _, tape = synth(seed=4, n=3000)
    ds = make_ds(tape)
    CsvAdapter.dump(ds, tmp_path / "x.csv")
    assert np.array_equal(CsvAdapter().load(tmp_path / "x.csv", "T").events, ds.events)
    bad = tmp_path / "bad.csv"
    bad.write_text("ts_ns,type,order_id,side,price,qty\n1,FOO,1,B,1,1\n")
    with pytest.raises(ValueError, match="FOO"):
        CsvAdapter().load(bad, "T")


def test_databento_fill_and_cancel_are_not_counted_twice(tmp_path):
    """Synthetic records in Databento's MBO layout: trade + fill + cancel is one execution."""
    rows = [(1, "R", "N", 0, 0, 0), (2, "A", "B", 10.00, 100, 1), (2, "A", "A", 10.01, 80, 2), (3, "T", "A", 10.00, 40, 0), (3, "F", "B", 10.00, 40, 1),
            (3, "C", "B", 10.00, 40, 1), (4, "M", "B", 10.00, 30, 1), (5, "T", "B", 10.005, 7, 0), (6, "C", "A", 10.01, 80, 2)]
    df = pd.DataFrame(rows, columns=["ts_event", "action", "side", "price", "size", "order_id"])
    df.to_csv(tmp_path / "d.csv", index=False)
    ds = DatabentoAdapter().load(tmp_path / "d.csv", "T")
    assert ds.events["type"].tolist() == [CLEAR, ADD, ADD, EXECUTE, MODIFY, TRADE, CANCEL]
    assert ds.events["side"].tolist()[3] == B and ds.events["side"].tolist()[5] == A  # hidden sell order was hit by a buyer
    b = _core.OrderBook()
    assert b.apply(ds.events[:6]) == 0 and b.best(B) == (100000, 30)
    assert set(REGISTRY) >= {"lobster", "databento", "csv", "bitstamp"}


@pytest.mark.parametrize("sym", ["AAPL", "AMZN", "GOOG", "INTC", "MSFT"])
def test_lobster_reconstruction_quality(sym):
    try:
        ds = load_dataset(f"lobster_{sym}")
    except FileNotFoundError:
        pytest.skip("LOBSTER sample not downloaded")
    assert ds.meta["touch_match"] > 0.9999 - 1e-4
    assert ds.meta["exec_at_head_rate"] > 0.97
    b = _core.OrderBook()
    assert b.apply(ds.events) <= 5 and b.validate() == ""


@pytest.mark.parametrize("pair", ["btcusd", "ethusd"])
def test_live_book_equals_exchange_snapshot(pair):
    try:
        checks = snapshot_checks(f"bitstamp_{pair}")
    except FileNotFoundError:
        pytest.skip("no recording")
    if not checks:
        pytest.skip("no independent snapshot taken during this recording")
    for c in checks:
        assert c["match"] == 1.0 and c["orders_in_book"] == c["orders_in_snapshot"] and c["events_not_applied"] == 0 and c["invariants"] == "ok"


def _recording(path, gap_us):
    """Two stretches of a recording. Orders 1, 2, 3 and 5 rest before the gap; the second snapshot comes `gap_us` after it."""
    import gzip
    row = lambda us, k, oid, side, px, q, tr=0: f"{us * 1000},{us},{k},{oid},{side},{px},{q},{tr},,\n"  # noqa: E731
    t = 300 + gap_us
    a = [row(0, "R", 0, 0, 0, 0), row(100, "C", 5, 0, 99.0, 1), row(200, "S", 1, 0, 100.0, 2), row(200, "S", 2, 1, 101.0, 2),
         row(200, "S", 5, 0, 99.0, 1), row(300, "C", 3, 0, 100.0, 4)]
    # during the gap: 1 is gone, 3 shrank, 8 joined behind it, 9 improved the ask; 2 and 5 are unchanged
    b = [row(0, "R", 0, 0, 0, 0), row(t - 10, "C", 7, 0, 98.0, 1), row(t, "S", 3, 0, 100.0, 3), row(t, "S", 8, 0, 100.0, 6), row(t, "S", 5, 0, 99.0, 1),
         row(t, "S", 7, 0, 98.0, 1), row(t, "S", 9, 1, 100.5, 1),
         row(t, "S", 2, 1, 101.0, 2), row(t - 1, "D", 6, 0, 100.4, 5), row(t, "S", 6, 0, 100.4, 5),  # deleted just before the snapshot, which still lists it
         row(t + gap_us + 1000, "D", 7, 0, 98.0, 1)]
    path.write_bytes(gzip.compress("".join(a + b).encode()))
    return "".join(a), t * 1000


def test_short_gap_is_repaired_from_the_next_snapshot(tmp_path):
    _, t = _recording(tmp_path / "r.csv.gz", 3_000_000)
    ds = BitstampAdapter().load(tmp_path / "r.csv.gz", "x")
    assert ds.meta["reconnects"] == 1 and [g["seconds"] for g in ds.meta["repaired_gaps"]] == [3.0]
    fix = {int(e["id"]): (int(e["type"]), int(e["flags"])) for e in ds.events if e["ts"] == t}
    assert fix == {1: (CANCEL, 2), 3: (MODIFY, 2), 8: (ADD, 2), 7: (ADD, 2), 9: (ADD, 0)}  # only what changed; 9 may have traded with us
    b = _core.OrderBook()
    assert b.apply(ds.events) == 0 and b.validate() == ""
    assert b.queue(B, 10000) == [(3, 3 * 10**8), (8, 6 * 10**8)]  # 3 kept its place
    assert b.best(A) == (10050, 10**8) and b.best(B) == (10000, 9 * 10**8)


def test_long_gap_is_never_joined(tmp_path):
    """Regression: two sides of a long gap must not end up in one book."""
    import gzip
    f = tmp_path / "r.csv.gz"
    a, t = _recording(f, 60_000_000)
    ds = BitstampAdapter().load(f, "x")
    assert ds.t0 == t and set(ds.events["id"].tolist()) == {2, 3, 5, 7, 8, 9} and ds.meta["repaired_gaps"] == []
    f.write_bytes(gzip.compress(a.replace(",S,", ",X,").encode()))
    with pytest.raises(ValueError, match="snapshot"):
        BitstampAdapter().load(f, "x")



def test_event_streams_hold_every_distinct_time_once():
    from quantlob.data.dataset import ADD, ASK, BID, CANCEL, EXECUTE, SEC, TRADE
    from quantlob.research.hawkes import STREAMS, streams
    from test_tape import wild_market
    ds = wild_market(9)
    e, t0, t1 = ds.events, ds.t0 + SEC, ds.t1 - SEC
    got = streams(e, t0, t1)
    w = e[(e["ts"] >= t0) & (e["ts"] < t1)]
    trade = np.isin(w["type"], (EXECUTE, TRADE))
    want = [trade & (w["side"] == ASK), trade & (w["side"] == BID), w["type"] == CANCEL, w["type"] == ADD]
    for k, m in zip(STREAMS, want):
        assert np.array_equal(got[k], np.unique(w["ts"][m] - t0) / SEC) and len(got[k]) > 10, k


def test_cross_excitation_can_find_a_memory_of_a_few_microseconds():
    """The orders of 2025 answer each other within microseconds. A limit on the decay rate that was too low made the larger model
    fit worse than the smaller one that it contains."""
    from quantlob.data.dataset import EVENT_DTYPE, SEC
    from quantlob.research import hawkes
    rng = np.random.default_rng(3)
    first = np.sort(rng.integers(0, 200 * SEC, 1500))
    t = np.concatenate([first, first + rng.integers(500, 6000, len(first))])  # every event is answered after 0.5 to 6 microseconds
    kind = np.tile(np.array([CANCEL, ADD, EXECUTE, EXECUTE], np.uint8), len(t) // 4)
    e = np.zeros(len(t), EVENT_DTYPE)
    e["ts"], e["type"], e["side"] = t, kind, np.where(np.arange(len(t)) % 4 == 2, B, A)
    e = e[np.argsort(e["ts"], kind="stable")]

    class Tape:
        def window(self, a, b):
            return e[(e["ts"] >= a) & (e["ts"] < b)]
    out = hawkes.fit_cross(Tape(), (0, 120 * SEC), (120 * SEC, 200 * SEC))
    assert all(r["mu"] is not None for r in out["rows"])
    assert max(r["beta"] for r in out["rows"]) > np.exp(10)  # beyond the old limit
    assert all(r["gain_poisson"] > 0 for r in out["rows"])
