"""Determinism, replay controls and the absence of look-ahead."""
import numpy as np
from quantlob import _core
from quantlob.config import base_config, latency
from quantlob.sim import run
from test_pnl import SEC, make_ds


def setup(synth, **q):
    _, tape = synth(seed=21, n=30000, informed=0.3)
    ds = make_ds(tape)
    cfg = base_config(ds, latency=latency(5, 0.5), queue=q or dict(kind=0), strategy=dict(kind=3, gamma=0.1, k=2.0, weights=dict(imb1=0.4, ofi_w1=0.2)))
    return ds, cfg, ds.t0 + 20 * SEC, ds.t1 - 100 * SEC


def test_same_seed_same_result_and_other_seed_differs(synth):
    ds, cfg, a, b = setup(synth, kind=1)
    r1, r2 = run(ds, cfg, a, b), run(ds, cfg, a, b)
    for k in ("fills", "orders", "equity"):
        assert getattr(r1, k).tobytes() == getattr(r2, k).tobytes()
    assert run(ds, {**cfg, "seed": 2}, a, b).fills.tobytes() != r1.fills.tobytes()


def test_stepping_equals_running(synth):
    ds, cfg, a, b = setup(synth)
    ev = ds.window(a, b)
    r = run(ds, cfg, a, b, events=ev)
    s = _core.ReplaySession(ev, {**cfg, "t_start": a, "t_end": b})
    rng = np.random.default_rng(0)
    while s.step(int(rng.choice([1, 10, 100]))):
        pass
    assert len(r.fills) > 50 and s.fills()["ts"].tolist() == r.fills["ts"].tolist() and s.fills()["qty"].tolist() == r.fills["qty"].tolist()


def test_seek_lands_on_the_book_at_that_time(synth):
    ds, cfg, a, b = setup(synth)
    t = (a + b) // 2
    s = _core.ReplaySession(ds.events, {**cfg, "t_start": a, "t_end": b})
    s.seek(t)
    book = _core.OrderBook()
    book.apply(ds.events[ds.events["ts"] <= t])
    st = s.state(5)
    assert st["bids"] == book.depth(1, 5) and st["asks"] == book.depth(-1, 5) and st["ts"] <= t


def test_no_look_ahead(synth):
    """Everything up to T must be the same whether or not data after T exists."""
    ds, cfg, a, b = setup(synth)
    full = run(ds, cfg, a, b)
    cut = (a + b) // 2
    part = _core.simulate(ds.events[ds.events["ts"] <= cut], {**cfg, "t_start": a, "t_end": b}, [SEC])
    whole = _core.simulate(ds.events, {**cfg, "t_start": a, "t_end": b}, [SEC])
    f, g = whole["fills"], part["fills"]
    safe = cut - 1
    assert (f["ts"] < safe).sum() > 30
    cols = [c for c in f.dtype.names if c != "mid_post"]
    assert np.array_equal(f[f["ts"] < safe][cols], g[g["ts"] < safe][cols])
    o, p = whole["orders"], part["orders"]
    n = int((o["ts_decision"] < safe).sum())
    for c in ("ts_decision", "ts_send", "price", "qty", "side", "reservation", "alpha"):
        assert np.array_equal(o[c][:n], p[c][:n])
    assert len(full.fills) == len(f)


def test_window_cut_does_not_change_the_book(synth):
    ds, *_ = setup(synth)
    mid = (ds.t0 + ds.t1) // 2
    w = _core.slice_events(ds.events, mid, ds.t1)
    x, y = _core.OrderBook(), _core.OrderBook()
    x.apply(ds.events), y.apply(w)
    for s in (1, -1):
        assert x.depth(s, 99) == y.depth(s, 99)
        for px, _, _ in x.depth(s, 99):
            assert x.queue(s, px) == y.queue(s, px)
