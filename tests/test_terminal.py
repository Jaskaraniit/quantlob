"""What the terminal shows: packs, quote explanations, depth map, Hawkes counts, audit, verdict rules, and a server that cannot reach the test window."""
import base64
import copy
import gzip
import http.client
import json
import re
import shutil
import subprocess
import threading
from http.server import ThreadingHTTPServer

import numpy as np
import pytest
from conftest import ROOT
from quantlob import _core
from quantlob.config import base_config, latency, merge
from quantlob.data.dataset import ADD, ASK, CANCEL, SEC, TRADE, Dataset, Instrument
from quantlob.data.quality import audit
from quantlob.research import hawkes
from quantlob.research.lab import pareto
from quantlob.research.verdict import grade
from quantlob.sim import compile_tape, run
from quantlob.terminal import export, frames, pack, server
from quantlob.terminal.explain import explain
from test_tape import FEATURES, wild_market


# ------------------------------------------------------------------- data files
def test_pack_round_trip(tmp_path):
    rng = np.random.default_rng(1)
    src = dict(a=("u8", rng.integers(0, 255, 1001)), b=("i32", rng.integers(-2**31, 2**31, 777)), c=("f64", rng.normal(size=500)), d=("u16", np.zeros(0, int)), e=("f32", rng.normal(size=33)))
    pack.write_pack(tmp_path / "x.js", "x", src, note="hi")
    m = re.fullmatch(r'QL\.pack\("x",(.*),"([A-Za-z0-9+/=]+)"\);\n', (tmp_path / "x.js").read_text())
    head, body = json.loads(m[1]), gzip.decompress(base64.b64decode(m[2]))
    assert head["note"] == "hi" and head["bytes"] == len(body)
    for name, kind, n, at in head["arrays"]:
        t = np.dtype(pack.KINDS[kind])
        got = np.frombuffer(body, np.uint8, n * t.itemsize, at).reshape(t.itemsize, n).T.copy().view(t).reshape(-1)
        assert np.array_equal(got, src[name][1].astype(t))
    with pytest.raises(OverflowError, match="a: values"):
        pack.encode(dict(a=("u8", np.array([256]))))


def test_build_never_deletes_foreign_data(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/recording.csv").write_text("precious")
    with pytest.raises(FileExistsError, match="choose another folder"):
        export.build(tmp_path, only=["none"])
    assert (tmp_path / "data/recording.csv").read_text() == "precious"


def test_missing_market_data_leaves_the_terminal_alone(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/index.js").write_text("old")
    monkeypatch.setattr(export, "available", lambda n: False)
    with pytest.raises(FileNotFoundError, match="was not changed"):
        export.build(tmp_path)
    assert (tmp_path / "data/index.js").read_text() == "old"


def test_static_build_holds_only_an_excerpt_of_licensed_data(tmp_path, msft):
    if not (ROOT / "results/lobster_MSFT.json").exists():
        pytest.skip("no study")
    export.build(tmp_path, only=["lobster_MSFT"])
    files = sorted((tmp_path / "data/market/lobster_MSFT").glob("*.js"))
    assert len(files) == 1
    head = json.loads(re.match(r'QL\.pack\("market/lobster_MSFT/\d+",(\{.*?\}),"', files[0].read_text())[1])
    n = next(x[2] for x in head["arrays"] if x[0] == "kind")
    assert 0 < head["b"] - head["a"] <= 360 * SEC and n < 0.1 * len(msft)
    if shutil.which("node"):  # orders of ours that were resting before the excerpt begins must keep their exact place in the queue
        r = subprocess.run(["node", str(ROOT / "tests/market.test.js"), str(tmp_path)], capture_output=True, text=True)
        assert r.returncode == 0 and "FAIL" not in r.stdout, r.stdout


# ------------------------------------------------------------------- numbers on the screens
def test_thinned_monte_carlo_paths_keep_their_time_axis():
    """Regression: a 360-minute session was drawn as 180 minutes, because the position path is one minute shorter than the P&L path."""
    rng = np.random.default_rng(0)
    m = export.slim_lab(dict(monte_carlo=dict(n=60, minutes=360, paths=rng.normal(size=(60, 360)).tolist(), position=rng.normal(size=(60, 359)).tolist())))["monte_carlo"]
    n = m["paths"].shape[1]
    assert m["step"] == 2 and n == 180 and (n - 1) * m["step"] + 1 == 359 and m["paths_pct"].shape == (5, 180) and len(m["paths"]) == 40


@pytest.mark.parametrize("kind", range(4))
def test_quote_explanation_equals_the_engine(kind):
    ds = wild_market(40 + kind)
    extra = dict(flow_coef=0.1, vol_coef=0.2) if kind > 1 else {}
    cfg = merge(base_config(ds, latency=latency(1.0)), {"features": FEATURES, "strategy": dict(kind=kind, gamma=0.05, k=1.5, A=1.0, weights=dict(imb1=0.5, ofi_w1=0.3) if kind == 3 else {}, **extra)})
    r = run(ds, cfg, ds.t0 + 2 * SEC, ds.t1 - 5 * SEC)
    ts, x = _core.MarketTape(ds.events, FEATURES, 100).features()
    e = explain(r, ts, x)  # raises when a rebuilt term differs from what the engine recorded
    q = r.orders["aggressive"] == 0
    assert q.sum() > 30
    assert np.allclose((e["base"] + e["vol"] + e["flow"])[q], r.orders["half_spread"][q])
    r.config = merge(r.config, {"strategy": dict(gamma=0.5, base_half_spread=3.0)})
    with pytest.raises(AssertionError, match="differs from the engine"):
        explain(r, ts, x)


def test_depth_map_is_the_time_average_of_the_book():
    ds = wild_market(7, 1200)
    ev, tick = ds.events, 100
    t0, t1, cols, rows, px0 = ds.t0 + SEC, ds.t0 + 9 * SEC, 8, 30, 98500
    got = _core.depth_grid(ev, t0, t1, cols, px0, tick, rows)
    want = np.zeros((2, cols, rows))
    book, now = _core.OrderBook(), ds.t0
    for i in range(len(ev) + 1):
        nxt = int(ev["ts"][i]) if i < len(ev) else t1
        for c in range(cols):
            a, b = t0 + c * SEC, t0 + (c + 1) * SEC
            w = max(0, min(b, nxt) - max(a, now)) / SEC
            if w:
                for s, side in enumerate((1, -1)):
                    for p, q, _ in book.depth(side, 1000):
                        if 0 <= (p - px0) // tick < rows:
                            want[s, c, (p - px0) // tick] += w * q
        if i < len(ev):
            book.apply(ev[i:i + 1])
            now = nxt
    assert want.max() > 0 and np.allclose(got[:2], want, atol=1e-6)


def test_expected_hawkes_counts_integrate_the_intensity():
    rng = np.random.default_rng(3)
    t, (mu, a, b), n = np.sort(rng.uniform(0, 20, 60)), (0.7, 3.0, 9.0), 20
    grid = (np.arange(n * 20000) + 0.5) / 20000
    lam = mu + sum(a * np.exp(-b * (grid - x)) * (grid > x) for x in t)
    assert np.allclose(frames.expected_counts(t, n, mu, a, b), lam.reshape(n, -1).mean(1), atol=2e-3)


def test_cross_excitation_is_found_where_it_was_planted():
    """Buys (Poisson) trigger 0.8 cancels each; nothing else is linked."""
    rng, T = np.random.default_rng(5), 6000
    buys, sells, adds = (np.sort(rng.uniform(0, T, int(r * T))) for r in (0.5, 0.5, 1.0))
    kids = np.repeat(buys, rng.poisson(0.8, len(buys)))
    cancels = np.concatenate([kids + rng.exponential(1 / 10, len(kids)), rng.uniform(0, T, int(0.3 * T))])
    rows = [(int(x * SEC), 0, 100, 1, y, s, 0, 0) for v, y, s in ((buys, TRADE, ASK), (sells, TRADE, -ASK), (cancels, CANCEL, 1), (adds, ADD, 1)) for x in v]
    ev = np.array(sorted(rows), dtype=_core.event_dtype)
    r = hawkes.fit_cross(Dataset("h", ev, Instrument("H", 100, 1e4), 0, T * SEC, synthetic=True), (0, T * SEC // 2), (T * SEC // 2, T * SEC))
    G = np.array([x["branching"] for x in r["rows"]])
    assert abs(G[2, 0] - 0.8) < 0.1 and r["rows"][2]["gain_self"] > 0.1
    G[2, 0] = 0
    for g, x in zip(G, r["rows"]):  # elsewhere: no quick reaction, and nothing gained on unseen data (a very slow kernel only imitates the baseline)
        assert (x["beta"] < 1 or g.max() < 0.1) and (x["name"] == "cancel" or abs(x["gain_self"]) < 0.01)


def test_pareto_front():
    rng = np.random.default_rng(0)
    rows = [dict(pnl_net=x, max_drawdown=y, score=1.0) for x, y in rng.integers(0, 30, (200, 2))]
    pareto(rows)
    beaten = lambda r: any(o["pnl_net"] >= r["pnl_net"] and o["max_drawdown"] <= r["max_drawdown"] and (o["pnl_net"], o["max_drawdown"]) != (r["pnl_net"], r["max_drawdown"]) for o in rows)  # noqa: E731
    front = [r for r in rows if r["pareto"]]
    assert front and not any(beaten(r) for r in front)
    assert {(r["pnl_net"], r["max_drawdown"]) for r in front} == {(r["pnl_net"], r["max_drawdown"]) for r in rows if not beaten(r)}


def test_shrinks_and_fills_never_exceed_the_order():
    ds, seen = wild_market(12), 0
    for tilt in (0.0, 0.4):
        cfg = merge(base_config(ds, latency=latency(0.5)), {"features": FEATURES, "strategy": dict(kind=3, gamma=0.02, k=1.5, A=1.0, size_coef=tilt, weights=dict(imb1=0.3))})
        a, b = ds.t0 + 2 * SEC, ds.t1 - 5 * SEC
        for tape in (None, compile_tape(ds.events, cfg)):
            r = run(ds, cfg, a, b, events=ds.events, tape=tape)
            s = r.extra["shrinks"]
            off = np.bincount(s[:, 1], s[:, 2], len(r.orders)) if len(s) else np.zeros(len(r.orders))
            assert (off + r.orders["filled"] <= r.orders["qty"]).all()
            seen += len(s)
    assert seen > 10


# ------------------------------------------------------------------- audit
def test_audit_finds_planted_faults():
    clean = wild_market(2)
    base = {r["check"]: r["value"] for r in audit(clean)["rows"]}
    ev = clean.events.copy()
    i = np.flatnonzero(ev["type"] == ADD)[-40:]
    ev["price"][i[0]] += 37
    ev["qty"][i[1]] = -5
    ev["id"][i[2]] = ev["id"][i[3]] = 777_777_777
    bad = {r["check"]: (r["value"], r["status"]) for r in audit(Dataset("x", ev, clean.instrument, clean.t0, clean.t1, synthetic=True))["rows"]}
    assert bad["Off-grid prices"][0] == base["Off-grid prices"] + 1
    assert bad["Negative or zero sizes"][0] >= base["Negative or zero sizes"] + 1 and bad["Negative or zero sizes"][1] == "bad"
    assert bad["Duplicate order ids"][0] == base["Duplicate order ids"] + 1
    ev["ts"][i[4]] -= 5 * SEC
    with pytest.raises(ValueError, match="not sorted by time"):  # refused before anything can use it
        Dataset("x", ev, clean.instrument, clean.t0, clean.t1, synthetic=True)


# ------------------------------------------------------------------- verdict
def perfect() -> dict:
    """A study in which everything works, so that single faults can be planted."""
    m = dict(pnl_net=50.0, pnl_inventory=5.0, sharpe_session=5.0, sharpe_lo=3.0, sharpe_hi=7.0, maker_fills=500)
    h = [1, 1000]
    return dict(primary="signal", latency_ms=1.0, fee_schedule="base", walk_forward=dict(sharpe_session=2.0),
                real_orders=dict(n=1000, filled_before_order_ahead_by_queue=0, edge={"1s": dict(real=[0.1, 0.0, 0.2], virtual=[0.1, 0.0, 0.2])}),
                test=dict(families=dict(signal=dict(metrics=m)), markouts=dict(all=dict(n=500, horizons_ms=h, vs_price=dict(ticks=[0.2, 0.2], lo_ticks=[0.1, 0.1], hi_ticks=[0.3, 0.3]))),
                          queue=dict(rows=[dict(model=k, pnl_net=40.0) for k in ("fifo", "depletion", "probabilistic", "conservative", "naive")]),
                          latency=dict(rows=[dict(latency_ms=x, pnl_net=30.0) for x in (0.0, 1.0, 5.0, 50.0)]), fees=[dict(schedule="base", net=50.0), dict(schedule="dear", net=5.0)],
                          dsr=dict(dsr=0.99, trials=10), capacity=dict(rows=[dict(capital=c, pnl_net=p, sharpe_session=4.0, maker_fills=500) for c, p in ((1e3, 1.0), (1e4, 9.0), (1e5, 50.0))])))


def test_verdict_needs_every_check():
    g = grade(perfect())
    assert g["edge"] and g["headline"] == "ROBUST EDGE DETECTED" and g["confidence"] == "HIGH" and g["passed"] == g["total"] == 8
    faults = dict(queue=lambda d: d["test"]["queue"]["rows"][3].update(pnl_net=-1.0), latency=lambda d: d["test"]["latency"]["rows"][2].update(pnl_net=-1.0),
                  adverse=lambda d: d["test"]["markouts"]["all"]["vs_price"].update(lo_ticks=[-0.1, -0.1]), fees=lambda d: d["test"]["fees"][1].update(net=-1.0),
                  drift=lambda d: d["test"]["families"]["signal"]["metrics"].update(pnl_inventory=30.0),
                  oos=lambda d: d["test"]["families"]["signal"]["metrics"].update(sharpe_lo=-0.1), luck=lambda d: d["test"]["dsr"].update(dsr=0.9), sample=lambda d: d["test"]["families"]["signal"]["metrics"].update(maker_fills=60))
    for name, plant in faults.items():
        d = copy.deepcopy(perfect())
        plant(d)
        g = grade(d)
        assert not g["edge"] and g["headline"] == "NO ROBUST EDGE DETECTED" and g["confidence"] != "HIGH" and g["passed"] == 7, name


def test_stored_verdicts_follow_from_stored_results():
    for f in sorted((ROOT / "results").glob("*_*.json")):
        d = json.loads(f.read_text())
        if "test" not in d or "primary" not in d:
            continue
        g = grade(d)
        m = d["test"]["families"][d["primary"]]["metrics"]
        assert g["net"] == m["pnl_net"] and (not g["edge"] or m["sharpe_lo"] > 0)


# ------------------------------------------------------------------- server
@pytest.fixture(scope="module")
def port():
    from quantlob.terminal.server import Handler
    s = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_address[1]
    s.shutdown()


def ask(c, method, path, body=None, **head):
    c.request(method, path, body, head)
    r = c.getresponse()
    return r.status, r.read()


def test_server_refuses_and_stays_in_step(port):
    """All on one connection: a refused request must not leave bytes behind that spoil the next one."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    ok = lambda: ask(c, "GET", "/api/health")[0] == 200  # noqa: E731
    assert ask(c, "POST", "/api/nothing", "{}")[0] == 403 and ok()
    assert ask(c, "POST", "/api/simulate", "not json")[0] == 400 and ok()
    assert ask(c, "POST", "/api/simulate", "[1]")[0] == 400 and ok()
    assert ask(c, "POST", "/api/simulate", json.dumps(dict(dataset="../../etc")))[0] == 400 and ok()
    assert ask(c, "POST", "/api/simulate", "{}", Origin="http://evil.example")[0] == 403 and ok()
    assert ask(c, "GET", "/api/health", Host="evil.example")[0] == 403 and ok()
    for p in ("/../python/quantlob/sim.py", "/%2e%2e/Makefile", "/data/../../Makefile"):
        assert ask(c, "GET", p)[0] == 404 and ok()
    assert ask(c, "POST", "/api/simulate", "x" * 100_001)[0] == 413 and ok()


def test_server_does_not_work_for_closed_pages(port, monkeypatch):
    """Regression: requests of pages that were gone held up the page that was open."""
    import socket
    import time

    from quantlob.terminal import server
    asked = []
    monkeypatch.setattr(server, "view", lambda key: asked.append(key) or (_ for _ in ()).throw(FileNotFoundError("not here")))
    with server._work:  # the server is busy
        for name in ("closed", "open"):
            c = socket.create_connection(("127.0.0.1", port))
            c.sendall(f"GET /data/session/{name}.js HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
            if name == "closed":
                c.close()
        time.sleep(0.3)
    assert b"404" in c.recv(100)
    c.close()
    assert asked == ["open"]


def test_server_cannot_reach_the_test_window(port, msft):
    if not (ROOT / "results/lobster_MSFT.json").exists():
        pytest.skip("no study")
    ds, split, doc, ev = server.development("lobster_MSFT")
    assert split.validation[1] <= split.test[0] and ds.events["ts"][-1] < split.test[0] and ev["ts"][-1] < split.test[0]
    q = dict(dataset="lobster_MSFT", kind=0, base_half_spread=0.5, gamma=0.1, spread_mult=1, inv_penalty=1, signal_x=1, quote_qty=100, max_pos=1000, latency_ms=1, queue=0)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    code, body = ask(c, "POST", "/api/simulate", json.dumps(q | dict(t_start=split.test[0], t_end=split.test[1], window="test")))  # not a setting: ignored
    r = json.loads(body)
    assert code == 200 and r["window"] == "validation" and r["metrics"]["maker_fills"] > 0
    want = run(ds, merge(server.home("lobster_MSFT")[1].load(doc["test"]["experiments"]["fixed"])["config"], {"strategy.gamma": 0.1}), *split.validation).metrics["pnl_net"]
    assert abs(r["metrics"]["pnl_net"] - want) < 1e-9


# ------------------------------------------------------------------- stored studies
def test_a_rehearsal_cannot_replace_or_pose_as_a_study(tmp_path):
    """Regression: `study --dry-run` used to write to the file of the real study."""
    from quantlob.research.experiments import load_study
    from quantlob.research.study import destination
    assert destination(False) == ROOT / "results" and destination(True) == ROOT / "results/rehearsal" and destination(True, tmp_path) == tmp_path
    (tmp_path / "x.json").write_text('{"dry_run": true}')
    with pytest.raises(ValueError, match="rehearsal"):
        load_study(tmp_path / "x.json")
    for f in (ROOT / "results").glob("*_*.json"):
        assert load_study(f)["dry_run"] is False


def test_every_kind_of_experiment_reproduces():
    """Regression: the command line could not find demo experiments."""
    from quantlob.research.study import reproduce
    if not (ROOT / "demo/experiments/DEMO-2026-0006").exists():
        pytest.skip("no demo study")
    for i in ("DEMO-2026-0006", "DEMO-2026-0001"):  # test window, development window
        assert reproduce(i)["identical"], i
    with pytest.raises(KeyError, match="unknown experiment"):
        reproduce("MM-1999-0001")


@pytest.mark.skipif(not all((ROOT / f"results/lobster_{x}.json").exists() and (ROOT / f"data/normalized/lobster_{x}.npy").exists() for x in ("AMZN", "GOOG")), reason="needs two studied markets")
def test_server_memory_is_bounded(monkeypatch):
    """Large days need gigabytes, so only as many messages stay open as the limit allows, and finished pieces are limited in bytes."""
    server._views.clear()
    server._pieces.clear()
    a = server.view("lobster_AMZN")
    server.view("lobster_GOOG")
    assert list(server._views) == ["lobster_AMZN", "lobster_GOOG"]
    monkeypatch.setattr(server, "KEEP_EVENTS", len(a.events))
    server.view("lobster_AMZN")
    assert list(server._views) == ["lobster_AMZN"]  # the other one made room; the one asked for always stays
    one = server.piece("market", "lobster_AMZN", 3)
    assert server.piece("market", "lobster_AMZN", 3) is one
    monkeypatch.setattr(server, "KEEP_BYTES", len(one) + 1)
    server.piece("market", "lobster_AMZN", 4)
    assert list(server._pieces) == [("market", "lobster_AMZN", 4)]


@pytest.mark.skipif(not (ROOT / "data/normalized/lobster_AMZN.npy").exists() or not (ROOT / "results/lobster_AMZN.json").exists(), reason="needs a studied market")
def test_a_day_opens_before_its_quotes_are_explained():
    """The cards of a day need the runs, not the explanation of every quote. That is made when a screen asks for it, and is the same."""
    v = frames.View("lobster_AMZN")
    rid = v.ids()[v.doc["primary"]]
    rec, r, w = v.outcome(rid)
    assert w is None and rec["id"] == rid and len(r.orders)
    _, r2, w2 = v.result(rid)
    assert r2 is r and v.outcome(rid)[2] is w2
    big = frames.BIG
    try:
        frames.BIG = 1000  # the path of a large day, which gives memory back in between
        x = frames.View("lobster_AMZN")
        assert x.text("orders", rid, 5) == v.text("orders", rid, 5) and "tape" not in x.__dict__
    finally:
        frames.BIG = big
