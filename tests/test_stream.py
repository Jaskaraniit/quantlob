"""Live engine: events in arbitrary pieces give the same orders, fills and P&L as one replay; operator commands and account limits."""
import numpy as np
import pytest
from conftest import A, ADD, B, CANCEL, EXECUTE, ROOT, ev
from quantlob import _core
from quantlob.config import FEES, base_config, latency, merge
from quantlob.data.dataset import SEC, Dataset, Instrument
from quantlob.regression import ARRAYS, digest, synthetic_cases
from quantlob.sim import HORIZONS_NS, compile_tape, run

MS = 1_000_000


def pieces(e: np.ndarray, rng, longest: int = 400):
    """Random chunks that never split a batch."""
    cut = np.flatnonzero(np.diff(e["ts"]) > 0) + 1
    i = 0
    while i < len(e):
        j = int(cut[min(np.searchsorted(cut, i + rng.integers(1, longest)), len(cut) - 1)])
        j = j if j > i else len(e)
        yield e[i:j]
        i = j


def stream(e: np.ndarray, cfg: dict, seed: int = 0, idle: bool = True, controls=()) -> _core.LiveSession:
    """Feed `e` in random pieces. Between two pieces the clock moves on by a random part of the silence. Commands are given while running."""
    rng, s, todo = np.random.default_rng(seed), _core.LiveSession(cfg), list(controls)
    parts = list(pieces(e, rng))
    for p, nxt in zip(parts, parts[1:] + [None]):
        while todo and todo[0]["at"] < p["ts"][0]:
            s.control(todo.pop(0))
        # commands inside this piece have to be known before it is processed
        while todo and todo[0]["at"] < p["ts"][-1]:
            s.control(todo.pop(0))
        s.feed(p)
        if idle and nxt is not None:
            a, b = int(p["ts"][-1]), int(nxt["ts"][0])
            limit = todo[0]["at"] if todo else b
            for t in np.sort(rng.integers(a, max(a + 1, min(b, limit)), 2)):
                s.idle(int(t))
    for c in todo:
        s.control(c)
    s.finish()
    return s


def same(s: _core.LiveSession, r) -> None:
    got = dict(orders=s.orders(), fills=s.fills(), equity=s.equity(), mids_after=s.mids_after(HORIZONS_NS))
    for k in ARRAYS:
        assert digest(got[k]) == digest(getattr(r, k)), k


@pytest.mark.parametrize("name", list(synthetic_cases())[::4])
def test_pieces_equal_one_replay(name):
    ds, cfg, t0, t1 = synthetic_cases()[name]
    e = ds.window(t0, t1)
    r = run(ds, cfg, t0, t1, events=e)
    assert len(r.fills) > 5
    for seed in (0, 1):
        same(stream(e, r.config, seed, idle=seed == 1), r)


def commands(t0: int) -> list[dict]:
    at = lambda s: int(t0 + s * SEC)  # noqa: E731
    return [dict(at=at(20), op="limit", side=1, price=400 * 100, qty=50), dict(at=at(40), op="stop"), dict(at=at(55), op="resume"), dict(at=at(80), op="market", side=-1, qty=30),
            dict(at=at(90), op="limit", side=-1, price=10**8, qty=70), dict(at=at(100), op="flatten"), dict(at=at(130), op="resume")]


@pytest.mark.parametrize("kind", [0, 2, 3])
def test_commands_and_limits_replay_exactly(kind):
    """Commands given while the session runs, the same list given in advance, and the compiled tape: three ways, one result."""
    name = {0: "fixed/q0/1ms", 2: "glft/q2/20ms_jitter", 3: "signal/q1/1ms"}[kind]
    ds, cfg, t0, t1 = synthetic_cases()[name]
    e, todo = ds.window(t0, t1), commands(t0)
    cfg = merge(cfg, {"risk": dict(max_order=80, max_notional=2000.0, max_open=6, max_quotes_s=15, max_msgs_s=40)})
    r = run(ds, cfg | dict(controls=todo), t0, t1, events=e)
    live = stream(e, r.config | dict(controls=[]), 3, controls=todo)
    same(live, r)
    same(live, run(ds, cfg | dict(controls=todo), t0, t1, events=e, tape=compile_tape(e, cfg)))
    o = r.orders
    assert o["manual"].sum() >= 2 and digest(o) != digest(run(ds, cfg, t0, t1, events=e).orders)
    quiet = (o["ts_decision"] > t0 + 40 * SEC) & (o["ts_decision"] < t0 + 55 * SEC)
    assert not quiet.any()  # nothing is decided while stopped
    after = o[(o["ts_decision"] <= t0 + 40 * SEC)]
    assert (after["ts_end"] < t0 + 40 * SEC + 100 * MS).all()  # every order is gone once the cancels have arrived
    assert o["qty"].max() <= 80


# ------------------------------------------------------------------ by hand
def market(extra: list, n: int = 600) -> np.ndarray:
    """A quiet book, 100 at 99.99 and 100 at 100.01, with one harmless event every 100 ms."""
    rows = [(0, ADD, 1, B, 999900, 100), (0, ADD, 2, A, 1000100, 100)]
    rows += [((i + 1) * 100 * MS, ADD if i % 2 == 0 else CANCEL, 10_000 + i // 2, B, 990000, 1 if i % 2 == 0 else 0) for i in range(n)]
    return ev(*sorted(rows + extra, key=lambda r: r[0]))


def account(**risk) -> dict:
    ds = Dataset("hand", market([]), Instrument("X", 100, 1e4), 0, 100 * SEC)
    c = base_config(ds, latency=latency(10), fees=FEES["zero"], strategy=dict(kind=0, base_half_spread=1.0, quote_qty=10))
    return merge(c, dict(t_start=SEC, t_end=1000 * SEC, risk=dict(max_pos=1000) | risk))


def test_stop_cancels_without_any_market_event():
    """The kill switch works when the feed is dead: time alone carries the cancels to the exchange."""
    s = _core.LiveSession(account())
    e = market([])
    e = e[e["ts"] <= 5 * SEC]
    s.feed(e)
    s.idle(int(e["ts"][-1]) + 50 * MS)
    assert len(s.state()["ours"]) == 2
    s.control(dict(at=5 * SEC + 60 * MS, op="stop"))
    s.idle(5 * SEC + 61 * MS)
    assert s.state()["stopped"] and len(s.state()["ours"]) == 2  # the cancels are on their way: 1 ms decision, 5 ms to the exchange
    s.idle(5 * SEC + 70 * MS)
    assert s.state()["ours"] == [] and (s.orders()["status"] == 2).all()
    n = len(s.orders())
    s.feed(market([])[len(e):])
    assert len(s.orders()) == n and s.state()["pos"] == 0


def test_flatten_sells_the_position():
    s = _core.LiveSession(account())
    s.feed(market([(2 * SEC, EXECUTE, 1, B, 999900, 100), (2 * SEC + 1, ADD, 3, B, 999900, 60)], 30))
    assert s.state()["pos"] == 0  # 100 real shares were ahead of our 10
    s = _core.LiveSession(account())
    s.feed(market([(2 * SEC, EXECUTE, 1, B, 999900, 100), (2 * SEC + 1, ADD, 3, B, 999900, 60), (int(2.5 * SEC), EXECUTE, 3, B, 999900, 60)], 30))
    assert s.state()["pos"] == 10
    s.control(dict(at=4 * SEC, op="flatten"))
    s.feed(ev((4 * SEC + 200 * MS, ADD, 77, B, 999800, 5), (4 * SEC + 300 * MS, ADD, 78, B, 999800, 5)))
    assert s.state()["pos"] == 5  # the first bid took half; the second market order is on its way
    s.idle(4 * SEC + 400 * MS)
    f = s.fills()
    assert s.state()["pos"] == 0 and f["maker"].tolist() == [1, 0, 0] and f["reason"][-1] == 4
    assert s.state()["stopped"] and len(s.state()["ours"]) == 0


def test_operator_orders():
    s = _core.LiveSession(account() | dict(controls=[dict(at=0, op="stop")]))
    s.feed(market([], 20))
    s.control(dict(at=2 * SEC + 1, op="limit", side=1, price=999900, qty=40))
    s.control(dict(at=2 * SEC + 2, op="limit", side=1, price=1000100, qty=40))  # would cross: post-only refuses it
    s.idle(2 * SEC + 20 * MS)
    st = s.state()
    assert [x[:4] for x in st["ours"]] == [(1, 999900, 40, 100.0)] and s.orders()["status"].tolist() == [0, 3] and s.orders()["manual"].all()
    s.control(dict(at=3 * SEC, op="cancel", order=0))
    s.control(dict(at=3 * SEC, op="market", side=1, qty=150))
    s.idle(3 * SEC + 20 * MS)
    assert s.state()["ours"] == [] and s.state()["pos"] == 100  # 100 were offered, the rest of a market order expires
    assert s.orders()["status"].tolist() == [2, 3, 4]


@pytest.mark.parametrize("risk, check", [
    (dict(max_order=4), lambda s: s.orders()["qty"].max() == 4),
    (dict(max_notional=300.0), lambda s: s.orders()["qty"].max() == 3),  # 3 x 100.00 fits into 300 USD, 4 do not
    (dict(max_open=1), lambda s: len(s.state()["ours"]) == 1 and s.state()["held_back"] > 0),
    (dict(max_quotes_s=1), lambda s: np.diff(np.sort(s.orders()["ts_decision"])).min() >= SEC - 10 * MS),
    (dict(max_pos=6), lambda s: s.orders()["qty"].max() == 6),
])
def test_account_limits(risk, check):
    s = _core.LiveSession(account(**risk))
    s.feed(market([], 60))
    assert len(s.orders()) and check(s)


def test_message_limit_never_holds_back_a_cancel():
    """The touch moves every 100 ms, so the strategy wants to move its quotes ten times a second."""
    rows = [(0, ADD, 1, B, 999000, 100), (0, ADD, 2, A, 1001000, 100)]
    for i in range(1, 100):
        rows += [(i * 100 * MS, ADD, 100 + i, B, 999000 + 100 * (i % 7), 50), (i * 100 * MS + 50 * MS, CANCEL, 100 + i, B, 999000 + 100 * (i % 7), 0)]
    free, tight = _core.LiveSession(account()), _core.LiveSession(account(max_msgs_s=6))
    for s in (free, tight):
        s.feed(ev(*rows))
    a, b = free.orders(), tight.orders()
    assert len(b) < 0.5 * len(a) and tight.state()["held_back"] > 0
    per_s = np.bincount((b["ts_decision"] // SEC).astype(int))
    assert per_s.max() <= 6
    live = [o for o in b if o["status"] == 0]
    assert len(live) <= 2  # what was not replaced was still cancelled


def test_loss_limit_halts_and_closes():
    c = account(max_loss=0.5)
    s = _core.LiveSession(c)
    s.feed(market([(2 * SEC, EXECUTE, 1, B, 999900, 100), (2 * SEC + 1, ADD, 3, B, 999900, 60), (int(2.5 * SEC), EXECUTE, 3, B, 999900, 60),
                   (3 * SEC, ADD, 4, B, 999000, 500), (3 * SEC + 1, CANCEL, 2, A, 1000100, 0), (3 * SEC + 2, ADD, 5, A, 999100, 500)], 60))
    st = s.state()
    assert st["risk_state"] == 2 and st["pos"] == 0 and len(st["ours"]) == 0  # halted for good, position closed


def test_a_chunk_must_not_go_back_or_split_a_batch():
    s = _core.LiveSession(account())
    e = market([], 10)
    s.feed(e[:4])
    with pytest.raises(ValueError, match="later"):
        s.feed(e[3:5])
    with pytest.raises(ValueError, match="time order"):
        s.control(dict(at=5, op="stop"))
        s.control(dict(at=4, op="resume"))
    with pytest.raises(KeyError, match="unknown command"):
        s.control(dict(at=9, op="buy"))
    s.finish()
    with pytest.raises(ValueError, match="ended"):
        s.feed(e[4:])


@pytest.mark.skipif(not (ROOT / "data/normalized/bitstamp_ethusd.npy").exists(), reason="needs the Ether recording")
def test_recorded_coin_market_in_pieces():
    """Half an hour of a real market with the configuration of its study."""
    import json
    from quantlob.data.adapters import load_dataset
    from quantlob.research.experiments import Registry
    ds = load_dataset("bitstamp_ethusd")
    doc = json.loads((ROOT / "results/bitstamp_ethusd.json").read_text())
    cfg = Registry().load(doc["test"]["experiments"]["fixed"])["config"]
    cfg = merge(cfg, {"strategy": dict(base_half_spread=1.0)})
    t0, t1 = doc["split"]["train"][0], doc["split"]["train"][0] + 1800 * SEC
    e = ds.window(t0, t1)
    r = run(ds, cfg, t0, t1, events=e)
    assert len(r.orders) > 1000
    same(stream(e, r.config, 5), r)


# ------------------------------------------------------------------ the market side
def test_watching_decides_without_orders():
    s = _core.LiveSession(account() | dict(controls=[dict(at=0, op="watch")]))
    s.feed(market([], 60))
    st = s.state()
    assert st["watching"] and len(s.orders()) == 0 and st["quote"][:2] == (999900, 1000100) and st["stats"]["decisions"] > 40
    s.control(dict(at=7 * SEC, op="resume"))
    s.feed(ev((8 * SEC, ADD, 900, B, 990000, 1), (8 * SEC + 1, ADD, 901, B, 990000, 1)))
    assert len(s.orders()) == 2  # the same quotes, now as simulated orders


def test_outlook_of_a_resting_order():
    s = _core.LiveSession(account())
    rows = [(int((1.5 + 0.1 * i) * SEC), EXECUTE, 1, B, 999900, 1) for i in range(20)]
    s.feed(market(rows, 60))
    st = s.state()
    (p, eta, first, traded, gone), order = st["outlook"][0], st["ours"][0]
    assert (first, traded, gone) == (100, 20, 0)
    assert order[3] == 80 and 0 <= p < 0.01 and eta == pytest.approx((80 + 10) / st["exec_rate"][0])


def test_live_market_equals_the_historical_tools(synth):
    """Same book, same features at every second, same numbers for the browser, whatever the pieces."""
    e = synth(5, 40000)[1]
    from quantlob.config import base_config
    feats = base_config(Dataset("x", e[:10], Instrument("X", 100, 1e4), 0, 1))["features"]
    m, rows = _core.LiveMarket(feats, 100), []
    for p in pieces(e, np.random.default_rng(2), 900):
        rows.append(m.feed(p))
    c = {k: np.concatenate([r[k] for r in rows]) for k in rows[0]}
    ts, px, qty = _core.book_series(e, 1, 0)
    assert np.array_equal(c["ts"], ts) and np.array_equal(c["bid"], px[:, 0]) and np.array_equal(c["ask"], px[:, 1]) and np.array_equal(c["ask_qty"], qty[:, 1])
    x = _core.export_events(e)
    assert np.array_equal(c["kind"], x["kind"]) and np.array_equal(c["qty"], x["qty"])
    adds = (x["kind"] & 71) == 65  # accepted orders
    refs = np.cumsum(adds) - 1 - x["age"].astype(np.int64)
    own = np.isin(x["kind"] & 7, (2, 3, 4)) & (x["kind"] & 64 > 0)
    assert np.array_equal(c["order"][own], refs[own]) and np.array_equal(c["order"][adds], np.arange(adds.sum()))
    f_ts, mid, fx = _core.feature_series(e, feats, 100, int(c["at"][0]), int(e["ts"][-1]), SEC)
    assert np.array_equal(f_ts, c["at"]) and np.array_equal(fx, c["x"]) and np.array_equal(mid, (c["px"][:, 0] + c["px"][:, 10]) / 200)
    assert m.validate() == "" and not (c["state"] == 2).any()


def test_order_flow_imbalance_by_hand():
    m = _core.LiveMarket({}, 1)
    r = m.feed(ev((1, ADD, 1, B, 100, 50), (1, ADD, 2, A, 102, 40), (2, ADD, 3, B, 100, 5), (3, ADD, 4, B, 101, 7), (4, CANCEL, 2, A, 0, 0), (5, ADD, 5, A, 103, 9), (6, ADD, 6, B, 103, 1)))
    assert r["ofi"].tolist() == [0, 5, 7, 0, 0, 1] and r["state"].tolist() == [0, 0, 0, 3, 0, 1]


def test_the_present_engine_is_proven():
    """The C++ code may only change together with a proof that every stored result still comes out."""
    import json
    from quantlob.research.experiments import ENGINES, engine_version, equivalent
    known = json.loads(ENGINES.read_text())["identical"]
    assert engine_version() in known, "run: python -m quantlob prove"
    assert equivalent("9e9c92371ea6") and not equivalent("000000000000")
