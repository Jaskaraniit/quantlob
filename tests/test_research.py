"""Statistics and research discipline."""
import numpy as np
import pytest
from quantlob import _core
from quantlob.config import base_config, merge
from quantlob.metrics import sharpe_stats
from quantlob.research import hawkes
from quantlob.research.experiments import Registry
from quantlob.research.live import LiveJournal, LiveRecord, reliability
from quantlob.research.sweep import rank
from quantlob.research.validation import Split, TestLock, TestSetLocked, deflated_sharpe, rolling_windows
from quantlob.sim import run
from test_pnl import SEC, make_ds


def test_hawkes_gradient_and_recovery():
    t = _core.hawkes_simulate(0.5, 1.2, 2.0, 8000, 3)
    x = np.array([0.6, 1.0, 2.5])
    _, g = _core.hawkes_loglik(t, 8000, *x)
    for i in range(3):
        d = np.zeros(3)
        d[i] = 1e-5
        num = (_core.hawkes_loglik(t, 8000, *(x + d))[0] - _core.hawkes_loglik(t, 8000, *(x - d))[0]) / 2e-5
        assert g[i] == pytest.approx(num, rel=1e-4)
    f = hawkes.fit(t, 8000)
    assert f["mu"] == pytest.approx(0.5, rel=0.12) and f["branching"] == pytest.approx(0.6, rel=0.1) and f["beta"] == pytest.approx(2.0, rel=0.15)
    assert hawkes.evaluate(t, 8000, f | {"T": 8000})["ks_p"] > 0.01  # residuals are Exp(1) when the model is true


def test_hawkes_does_not_invent_excitation():
    t = np.sort(np.random.default_rng(0).uniform(0, 5000, 4000))
    f = hawkes.fit(t, 5000)
    assert f["p_value"] > 0.01 or f["branching"] < 0.1


def test_split_removes_test_data(synth):
    _, tape = synth(n=20000)
    ds = make_ds(tape)
    s = Split.by_fraction(ds.t0, ds.t1)
    d = s.development(ds)
    assert d.events["ts"].max() < s.test[0] and len(d) < len(ds)
    with pytest.raises(ValueError):
        Split((0, 10), (5, 20), (30, 40))


def test_lock_allows_one_configuration_once(tmp_path, synth):
    _, tape = synth(n=5000)
    ds = make_ds(tape)
    calls = []
    ev = lambda: calls.append(1) or {"net": 1.0}  # noqa: E731
    lock = TestLock(tmp_path / "l.json")
    assert lock.open(ds, {"a": 1}, (0, 100), ev) == {"net": 1.0}
    again = TestLock(tmp_path / "l.json")  # survives a restart
    assert again.open(ds, {"a": 1}, (0, 100), ev) == {"net": 1.0} and len(calls) == 1
    with pytest.raises(TestSetLocked):
        again.open(ds, {"a": 2}, (50, 150), ev)
    assert again.open(ds, {"a": 2}, (100, 200), ev) and len(calls) == 2  # new data is fine


def test_voided_results_stay_on_record(tmp_path, synth):
    _, tape = synth(n=5000)
    ds = make_ds(tape)
    lock = TestLock(tmp_path / "l.json")
    lock.open(ds, {"a": 1}, (0, 100), lambda: {"net": 9.0})
    assert lock.void(ds.name, "bug") == 1
    lock.open(ds, {"a": 2}, (0, 100), lambda: {"net": 1.0})
    e = TestLock(tmp_path / "l.json").openings(ds.sha, 0, 100)
    assert [x.get("void") for x in e] == ["bug", None] and e[0]["result"] == {"net": 9.0}
    with pytest.raises(TestSetLocked):
        lock.open(ds, {"a": 3}, (0, 100), lambda: {})


def test_rolling_windows_never_overlap_their_training():
    w = rolling_windows(0, 100 * SEC, 30, 7)
    assert len(w) == 10 and all(tr[1] <= te[0] for tr, te in w) and all(a[1][1] == b[1][0] for a, b in zip(w, w[1:]))


def test_ranking_ignores_runs_that_do_not_trade():
    keys = ("sharpe_session", "worst_fold_sharpe", "adverse_selection_ticks", "drawdown_per_unit", "net_per_unit_ticks", "inventory_ratio")
    good = dict.fromkeys(keys, 0.0) | dict(maker_fills=500, sharpe_session=1.0)
    bad = dict.fromkeys(keys, 0.0) | dict(maker_fills=500, sharpe_session=-1.0)
    idle = dict.fromkeys(keys, 0.0) | dict(maker_fills=1, sharpe_session=9.0)
    r = rank([idle, bad, good])
    assert r[0] is good and idle["score"] is None


def test_statistics_are_calibrated_under_the_null():
    """With zero true edge, about 5% of p-values fall below 5%, and the deflated Sharpe rejects a lucky winner."""
    rng = np.random.default_rng(1)
    p = [sharpe_stats(rng.standard_t(4, 120), seed=i)["p_value"] for i in range(300)]
    assert 0.01 < np.mean(np.array(p) < 0.05) < 0.11
    trials = rng.normal(size=(200, 120))
    sh = trials.mean(1) / trials.std(1, ddof=1) * np.sqrt(120)
    assert deflated_sharpe(trials[sh.argmax()], sh)["dsr"] < 0.95
    assert sharpe_stats(rng.normal(size=120), 0)["p_value"] > 0.05
    assert deflated_sharpe(rng.normal(0.8, 1, 120), sh)["dsr"] > 0.99


def test_reliability_and_journal(tmp_path):
    rng = np.random.default_rng(0)
    p = rng.uniform(0, 1, 20000)
    good, bad = reliability(p, rng.uniform(size=20000) < p), reliability(p, rng.uniform(size=20000) < p * 0.5)
    assert good["ece"] < 0.02 < 0.2 < bad["ece"] and good["skill"] > 0.25
    j = LiveJournal(tmp_path / "j.csv")
    j.write([LiveRecord("a", 1, 1, 10.0, 5, 0.7, 10, -0.1, 1, 0.5)])
    j.write([LiveRecord("b", 2, -1, 10.0, 5, 0.2, 10, -0.1, 1, 0.5)])
    d = j.read()
    assert d["order_id"].tolist() == ["a", "b"] and d["predicted_fill_prob"].tolist() == [0.7, 0.2]


def test_experiment_is_reproducible(tmp_path, synth):
    _, tape = synth(n=20000)
    ds = make_ds(tape)
    reg = Registry(tmp_path)
    r = run(ds, base_config(ds, queue=dict(kind=1)), ds.t0 + 10 * SEC, ds.t1 - 100 * SEC)
    a, b = reg.record(ds, r, "train"), reg.record(ds, r, "train")
    assert a.startswith("MM-") and a != b and reg.reproduce(a, ds)["identical"]
    assert len(reg.compare()) == 2


def test_unknown_options_are_errors(synth):
    _, tape = synth(n=3000)
    ds = make_ds(tape)
    with pytest.raises(KeyError, match="gama"):
        run(ds, merge(base_config(ds), {"strategy.gama": 1}), ds.t0, ds.t1)


@pytest.mark.parametrize("minutes", [1, 3, 9])
def test_short_windows_do_not_crash(synth, minutes):
    from quantlob.research.sweep import summarize
    _, tape = synth(n=30000)
    ds = make_ds(tape)
    a = ds.t0 + 10 * SEC
    m = summarize(run(ds, base_config(ds), a, a + minutes * 60 * SEC))
    assert np.isfinite(m["worst_fold_sharpe"])


@pytest.mark.parametrize("pnl,lo,threshold,words", [
    ([10, 6, 2, -2, -5], 0.2, 0.375, "falls to zero at about 0.38 ms"),
    ([10, 6, 2, -2, -5], -1.0, None, "within noise"),
    ([1, 1, 1, 1, -2], 0.2, None, "clock"),
    ([10, -6, 2, -2, -5], 0.2, None, "flips 3 times"),
    ([-1, -2, -3, -4, -5], -1.0, None, "no profit even at zero latency"),
])
def test_latency_threshold_needs_evidence(pnl, lo, threshold, words):
    from quantlob.research.analysis import latency_note
    t, note = latency_note([{"latency_ms": x, "pnl_net": y, "sharpe_lo": lo} for x, y in zip((0, 0.1, 0.25, 0.5, 1), pnl)])
    assert t == threshold and words in note


def test_report_sentences_match_the_numbers():
    from quantlob.research.report import gap_note, significance
    m = lambda lo, hi, n: significance(dict(sharpe_lo=lo, sharpe_hi=hi, maker_fills=n))  # noqa: E731
    assert m(0.8, 4.4, 500) == "this profit is statistically distinguishable from zero."
    assert m(-4.8, -1.2, 500) == "this loss is statistically distinguishable from zero."  # regression: used to say "is not"
    assert m(-1, 1, 500) == "this is not statistically distinguishable from zero." and "2 fills" in m(-2.7, -0.03, 2)
    gap, minute = [{"at_minute": 20, "seconds": 3.3}, {"at_minute": 76, "seconds": 2.8}], 60 * SEC
    assert "test window has no gap" in gap_note(gap, 1000, (1000 + 79 * minute, 1000 + 115 * minute))
    assert "1 of 2 gaps lie" in gap_note(gap, 1000, (1000 + 70 * minute, 1000 + 115 * minute))


def test_calibration_checks_hawkes_on_unseen_data(synth):
    """Regression: the out-of-sample check existed but was never called, so the dashboard showed n/a."""
    from quantlob.research.calibration import calibrate
    _, tape = synth(n=30000)
    ds = make_ds(tape)
    mid = ds.t0 + (ds.t1 - ds.t0) // 2
    cal = calibrate(ds, ds.t0, mid, (mid, ds.t1))
    assert all("gain_per_event" in p["out_of_sample"] or p["out_of_sample"]["n"] < 20 for p in cal["hawkes"].values())
    assert any("gain_per_event" in p["out_of_sample"] for p in cal["hawkes"].values())


def test_curve_ends_with_the_window(synth):
    """Regression: samples after trading ended drew a stale reservation price."""
    from quantlob.metrics import net_curve
    from quantlob.research.study import curve
    _, tape = synth(n=30000)
    ds = make_ds(tape)
    r = run(ds, base_config(ds), ds.t0 + 10 * SEC, ds.t0 + 130 * SEC)
    c = curve(r)
    assert c["t"][-1] < 120 / 60 + 0.1 and np.isnan(c["reservation"][-1])
    assert c["net"][-1] == pytest.approx(net_curve(r)[1][-1], abs=1e-4)
