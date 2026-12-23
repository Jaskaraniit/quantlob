"""Alerts, health of the feed, the deployment record, the judgment of the models, the session manager, and the fast windows of a day."""
import json

import numpy as np
import pytest
from live_fixture import MS, SEC, Player, account, settings

from quantlob import _core
from quantlob.data.dataset import EVENT_DTYPE, Cut
from quantlob.live.alerts import CRITICAL, RULES, Alerts
from quantlob.live.deploy import MAY_DIFFER, Modified, deployment, differences, paper_hash
from quantlob.live.monitor import HEALTH
from quantlob.live.sessions import Session, aggressive_orders, compare, discard, discarded, restore, sessions
from quantlob.published import study_file
from quantlob.research import modelcheck


# ----------------------------------------------------------------- alerts
def test_an_alert_is_one_episode():
    a = Alerts()
    assert a.set(0, "spread", True, "wide", 9, 5) is None, "two seconds have to pass first"
    x = a.set(2 * SEC, "spread", True, "wide", 9, 5, "ticks")
    assert x and x.title == "Abnormal spread" and x.value == 9 and x.threshold == 5 and x.until == 0 and x.action == RULES["spread"].action
    assert a.set(3 * SEC, "spread", True, "wider", 12, 5) is None and x.value == 12 and x.cause == "wider", "the worst value stays"
    a.set(4 * SEC, "spread", True, "less", 6, 5)
    assert x.value == 12
    a.set(5 * SEC, "spread", False)
    assert x.until == 5 * SEC and not a.open
    a.set(20 * SEC, "spread", True, "again", 8, 5)
    a.set(23 * SEC, "spread", True, "again", 8, 5)
    assert len(a.log) == 1 and x.times == 2 and x.until == 0, "soon after, it is the same episode"
    a.set(24 * SEC, "spread", False)
    a.set(500 * SEC, "spread", True, "new", 8, 5)
    assert a.set(503 * SEC, "spread", True, "new", 8, 5) and len(a.log) == 2


def test_a_condition_that_flickers_gives_no_alert():
    a = Alerts()
    for i in range(200):
        a.set(i * SEC, "volatility", i % 2 == 0, "", 1, 0)
    assert not a.log


def test_every_rule_says_what_is_done():
    assert all(r.action and r.title and r.severity in ("INFO", "WARNING", "CRITICAL") for r in RULES.values())
    assert set(RULES) >= {"stale", "resync", "disconnect", "spread", "volatility", "inventory", "loss", "latency", "queue", "halt", "model"}


def rules(m):
    return [a.rule for a in m.monitor.alerts.log]


def test_lost_line_silence_and_gap_raise_alerts_with_their_cause():
    p = Player("bitstamp", ("BTCUSD",))
    p.run(until=20)
    m = p.one
    assert not rules(m), "a clean feed is silent"
    p.wait(8)
    s = next(a for a in m.monitor.alerts.log if a.rule == "stale")
    assert s.severity == CRITICAL and s.value > s.threshold == m.stale_s and "message" in s.cause and s.until == 0
    p.feed("close", "line cut")
    p.a.waiting()
    from quantlob.live.venues import Message
    m.handle([Message("close", "BTCUSD", p.clock.t, text="line cut")])
    p.wait(1)
    d = next(a for a in m.monitor.alerts.log if a.rule == "disconnect")
    assert "line cut" in d.cause and d.severity == CRITICAL and "No strategy was running" in d.action
    m.handle([Message("open", "BTCUSD", p.clock.t)])
    p.wait(3)
    assert d.until and "resync" in rules(m), "connected again, but without a book"


@pytest.mark.parametrize("limits, rule", [(dict(max_inventory=1, max_loss=0.5), "halt"), (dict(max_inventory=1, max_loss=0), "inventory")])
def test_limits_and_halts_raise_alerts(limits, rule):
    p = Player("bitstamp", ("BTCUSD",))
    p.at(10, lambda p: account(p.one, "inventory_aware", spread_mult=0.05, limits=limits))
    m = p.run(until=70).one
    p.wait(1)
    a = next(a for a in m.monitor.alerts.log if a.rule == rule)
    assert a.value >= a.threshold > 0 and "inventory_aware" in a.cause and a.action
    if rule == "halt":
        assert m.accounts["inventory_aware"].status == "HALTED" and a.severity == CRITICAL and "loss limit" in a.cause, "noticed without anybody looking at the page"


def test_health_is_one_row_per_second_and_adds_up():
    p = Player("bitstamp", ("BTCUSD",))
    m = p.run(until=40).one
    h = np.array([[np.nan if v is None else v for v in r] for r in m.monitor.rows])
    c = {k: i for i, k in enumerate(HEALTH)}
    assert (np.diff(h[:, c["at"]]) >= 0.9).all() and len(h) >= 37
    seen = h[:, c["messages"]].sum() + (m.monitor.messages - m.monitor.before["messages"])
    assert seen == m.monitor.messages and h[:, c["events"]].sum() <= m.count
    assert (h[5:, c["connected"]] == 1).all() and (h[8:, c["synced"]] == 1).all() and not h[:, c["gaps"]].any()
    assert m.monitor.since(m.monitor.n) == [] and len(m.monitor.since(m.monitor.n - 3)) == 3


def test_watching_changes_nothing_on_the_tape():
    """Alerts, health and model checks only look. Two runs, one without any of it, give the same tape and the same paper account."""
    from quantlob.regression import digest
    out = []
    for quiet in (False, True):
        p = Player("bitstamp", ("BTCUSD",))
        if quiet:
            p.one.monitor.check = lambda t: None
        p.at(10, lambda p: account(p.one, "fixed"))
        m = p.run(until=45).one
        out.append((digest(m.tape.view), digest(m.accounts["fixed"].result().orders), digest(m.accounts["fixed"].result().equity)))
    assert out[0] == out[1]


def test_drawdown_and_pace():
    p = Player("bitstamp", ("BTCUSD",))
    p.at(10, lambda p: account(p.one, "fixed", spread_mult=0.05))
    m = p.run(until=60).one
    v, pace = m.accounts["fixed"].view(m.ins.tick), m.monitor.pace("fixed")
    assert v["drawdown"] >= 0 and v["peak"] - v["net"] == pytest.approx(v["drawdown"]) and set(v["limits"]) == {"inventory", "notional", "open", "loss", "order", "quotes_s", "msgs_s"}
    assert pace["messages_60s"] >= pace["orders_60s"] > 0 and pace["busiest_s"] >= pace["messages_60s"]


# ------------------------------------------------------------- deployment
def test_deployment_refuses_a_parameter_nobody_validated():
    a = dict(tick=1, seed=1, latency=dict(feed_ns=1), risk=dict(max_pos=5), strategy=dict(gamma=0.1, quote_qty=100), queue=dict(kind=0, phi=0.2), t_start=0)
    b = json.loads(json.dumps(a)) | dict(t_start=99, controls=[1])
    assert differences(a, b) == [] and paper_hash(a) == paper_hash(b), "the time of the session is no part of the configuration"
    b["latency"]["feed_ns"], b["risk"]["max_pos"] = 7, 1
    assert {d["path"] for d in differences(a, b)} == {"latency.feed_ns", "risk.max_pos"} and all(d["why"] for d in differences(a, b)) and paper_hash(a) != paper_hash(b)
    b["strategy"]["gamma"] = 0.2
    bad = [d for d in differences(a, b) if d["why"] is None]
    assert [(d["path"], d["research"], d["paper"]) for d in bad] == [("strategy.gamma", 0.1, 0.2)]
    assert not any(k.startswith(("strategy.gamma", "strategy.k", "strategy.weights", "features", "fill_coef", "queue.phi")) for k in MAY_DIFFER)


def test_a_study_strategy_is_deployed_as_it_was_frozen():
    from quantlob.data.dataset import Instrument
    from quantlob.live.hub import study_settings
    from quantlob.live.paper import make_config, split_latency
    from quantlob.live.venues import BitstampAdapter
    i = BitstampAdapter.instrument("BTCUSD")
    ins = Instrument(i.symbol, i.tick, i.price_scale, i.qty_scale, 1, i.quote, "coins")
    s = study_settings("bitstamp", "BTCUSD")
    for f, c in s["families"].items():
        cfg = make_config(ins, f, c, mid=90_000, latency=split_latency(0.4, 0.1, 0.4, 0.1))
        d = deployment("bitstamp", "BTCUSD", f, cfg)
        assert d["study"] == "bitstamp_btcusd" and d["engine_proven"] and all(x["why"] for x in d["differences"]) and d["expected"]["results"]["pnl_net"] is not None
        for k, v in d["research_config"]["strategy"].items():
            assert k == "quote_qty" or cfg["strategy"][k] == v, k
        cfg["strategy"]["gamma"] = cfg["strategy"].get("gamma", 0.05) * 2 + 1
        with pytest.raises(Modified, match="gamma"):
            deployment("bitstamp", "BTCUSD", f, cfg)


# --------------------------------------------------------------- the models
def test_score_by_hand():
    p, r = np.array([1.0, 2.0, 3.0] * 20), np.array([1.5, 1.5, 3.0] * 20)
    s = modelcheck.score(p, r, np.arange(60) * 10 * SEC, 0)
    e = p - r
    assert s["n"] == 60 and s["bias"] == pytest.approx(e.mean()) and s["rmse"] == pytest.approx(np.sqrt((e**2).mean())) and s["skill"] == pytest.approx(1 - (e**2).mean() / r.var())
    assert s["bias_lo"] <= s["bias"] <= s["bias_hi"] and sum(x["n"] for x in s["rows"]) == 60
    assert not modelcheck.score(p[:20], r[:20], np.arange(20), 0)["enough"], "too few cases give no verdict"


def test_calibration_of_a_true_and_a_false_probability():
    rng = np.random.default_rng(0)
    p = rng.uniform(0, 1, 6000)
    hit, ts = (rng.uniform(0, 1, 6000) < p).astype(float), np.arange(6000) * SEC
    good, bad = modelcheck.probability(p, hit, ts, 0), modelcheck.probability(np.clip(p + 0.2, 0, 1), hit, ts, 0)
    assert good["ece"] < 0.03 and good["bias_lo"] < 0 < good["bias_hi"] and good["brier"] < good["brier_of_the_average"]
    assert bad["ece"] > 0.12 and bad["bias_lo"] > 0 and bad["brier"] > good["brier"]
    assert good["brier"] == pytest.approx(((p - hit) ** 2).mean())


def test_models_are_judged_on_time_they_never_saw():
    f = modelcheck.OUT
    if not f.exists():
        pytest.skip("results/validation.json is made by: python -m quantlob validate")
    M = json.loads(f.read_text())["markets"]
    assert len(M) >= 20
    for n, x in M.items():
        doc = json.loads(study_file(n).read_text())
        assert x["fitted_on"][1] <= x["window"][0] and x["window"] == doc["split"]["validation"] and x["window"][1] <= doc["split"]["test"][0], n
        assert x["expected"]["window"] == doc["split"]["train"]
        q = x["fill"]["queue_model"]["fifo"]
        assert q["agrees"] == 1 and q["share"] == pytest.approx(x["metrics"]["fill"]["observed"])
        assert [r["ms"] for r in x["markout"]["passive"]["all"]] == [1, 5, 10, 50, 100, 500, 1000]
        for r in x["markout"]["passive"]["all"]:
            if r["error"] is not None:
                assert r["error"] == pytest.approx(r["expected"] - r["observed"], abs=1e-9)


def test_sizes_per_price_give_no_verdict_on_fills():
    p = Player("binance", ("BTCUSDT",))
    m = p.run().one
    ev = m.tape.view.copy()
    x = modelcheck.check(ev, m.instrument, int(ev["ts"][0]) + 5 * SEC, int(ev["ts"][-1]) - 12 * SEC, dict(intensity=dict(median_spread=10.0)), orders=False)
    assert "fill" not in x and "markout" not in x and "spread" in x["metrics"] and not x["orders_visible"]


# ---------------------------------------------------------- session manager
@pytest.fixture(scope="module")
def recorded(tmp_path_factory):
    home = tmp_path_factory.mktemp("live")
    p = Player("bitstamp", ("BTCUSD",), home=home)
    p.at(8, lambda p: p.one.record(True))
    p.at(12, lambda p: account(p.one, "fixed", spread_mult=0.05))
    p.run(until=50)
    return home, p.one.record(False)["id"]


def test_sessions_say_everything_a_manager_needs(recorded):
    home, sid = recorded
    s = sessions(home)[0]
    assert s["id"] == sid and s["status"] == "complete" and len(s["tape_sha"]) == 16 and len(s["raw_sha"]) == 16 and s["code_hash"] and s["engine"]
    p = s["papers"][0]
    run = Session(sid, home).paper_run(0)
    assert p["orders"] == len(run.orders) and p["fills"] == len(run.fills) and p["net"] == pytest.approx(run.metrics["pnl_net"]) and p["config_hash"] == paper_hash(Session(sid, home).papers[0]["config"])


def test_first_difference_is_named(recorded, tmp_path):
    import shutil
    home, sid = recorded
    good = compare(Session(sid, home))
    assert good["verdict"].startswith("REPLAY REPRODUCES") and all(r["first"] is None for r in good["rows"]) and {"Book state, ten levels a side", "Spread", "Mid price", "Order flow imbalance (OFI)", "Trades", "Paper orders", "Paper fills", "Paper P&L"} <= {r["metric"] for r in good["rows"]}
    shutil.copytree(home / sid, tmp_path / sid)
    f = tmp_path / sid / "samples.npz"
    x = dict(np.load(f))
    x["sz"] = x["sz"].copy()
    x["sz"][5, 12] += 1
    np.savez(f, **x)
    r = {r["metric"]: r for r in compare(Session(sid, tmp_path))["rows"]}["Book state, ten levels a side"]
    assert r["status"] == "bad" and r["different"] == 1 and r["first"]["ts"] == x["at"][5] and r["first"]["field"] == "size of ask level 3" and r["first"]["live"] == r["first"]["replay"] + 1
    f = tmp_path / sid / "paper.npz"
    x = dict(np.load(f))
    x["0_orders"] = x["0_orders"].copy()
    x["0_orders"]["price"][3] += 1
    np.savez(f, **x)
    r = {r["metric"]: r for r in compare(Session(sid, tmp_path))["rows"]}["Paper orders"]
    assert r["first"]["row"] == 3 and r["first"]["field"] == "price" and r["first"]["account"] == "fixed"


def test_a_buy_and_a_sell_in_one_millisecond_are_two_orders():
    """Happened on 23 December 2026 on Binance.US. Live, two orders were counted; the comparison counted one and called the replay different."""
    ts, side = np.array([5, 5, 5, 9]) * MS, np.array([1, 1, -1, 1])
    assert aggressive_orders(np.zeros(4, int), ts, side, 2).tolist() == [3, 0]


def test_nothing_is_deleted_by_accident(recorded, tmp_path):
    import shutil
    home, sid = recorded
    shutil.copytree(home / sid, tmp_path / sid)
    before = {f.name: f.read_bytes() for f in (tmp_path / sid).iterdir()}
    for wrong in ("", "yes", sid[:-1]):
        with pytest.raises(ValueError, match="type the name"):
            discard(sid, wrong, tmp_path)
    for name in ("../x", "..", "nothing", "itch_MSFT", ".trash"):
        with pytest.raises(FileNotFoundError):
            discard(name, name, tmp_path)
    (tmp_path / "link").symlink_to(home / sid)
    with pytest.raises(ValueError, match="not a recording"):
        discard("link", "link", tmp_path)
    (tmp_path / "link").unlink()
    x = discard(sid, sid, tmp_path)
    assert not (tmp_path / sid).exists() and not [s for s in sessions(tmp_path) if s["id"] == sid]
    d = discarded(tmp_path)
    assert d[0]["id"] == sid and x["kept_as"].endswith(d[0]["name"])
    with pytest.raises(FileNotFoundError):
        restore("../../etc", tmp_path)
    assert restore(d[0]["name"], tmp_path) == dict(id=sid) and {f.name: f.read_bytes() for f in (tmp_path / sid).iterdir()} == before


# ------------------------------------------------------------- fast windows
def tape(n=60_000, seed=3):
    rng = np.random.default_rng(seed)
    ev = np.zeros(n, EVENT_DTYPE)
    ev["ts"] = np.cumsum(rng.integers(0, 3 * MS, n)) + SEC
    live, side = [], {}
    for i in range(n):
        if len(live) < 50 or rng.random() < 0.52:
            s = int(rng.choice((1, -1)))
            ev[i]["id"], ev[i]["type"], ev[i]["side"], ev[i]["price"], ev[i]["qty"] = i + 1, 1, s, 10_000 - s * (1 + int(rng.integers(0, 40))), 1 + int(rng.integers(0, 500))
            live.append(i + 1)
            side[i + 1] = (s, ev[i]["price"], ev[i]["qty"])
        else:
            o = live.pop(int(rng.integers(0, len(live))))
            ev[i]["id"], ev[i]["type"], (ev[i]["side"], ev[i]["price"], ev[i]["qty"]) = o, 2, side.pop(o)
    return ev


@pytest.mark.parametrize("every", [1, 777, 10_000, 10**9])
def test_a_window_cut_from_the_index_is_the_same_window(every):
    ev = tape()
    x = _core.EventIndex(ev, every if every > 1 else 5000)
    for a in (0, int(ev["ts"][0]), int(ev["ts"][1234]), int(ev["ts"][1234]) + 1, int(ev["ts"][30_001]), int(ev["ts"][-1]), int(ev["ts"][-1]) + 9):
        for w in (0, 1, 2 * SEC, 10**15):
            assert x.slice(a, a + w).tobytes() == _core.slice_events(ev, a, a + w).tobytes(), (a, w)
        assert x.before(a) == np.searchsorted(ev["ts"], a)


def test_notes_on_the_way_change_no_result():
    """The engine can write down features and resting orders while it runs. The run itself stays bit for bit the same."""
    from quantlob.data.dataset import Instrument
    from quantlob.config import base_config
    from quantlob.sim import run
    ev = tape(40_000)
    ds = Cut(ev, Instrument("T", 1, 100, 1.0, 1, "USD", "shares"))
    t0, t1 = int(ev["ts"][3000]), int(ev["ts"][-3000])
    c = base_config(ds, seed=1)
    c["strategy"] |= dict(kind=3, quote_qty=100, gamma=0.1, k=0.5, A=1.0, weights=dict(imb1=3.0, micro_dev=2.0))
    marks = [t0 + i * SEC for i in range(8)]
    a, b = run(ds, c, t0, t1, volume=1, events=ev), run(ds, c | dict(keep_features=True, marks=marks), t0, t1, volume=1, events=ev)
    assert len(a.orders) > 100 and a.orders.tobytes() == b.orders.tobytes() and a.fills.tobytes() == b.fills.tobytes() and a.equity.tobytes() == b.equity.tobytes() and a.config == b.config
    ts, x = _core.MarketTape(ev, c.get("features", {}), 1).features()
    assert np.array_equal(b.extra["order_features"], x[np.searchsorted(ts, b.orders["ts_decision"])], equal_nan=True)
    for k, t in enumerate(marks):
        s = _core.ReplaySession(ev, a.config)
        s.go(int(np.searchsorted(ev["ts"], t)))
        assert [(o[5], o[3]) for o in s.state(1)["ours"]] == [(i, q) for j, i, q in b.extra.get("at_marks", ()) if j == k]


_ = settings
