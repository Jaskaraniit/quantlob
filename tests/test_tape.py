"""The compiled market tape must be indistinguishable from replaying the book, on any event stream."""
import json

import numpy as np
import pytest
from conftest import ADD, CANCEL, CLEAR, EXECUTE, MODIFY, TRADE
from quantlob import _core, regression
from quantlob.config import base_config, latency, merge
from quantlob.data.dataset import SEC, Dataset, Instrument
from quantlob.sim import compile_tape, run, run_many

FEATURES = dict(windows=[10, 50, 100, 500], hawkes=[[1.0, 2.0, 6.0]] * 4)


def wild_market(seed: int, n: int = 6000) -> Dataset:
    """Random but well-formed order flow with everything a feed can contain: modifies that keep or lose priority, partial
    cancels, unknown ids, hidden trades, orders revealed late (F_BY_ID) and a book reset."""
    rng = np.random.default_rng(seed)
    rows, live, ts, next_id = [], {}, SEC, 10
    mid = 1000
    for i in range(n):
        ts += int(rng.integers(0, 3)) * int(rng.integers(1, 40_000_000))
        if rng.random() < 0.02:
            mid += int(rng.choice([-1, 1]))
        u = rng.random()
        side = int(rng.choice([-1, 1]))
        if i == n // 2:
            rows.append((ts, 0, 0, 0, CLEAR, 0, 0, 0)), live.clear()
        elif u < 0.5 or len(live) < 30:
            px = (mid - 1 - int(rng.integers(0, 8)) if side > 0 else mid + 1 + int(rng.integers(0, 8))) * 100
            late = rng.random() < 0.1 and next_id > 200
            oid = int(rng.integers(next_id - 150, next_id)) * 10 + int(rng.integers(1, 10)) if late else next_id * 10
            next_id += 1
            if oid in live:
                continue
            q = int(rng.integers(1, 9)) * 100
            rows.append((ts, oid, px, q, ADD, side, 4 if late else 0, 0))
            live[oid] = [side, px, q]
        else:
            oid = int(rng.choice(list(live)))
            s, px, q = live[oid]
            v = rng.random()
            if v < 0.05:
                rows.append((ts, 999_999_999, px, 100, CANCEL, s, 0, 0))
            elif v < 0.45:
                x = q if rng.random() < 0.8 else max(1, q // 2)
                rows.append((ts, oid, px, 0 if x == q and rng.random() < 0.5 else x, CANCEL, s, 0, 0))
                live[oid][2] -= x
            elif v < 0.6:
                best = max((o for o in live.items() if o[1][0] == s), key=lambda o: s * o[1][1])[0]
                x = min(live[best][2], int(rng.integers(1, 5)) * 100)
                rows.append((ts, best, live[best][1], x, EXECUTE, s, 0, 0))
                live[best][2] -= x
            elif v < 0.7:
                rows.append((ts, 0, mid * 100, 100, TRADE, s, 0, 0))
            else:
                nq = int(rng.integers(0, 9)) * 100
                npx = px if rng.random() < 0.5 else px - s * 100
                rows.append((ts, oid, npx, nq, MODIFY, s, 0, 0))
                live[oid] = [s, npx, nq]
            for k in [k for k, o in live.items() if o[2] <= 0]:
                del live[k]
    ev = np.array(rows, dtype=_core.event_dtype)
    return Dataset("wild", ev, Instrument("W", 100, 1e4), int(ev["ts"][0]), int(ev["ts"][-1]), synthetic=True)


def assert_same(a, b):
    for k in ("orders", "fills", "equity", "mids_after"):
        x, y = getattr(a, k), getattr(b, k)
        assert len(x) == len(y) and x.tobytes() == y.tobytes(), k
    assert a.stats == b.stats


@pytest.mark.parametrize("seed", range(24))
def test_random_streams(seed):
    ds = wild_market(seed)
    a, b = ds.t0 + 2 * SEC, ds.t1 - 5 * SEC
    ev = ds.events
    fills = 0
    for kind, qk, lat in [(0, 0, 0.0), (0, 1, 1.0), (1, 2, 20.0), (2, 3, 5.0), (3, 0, 1.0), (3, 4, 50.0)]:
        cfg = merge(base_config(ds, latency=latency(lat, 0.3 if lat > 10 else 0)), {
            "features": FEATURES, "queue.kind": qk, "queue.phi": 0.5, "risk": dict(max_pos=800, emergency_pos=700, max_loss=50.0 if seed % 3 == 0 else 0.0),
            "strategy": dict(kind=kind, gamma=0.05, k=1.5, A=1.0, flow_coef=0.1, size_coef=0.2, weights=dict(imb1=0.5, ofi_w1=0.3, hawkes_imb=0.2) if kind == 3 else {})})
        x, y = run(ds, cfg, a, b, events=ev), run(ds, cfg, a, b, events=ev, tape=compile_tape(ev, cfg))
        assert_same(x, y)
        fills += len(x.fills)
    assert fills > 40  # the comparison is about something


def test_tape_book_and_features_match_the_live_ones():
    ds = wild_market(99, 4000)
    tape = _core.MarketTape(ds.events, FEATURES, 100)
    ts, x = tape.features()
    bts, _, bx = _core.feature_series(ds.events, FEATURES, 100, ds.t0, ds.t1 + 1, 0)
    i = np.searchsorted(ts, bts)
    assert len(bts) > 500 and np.array_equal(ts[i], bts) and np.array_equal(x[i], bx)


def test_run_many_equals_single_runs():
    ds = wild_market(5)
    cfgs = [merge(base_config(ds), {"strategy": dict(kind=0, base_half_spread=h)}) for h in (0.5, 1.0, 2.0, 3.0)]
    a, b = ds.t0 + 2 * SEC, ds.t1 - 95 * SEC if ds.t1 - ds.t0 > 200 * SEC else ds.t1
    for one, many in zip([run(ds, c, a, b) for c in cfgs], run_many(ds, cfgs, a, b)):
        assert_same(one, many)
        assert one.market_volume == many.market_volume


def test_missing_feature_and_wrong_tick_are_errors():
    ds = wild_market(1, 1500)
    cfg = merge(base_config(ds), {"strategy": dict(kind=3, weights=dict(ofi_w3=1.0))})
    with pytest.raises(ValueError, match="ofi_w3"):
        _core.MarketTape(ds.events, {}, 100, []).simulate({**cfg, "t_start": ds.t0, "t_end": ds.t1}, [SEC])
    with pytest.raises(ValueError, match="tick"):
        _core.MarketTape(ds.events, {}, 50).simulate({**cfg, "t_start": ds.t0, "t_end": ds.t1}, [SEC])


def test_checkpointed_replay_equals_a_fresh_one():
    ds = wild_market(3)
    cfg = {**base_config(ds, latency=latency(2)), "t_start": ds.t0 + SEC, "t_end": ds.t1}
    s = _core.ReplaySession(ds.events, cfg, 500)
    s.go(len(ds.events))
    assert s.checkpoints >= len(ds.events) // 500
    for i in (4321, 17, 2999, 3000, 3001, 0, 5000):
        fresh = _core.ReplaySession(ds.events, cfg)
        fresh.go(i)
        s.go(i)
        assert str(s.state(10)) == str(fresh.state(10)) and s.fills().tobytes() == fresh.fills().tobytes()
    with pytest.raises(ValueError, match="cannot go back"):
        fresh.go(1)


@pytest.mark.parametrize("path", ["book", "tape"])
def test_golden_synthetic(path):
    """The V1 engine's results, bit for bit."""
    want = json.loads(regression.GOLDEN.read_text())["synthetic"]
    got = regression.compute(regression.synthetic_cases(), tape=path == "tape")
    assert [k for k in want if any(got[k][x] != want[k][x] for x in regression.ARRAYS)] == []


def test_golden_experiments():
    """Every stored experiment whose data is available, on both paths."""
    golden, cases = json.loads(regression.GOLDEN.read_text())["experiments"], regression.experiment_cases()
    if not cases:
        pytest.skip("no market data available")
    want = golden | {k: regression.recorded(k) for k in cases if k not in golden}  # runs made after the golden record are held to what they stored themselves
    for tape in (False, True):
        got = regression.compute(cases, tape=tape)
        assert [k for k in got if any(got[k][x] != want[k][x] for x in regression.ARRAYS)] == []
