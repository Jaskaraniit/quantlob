"""What the research may not do: hide a result, look twice at a test, mix demo and real, treat markets differently, or change the past."""
import hashlib
import json

import pytest
from conftest import ROOT
from quantlob.data.markets import Universe
from quantlob.research.experiments import Registry
from quantlob.research.study import FAMILIES

REG = Registry()
RUNS = {i: REG.load(i) for i in REG.ids()}
STUDIES = {f.stem: json.loads(f.read_text()) for f in sorted((ROOT / "results").glob("*_*.json")) or sorted((ROOT / "results/published").glob("*_*.json"))}  # a fresh clone has the published edition
STUDIES = {k: d for k, d in STUDIES.items() if "test" in d and "primary" in d}


def test_the_golden_record_is_the_one_of_version_1():
    """Written before the optimizations of version 2 and never touched since."""
    assert hashlib.sha256((ROOT / "tests/golden.json").read_bytes()).hexdigest() == "bf521bbc0ad44a35a37259a236ab779f798f8492dde7c202105abd7cb35bf002"


def test_experiments_are_numbered_without_a_hole():
    """A run that went badly cannot be left out without leaving a gap."""
    n = sorted(int(i.rsplit("-", 1)[1]) for i in RUNS)
    assert n == list(range(1, len(n) + 1))
    assert all(e["void"].strip() for e in RUNS.values() if e.get("void"))  # withdrawn runs stay, with the reason


def test_every_locked_run_is_in_the_ledger_and_every_opening_in_a_study():
    ledger = json.loads((ROOT / "experiments/test_lock.json").read_text())
    ids = {i for e in ledger for i in [*e["result"]["experiments"].values(), *(x["experiment"] for x in e["result"].get("baseline", {}).values())]}
    assert {i for i, e in RUNS.items() if e["role"] == "test"} <= ids
    for k, d in STUDIES.items():
        mine = [e for e in ledger if e["dataset"] == k and e["t0"] == d["split"]["test"][0]]
        assert len([e for e in mine if not e.get("void")]) == 1, k  # one valid look per test
        assert len(d["test_openings"]) == len(mine), k  # and the study says how often it was looked at


def test_every_study_tests_the_configuration_it_froze():
    for k, d in STUDIES.items():
        t = d["test"]["experiments"]
        assert set(FAMILIES) <= set(t), k  # all four strategies are tested and shown, not only the best one
        for f in FAMILIES:
            e = RUNS[t[f]]
            assert e["role"] == "test" and e["strategy"] == f and e["results"]["pnl_net"] == d["test"]["families"][f]["metrics"]["pnl_net"], (k, f)
        assert RUNS[t[d["primary"]]]["primary"] and d["split"]["train"][1] <= d["split"]["validation"][0] <= d["split"]["validation"][1] <= d["split"]["test"][0], k


def test_all_stocks_pay_the_same_assumed_fees_at_the_same_latency():
    """No market gets a kinder schedule."""
    stocks = [d for d in STUDIES.values() if d["day_clock"]]
    assert len({json.dumps(d["base"]["fees"], sort_keys=True) for d in stocks}) == 1 and {d["latency_ms"] for d in STUDIES.values()} == {1.0}
    assert len({json.dumps(d["base"]["impact"], sort_keys=True).split("signal")[0] for d in stocks}) == 1


def test_no_demo_run_poses_as_a_real_one():
    assert not [i for i, e in RUNS.items() if e["dataset"]["synthetic"]] and not [k for k, d in STUDIES.items() if d["dataset"]["synthetic"]]
    u = Universe()
    assert all(u.by_study(k)[0].venue != "SANDBOX" for k in STUDIES)


def terminal(name: str) -> dict:
    f = ROOT / f"terminal/data/{name}.js"
    if not f.exists():
        pytest.skip("no terminal built")
    s = f.read_text()
    return json.loads(s[s.index(",") + 1:s.rindex(")")])


def test_the_terminal_shows_every_study_and_every_run():
    x = terminal("index")
    assert {d["name"] for d in x["datasets"] if not d["demo"]} == set(STUDIES)
    assert {e["id"] for e in x["experiments"] if e["id"].startswith("MM")} == set(RUNS)
    for d in x["datasets"]:
        if not d["demo"]:
            s = STUDIES[d["name"]]
            assert d["net"] == s["test"]["families"][s["primary"]]["metrics"]["pnl_net"] and d["primary"] == s["primary"]
        else:
            assert d["venue"] == "SANDBOX"
    for m in x["universe"]["markets"]:
        assert m["status"] in ("real", "missing", "demo", "published") and (m["status"] == "missing") == (not m["sessions"])


def test_the_page_contains_no_result():
    """Headlines, verdicts and numbers come from the data files; the code of the page only knows how to show them."""
    code = "".join(f.read_text() for f in (ROOT / "python/quantlob/terminal/static").glob("*.js"))
    for words in ("IT GENERALIZES", "IT IS SPECIFIC", "THE MECHANICS", "NO ROBUST EDGE", "ROBUST EDGE DETECTED"):
        assert words not in code
    for d in STUDIES.values():
        for f in FAMILIES:
            net = abs(d["test"]["families"][f]["metrics"]["pnl_net"])
            assert net < 10 or f"{net:.2f}" not in code
