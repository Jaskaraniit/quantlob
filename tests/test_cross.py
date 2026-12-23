"""The cross-market comparison: descriptive statistics by hand, every rule of the answer, no market left out, and stored numbers that come out again."""
import copy
import json

import numpy as np
import pytest
from conftest import ROOT
from quantlob import _core
from quantlob.data.dataset import ADD, EXECUTE, SEC, Instrument
from quantlob.data.markets import Universe
from quantlob.research import cross
from quantlob.research.baseline import baseline
from quantlob.research.fingerprint import adverse_map, trades_of
from quantlob.research.study import FAMILIES

INS = Instrument("X", 100, 1e4)


def events(rows):
    """rows: seconds, id, price, qty, type, side"""
    return np.array([(int(s * SEC), i, p, q, y, d, 0, 0) for s, i, p, q, y, d in rows], dtype=_core.event_dtype)


# ----------------------------------------------------- descriptive statistics
def test_one_aggressive_order_is_one_trade():
    ev = events([(1, 1, 10000, 5, ADD, 1), (1, 2, 10000, 7, ADD, 1), (1, 3, 9900, 9, ADD, 1), (2, 1, 10000, 5, EXECUTE, 1), (2, 2, 10000, 7, EXECUTE, 1), (3, 3, 9900, 4, EXECUTE, 1)])
    t = trades_of(ev, 0, 10 * SEC)
    assert t["qty"].tolist() == [12, 4] and t["buy"].tolist() == [False, False] and t["ts"].tolist() == [2 * SEC, 3 * SEC] and t["px"].tolist() == [10000, 9900]


def test_adverse_map_by_hand():
    """Sixty sellers hit the bid of a one-tick market; every time the bid is refilled one tick lower after 200 ms and back at the old price after 5 s."""
    rows, oid = [(0, 1, 10100, 1000, ADD, -1), (0, 2, 9900, 10**6, ADD, 1)], 10
    for k in range(60):
        t = 10 + 10 * k
        rows += [(t - 1, oid, 10000, 5, ADD, 1), (t, oid, 10000, 5, EXECUTE, 1)]
        oid += 1
    a = adverse_map(events(rows), INS, 0, 700 * SEC)
    assert a["n"] == 60 and a["effective_spread"] == pytest.approx(1.0)
    last = a["rows"][-1]  # the bid at 100.00 is gone, so the mid is half a tick lower: exactly what the resting order had earned
    assert last["mean"] == pytest.approx(0.5) and last["realized_spread"] == pytest.approx(0.0) and last["buy"] is None and last["sell"] == pytest.approx(0.5)


def test_baseline_settings_do_not_depend_on_profit():
    """The untuned settings are a function of measured units only."""
    cal = dict(price_step=2.0, alphas={"5.0": dict(weights=dict(imb1=0.3), r2=0.1)}, intensity=dict(A=1.0, k=1.0))
    try:
        b = baseline(cal)
    except KeyError as e:  # the signal strategy needs more of the calibration than this test provides
        pytest.fail(f"baseline reads {e} from the calibration")
    assert b["fixed"]["strategy"]["base_half_spread"] == 1.0 and b["inventory_aware"]["strategy"]["gamma"] == pytest.approx(0.15) and set(b) == set(FAMILIES)


# ----------------------------------------------------------------- the rules
def market(name, net=-1.0, half=0.5, adverse=-0.8, fills=200, seed=0):
    base = lambda f: dict(net_bps=net, net_bps_lo=net - half, net_bps_hi=net + half, maker_fills=fills, adverse_selection_ticks=adverse * (0.7 if f == "signal" else 1), realized_half_spread_ticks=0.4 + adverse, half_spread_captured_ticks=0.4,  # noqa: E731
                          pnl_net=net, inventory_std=1.0 if f == "inventory_aware" else 2.0, fill_rate=0.1, sharpe_lo=net - half, sharpe_hi=net + half, value=1.0)
    rng = np.random.default_rng(seed)
    pr = dict(spread_ticks=1.0 + rng.random(), spread_bps=2.0, depth_touch_usd=1e5 * (1 + rng.random()), vol_1m_bps=5.0 + rng.random(), trades_per_min=20.0 + rng.random(), cancel_add=0.9, ofi_r2=0.5, price=50.0 + rng.random())
    return dict(name=name, print=pr, adverse=dict(rows=[dict(realized_spread=-0.1)]), queue_value=[dict(net_ticks=0.2, n=50), dict(net_ticks=-0.3, n=50)],
                baseline={f: dict(base=base(f), latency=[dict(x=x, net_bps=net - x / 500, pnl_net=net - x / 500, maker_fills=fills) for x in (0, 50, 250)],
                                  queue=[dict(x="fifo", net_bps=net, pnl_net=net, maker_fills=fills), dict(x="naive", net_bps=net + 3, pnl_net=net + 3, maker_fills=fills)]) for f in FAMILIES},
                calibrated=dict(test={f: base(f) for f in FAMILIES}))


def verdict(ms):
    b, het = cross.behaviors(ms), {f: cross.heterogeneity(ms, f) for f in FAMILIES}
    return cross.answer(b, het, cross.agreement(ms), cross.edge_count(ms), len(ms)), b, het


def test_alike_markets_give_the_general_answer():
    a, b, het = verdict([market(f"m{i}", seed=i) for i in range(12)])
    assert a["headline"] == "IT GENERALIZES" and {x["grade"] for x in b} == {"GENERAL"} and het["fixed"]["i2"] == 0


def test_same_mechanics_but_other_results():
    a, _, het = verdict([market(f"m{i}", net=-1.0 - 5 * i, seed=i) for i in range(12)])
    assert a["mechanics"] and not a["results"] and a["headline"] == "THE MECHANICS GENERALIZE, THE RESULTS DO NOT" and het["fixed"]["i2"] > 0.9


def test_unlike_markets_give_the_specific_answer():
    ms = [market(f"m{i}", net=(-8.0 if i % 2 else 6.0), adverse=(-0.8 if i % 2 else 0.6), seed=i) for i in range(12)]
    a, b, _ = verdict(ms)
    g = {x["key"]: x["grade"] for x in b}
    assert a["headline"] == "IT IS SPECIFIC TO EACH MARKET" and g["adverse"] == g["loses"] == "MARKET-SPECIFIC"


def test_too_few_fills_are_unknown_and_not_a_no():
    ms = [market(f"m{i}", fills=200 if i < 3 else 5, seed=i) for i in range(12)]
    a, b, _ = verdict(ms)
    x = next(x for x in b if x["key"] == "adverse")
    assert x["known"] == 3 and x["grade"] == "UNKNOWN" and x["per"]["m5"] is None and a["headline"] == "NOT ENOUGH MARKETS TO TELL"
    e = cross.edge_count(ms)["fixed"]["test"]
    assert e == dict(above=0, below=3, zero=0, few=9)  # losers are counted, and so is everything that proves nothing


def test_statistics_against_known_values():
    assert cross.wilson(8, 10) == pytest.approx((0.4901, 0.9433), abs=1e-3)
    assert cross.bh([0.01, 0.02, 0.03, 0.5], 0.05) == [True, True, True, False] and cross.bh([0.04, 0.9], 0.05) == [False, False]
    ms = [market(f"m{i}", seed=i) for i in range(5)]
    for m in ms:
        for r, f in enumerate(FAMILIES):
            m["baseline"][f]["base"]["net_bps"] = -float(r)
    assert cross.agreement(ms)["w"] == pytest.approx(1.0) and cross.agreement(ms)["mean_rank"][FAMILIES[0]] == 1
    ms[0]["baseline"][FAMILIES[0]]["base"]["net_bps"] = -9.0
    assert cross.agreement(ms)["w"] < 1


def test_a_driver_is_found_only_where_one_exists():
    ms = [market(f"m{i}", net=-float(i), seed=i) for i in range(16)]
    for i, m in enumerate(ms):
        m["print"]["vol_1m_bps"] = 5.0 + i  # volatility orders the markets exactly by loss; nothing else does
    d = {(x["driver"], x["outcome"]): x for x in cross.drivers(ms, "fixed")}
    assert d["vol_1m_bps", "net_bps"]["rho"] == pytest.approx(-1) and d["vol_1m_bps", "net_bps"]["survives"]
    assert not d["trades_per_min", "net_bps"]["survives"]
    assert d["cancel_add", "net_bps"]["rho"] is None and "survives" not in d["cancel_add", "net_bps"]  # the same on every market: says nothing. Regression: used to come out with p = 0


# --------------------------------------------------------- what is stored
def stored():
    f = ROOT / "results/cross/summary.json"
    if not f.exists():
        pytest.skip("no cross-market study")
    s = json.loads(f.read_text())
    return s, {n: json.loads((ROOT / f"results/cross/{n}.json").read_text()) for n in s["names"]}


def test_no_market_is_left_out():
    """Every finished study of a real market is in the comparison, the losing ones too, and the demo market is not."""
    s, _ = stored()
    u = Universe()
    every = {m.study_name(x) for m in u.markets for x in m.sources if x != "demo" and (ROOT / f"results/{m.study_name(x)}.json").exists()}
    assert set(s["names"]) == every and not any(n.startswith("demo") for n in s["names"])


def test_the_stored_answer_follows_from_the_stored_markets():
    s, ms = stored()
    again = json.loads(json.dumps(cross.clean(cross.assemble([ms[n] for n in s["names"]]))))
    for k in ("behaviors", "heterogeneity", "agreement", "edges", "answer", "liquidity"):
        assert again[k] == s[k], k


def test_calibrated_results_are_those_of_the_studies():
    s, ms = stored()
    for n, m in ms.items():
        doc = json.loads((ROOT / f"results/{n}.json").read_text())
        for f, x in m["calibrated"]["test"].items():
            assert x["pnl_net"] == doc["test"]["families"][f]["metrics"]["pnl_net"], (n, f)
        assert m["window"] == list(doc["split"]["validation"]) and m["window"][1] <= doc["split"]["test"][0], n  # what-if runs never touch the test
        fees = {x["x"]: x["pnl_net"] for x in m["baseline"]["fixed"]["fees"]}
        b = m["baseline"]["fixed"]["base"]
        assert fees[0.0] == pytest.approx(b["pnl_net"] - b["pnl_fees"], abs=1e-6), n


def test_one_market_of_the_comparison_comes_out_again():
    s, ms = stored()
    n = next((x for x in ("lobster_INTC", *s["names"]) if x in ms), None)
    from quantlob.data.adapters import available
    if not available(n):
        pytest.skip("market data not installed")
    again = json.loads(json.dumps(cross.market_study(n, log=lambda *a, **k: None)))
    want = copy.deepcopy(ms[n])
    assert again["baseline"] == want["baseline"] and again["print"] == want["print"] and again["adverse"] == want["adverse"] and again["queue"] == want["queue"]


def test_the_written_results_name_every_market_and_every_loss(tmp_path):
    s, ms = stored()
    if not (ROOT / "results/catalog.json").exists():
        pytest.skip("no catalog")
    from quantlob.data.adapters import available
    from quantlob.research.summary import write_summary
    if not all(available(n) for n in ms):
        pytest.skip("market data not installed")
    text = open(write_summary(tmp_path / "RESULTS.md")).read()
    assert s["answer"]["headline"].lower()[1:] in text and "nan" not in text.lower().split() and "None" not in text
    head = text[text.index("## Is there an edge?"):text.index("### All four strategies")]
    for n in ms:
        m = (d := json.loads((ROOT / f"results/{n}.json").read_text()))["test"]["families"][d["primary"]]["metrics"]
        assert f"{m['pnl_net']:+,.2f}" in head, n  # the result of the chosen strategy, whatever its sign
