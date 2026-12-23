"""Queue position and fill rules, one hand-computed case per rule."""
import numpy as np
import pytest
from conftest import A, ADD, B, CANCEL, EXECUTE, MODIFY, TRADE, ev
from quantlob import _core

FIFO, PROB, DEPL, CONS, NAIVE = range(5)
BASE = [(1, ADD, 1, B, 100, 50), (1, ADD, 2, B, 100, 30), (1, ADD, 90, B, 99, 500), (1, ADD, 91, A, 102, 500)]


def probe(rows, kind=FIFO, side=B, price=100, qty=10, ts=1, **kw):
    e = ev(*(BASE + rows + [(10**6, ADD, 999, B, 1, 1)]))
    r = _core.run_probes(e, [ts], [side], [price], [qty], 10**9, 1, kind=kind, **kw)
    return {k: v[0] for k, v in r.items()}


def test_joins_the_back():
    p = probe([])
    assert p["ahead0"] == 80 and p["filled"] == 0


def test_fifo_needs_the_whole_queue_to_clear():
    p = probe([(2, EXECUTE, 1, B, 100, 50), (3, EXECUTE, 2, B, 100, 30)])
    assert p["filled"] == 0 and p["exec_ahead"] == 80
    p = probe([(2, EXECUTE, 1, B, 100, 50), (3, EXECUTE, 2, B, 100, 30), (4, ADD, 3, B, 100, 20), (5, EXECUTE, 3, B, 100, 4)])
    assert (p["filled"], p["ts_first"], p["ts_full"]) == (4, 5, 0)  # order 3 is behind us: its fill was ours


def test_cancel_ahead_versus_behind():
    late = [(2, ADD, 3, B, 100, 40)]
    p = probe(late + [(3, CANCEL, 3, B, 100, 0)])
    assert p["cancel_ahead"] == 0
    p = probe(late + [(3, CANCEL, 1, B, 100, 0), (4, CANCEL, 2, B, 100, 10)])
    assert p["cancel_ahead"] == 60


def test_partial_then_full_fill():
    p = probe([(2, CANCEL, 1, B, 100, 0), (2, CANCEL, 2, B, 100, 0), (3, ADD, 3, B, 100, 50), (4, EXECUTE, 3, B, 100, 6), (5, EXECUTE, 3, B, 100, 44)])
    assert (p["ts_first"], p["ts_full"], p["filled"]) == (4, 5, 10)


def test_no_fill_when_the_exchange_skips_the_queue():
    """Regression: recorded data contains executions of orders that are not first in line. Orders 1 and 2 are ahead
    of us and were passed over, so the trade cannot be ours either, whichever way it reaches our price."""
    late = [(2, ADD, 3, B, 100, 50)]
    for kind in (FIFO, PROB, DEPL, CONS):
        assert probe(late + [(3, EXECUTE, 3, B, 100, 50)], kind)["filled"] == 0
        assert probe([(3, EXECUTE, 90, B, 99, 50)], kind)["filled"] == 0  # a worse price trades while 80 rest ahead
        assert probe([(3, ADD, 7, A, 100, 50)], kind)["filled"] == 0  # locked market in the data
    assert probe(late + [(3, EXECUTE, 3, B, 100, 50)], NAIVE)["filled"] == 10


def test_trade_through_and_volume_limit():
    p = probe([(2, CANCEL, 1, B, 100, 0), (2, CANCEL, 2, B, 100, 0), (3, EXECUTE, 90, B, 99, 7)])
    assert (p["filled"], p["reason"]) == (7, 1)  # only 7 traded through, so only 7 can be ours


def test_crossing_limit_order_fills_us():
    p = probe([(2, CANCEL, 1, B, 100, 0), (2, CANCEL, 2, B, 100, 0), (3, ADD, 5, A, 100, 8)])
    assert (p["filled"], p["reason"]) == (8, 2)


def test_hidden_trades_respect_displayed_priority():
    p = probe([(2, TRADE, 0, B, 100, 9)])
    assert p["filled"] == 0  # 80 displayed shares are still ahead of us
    p = probe([(2, CANCEL, 1, B, 100, 0), (2, CANCEL, 2, B, 100, 0), (3, TRADE, 0, B, 100, 9)])
    assert (p["filled"], p["reason"]) == (9, 3)
    p = probe([(2, TRADE, 0, B, 101, 9)])
    assert p["filled"] == 0  # traded at a better price than ours


def test_modify_moves_orders_around_us():
    p = probe([(2, MODIFY, 1, B, 100, 20)])
    assert p["cancel_ahead"] == 30  # shrank in place
    p = probe([(2, MODIFY, 1, B, 100, 70), (3, EXECUTE, 2, B, 100, 30), (4, EXECUTE, 1, B, 100, 5)])
    assert p["cancel_ahead"] == 50 and p["filled"] == 5  # grew, so it went behind us


def test_level_only_models():
    late = [(2, ADD, 3, B, 100, 80)]  # ahead 80, behind 80
    assert probe(late + [(3, CANCEL, 1, B, 100, 40)], CONS)["cancel_ahead"] == 0
    assert probe(late + [(3, CANCEL, 1, B, 100, 40)], DEPL, phi=1.0)["cancel_ahead"] == 20
    assert probe(late + [(3, CANCEL, 1, B, 100, 40)], DEPL, phi=0.5)["cancel_ahead"] == 10
    hits = [probe(late + [(3, CANCEL, 1, B, 100, 40)], PROB, seed=s)["cancel_ahead"] for s in range(400)]
    assert set(hits) == {0, 40} and 0.42 < np.mean(np.array(hits) > 0) < 0.58
    # no estimate may exceed the visible level size
    assert probe([(2, CANCEL, 1, B, 100, 0)], CONS)["cancel_ahead"] == 50


def test_naive_model_fills_on_first_touch():
    p = probe([(2, EXECUTE, 1, B, 100, 1)], NAIVE)
    assert p["filled"] == 10


def test_post_only_never_crosses():
    p = probe([], price=102)
    assert p["reason"] == 254 and p["filled"] == 0


@pytest.mark.parametrize("seed", [1, 2])
def test_conservative_is_never_faster_than_fifo(synth, seed):
    cmds, tape = synth(seed=seed, n=30000)
    rng = np.random.default_rng(seed)
    n = 400
    ts = np.sort(rng.integers(tape["ts"][2000], tape["ts"][-3000], n))
    side = rng.choice([B, A], n).astype(np.int8)
    run = lambda k: _core.run_probes(tape, ts, side, np.zeros(n, np.int64), np.full(n, 100), 10**14, 100, kind=k)  # noqa: E731
    f, c, nv = run(FIFO), run(CONS), run(NAIVE)
    inf = np.iinfo(np.int64).max
    t = lambda r: np.where(r["ts_first"] > 0, r["ts_first"], inf)  # noqa: E731
    assert (t(f) < inf).sum() > 100
    assert np.all(t(c) >= t(f)) and np.all(t(nv) <= t(f))


def test_our_orders_share_one_aggressor():
    """A 30-lot sweep cannot fill two of our own orders with 30 lots each."""
    clear = [(2, CANCEL, 1, B, 100, 0), (2, CANCEL, 2, B, 100, 0), (2, CANCEL, 90, B, 99, 0), (2, ADD, 50, B, 98, 500)]
    e = ev(*(BASE + clear + [(5, EXECUTE, 50, B, 98, 30), (10**6, ADD, 999, B, 1, 1)]))
    r = lambda shared: _core.run_probes(e, [3, 3], [B, B], [100, 99], [20, 20], 10**9, 1, shared=shared)["filled"].tolist()  # noqa: E731
    assert r(True) == [20, 10]  # better price first, then what is left
    assert r(False) == [20, 20]
    late = [(2, ADD, 3, B, 100, 50), (4, CANCEL, 1, B, 100, 0), (4, CANCEL, 2, B, 100, 0), (5, EXECUTE, 3, B, 100, 30), (10**6, ADD, 999, B, 1, 1)]
    same = _core.run_probes(ev(*(BASE + late)), [1, 1], [B, B], [100, 100], [20, 20], 10**9, 1, shared=True)["filled"]
    assert same.sum() == 30  # two orders at one price
