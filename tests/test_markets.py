"""The market universe: registry, missing data, separate sessions, the ITCH parser, quality checks for every kind of fault, and five days through the whole study."""
import gzip
import struct

import numpy as np
import pytest
from conftest import ROOT
from quantlob import _core
from quantlob.config import base_config, latency, merge
from quantlob.data import adapters, itch
from quantlob.data.dataset import ADD, CANCEL, EXECUTE, SEC, Dataset, Instrument
from quantlob.data.markets import Universe, trading_window
from quantlob.data.quality import audit
from quantlob.data.sessions import SessionSet, day_of
from quantlob.sim import run
from quantlob.terminal import frames
from test_tape import FEATURES, wild_market

DAYS = ["2025-01-06", "2025-01-07", "2025-01-08", "2025-01-09", "2025-01-10"]


def day_file(folder, day: str, seed: int, n: int = 20000, symbol: str = "TEST") -> Dataset:
    t0 = itch.midnight(day) + int(9.4 * 3600) * SEC
    ev = _core.run_commands(_core.generate_flow(dict(seed=seed, n=n, start_ts=t0, start_price=500000, limit_rate=8.0, cancel_rate=0.35, mo_mu=1.6, mo_alpha=2.0, mo_beta=5.0, informed=0.6, value_vol=1.0, depth_decay=0.25, max_lots=6, marketable=0.02)))[0]
    a, b = int(ev["ts"][0]), int(ev["ts"][-1])
    d = Dataset(f"itch_{symbol}_{day}", ev, Instrument(symbol, 100, 1e4), a, b, source="synthetic test session", meta=dict(day=day, market_open=a + 60 * SEC, market_close=b - 60 * SEC))
    (folder / "normalized").mkdir(parents=True, exist_ok=True)
    d.save(folder / "normalized")
    return d


@pytest.fixture(scope="module")
def week(tmp_path_factory):
    d = tmp_path_factory.mktemp("week")
    return d, [day_file(d, x, 50 + i) for i, x in enumerate(DAYS)]


# ---------------------------------------------------------------- registry
def test_registry_lists_the_universe():
    u = Universe()
    s = {m.symbol: m for m in u.markets}
    assert {"MSFT", "AAPL", "AMZN", "GOOG", "META", "NVDA", "TSLA", "AVGO", "INTC", "AMD", "QCOM", "MU", "AMAT", "CSCO", "NFLX"} <= {m.symbol for m in u.markets if m.venue == "NASDAQ"}
    assert s["BTCUSD"].venue == "BITSTAMP" and s["DEMO"].venue == "SANDBOX" and u.status(s["DEMO"]) == "demo"
    for m in u.markets:
        for x in m.sources:
            assert u.by_study(m.study_name(x)) == (m, x)
    with pytest.raises(KeyError, match="unknown market"):
        u["ENRON"]


def test_a_market_without_files_is_missing_and_nothing_is_invented(tmp_path):
    u = Universe(data=tmp_path)
    assert {u.status(m) for m in u.markets if m.venue != "SANDBOX"} == {"missing"} and not any(u.sessions(m) for m in u.markets)
    with pytest.raises(FileNotFoundError, match="no sessions installed"):
        u.session_set("itch_NVDA")
    with pytest.raises(FileNotFoundError):
        adapters.load_dataset("itch_NVDA", tmp_path)
    assert not adapters.available("itch_NVDA_nowhere")
    day_file(tmp_path, DAYS[0], 1, 3000, "NVDA")  # as soon as a file exists the market is real, without any label being changed
    assert u.status(u["NVDA"]) == "real" and [s.day for s in u.sessions(u["NVDA"])] == [DAYS[0]] and u.status(u["META"]) == "missing"


def test_registry_refuses_mistakes(tmp_path):
    text = (ROOT / "markets.toml").read_text()
    (tmp_path / "a.toml").write_text(text + '\n[[market]]\nsymbol = "MSFT"\nname = "again"\nvenue = "NASDAQ"\ngroup = "x"\nsources = ["itch"]\n')
    with pytest.raises(ValueError, match="MSFT twice"):
        Universe(tmp_path / "a.toml")
    (tmp_path / "b.toml").write_text(text + '\n[[market]]\nsymbol = "ZZZ"\nname = "z"\nvenue = "MOON"\ngroup = "x"\nsources = ["itch"]\n')
    with pytest.raises(ValueError, match="unknown venue"):
        Universe(tmp_path / "b.toml")


# ---------------------------------------------------------------- sessions
def test_sessions_are_never_joined(week):
    d, days = week
    s = adapters.load_dataset("itch_TEST", d)
    assert isinstance(s, SessionSet) and s.days == DAYS and len(s) == sum(len(x.events) for x in days)
    for i, x in enumerate(days):
        a, b = trading_window(s, i, 120)
        w = s.window(a, b)
        assert day_of(int(w["ts"][0])) == day_of(int(w["ts"][-1])) == DAYS[i]
        assert w.tobytes() == x.window(a, b).tobytes()
    with pytest.raises(ValueError, match="may not cross sessions"):
        s.window(days[0].t0 + SEC, days[1].t0 + 100 * SEC)
    with pytest.raises(ValueError, match="may not cross sessions"):
        s.window(days[0].t1 + SEC, days[0].t1 + 5 * SEC)  # at night
    with pytest.raises(AttributeError, match="separate sessions"):
        s.events


def test_development_data_do_not_contain_the_test_day(week):
    s = adapters.load_dataset("itch_TEST", week[0])
    dev = s.before(trading_window(s, 4, 120)[0])
    assert dev.days == DAYS[:4] and dev.name.endswith("_dev") and dev.t1 < s.day(4).t0 and dev.sha != s.sha
    with pytest.raises(ValueError):
        dev.window(*trading_window(s, 4, 120))


def test_overlapping_or_unlike_sessions_are_refused(tmp_path):
    a = day_file(tmp_path, DAYS[0], 1, 3000)
    late = Dataset("itch_TEST_2025-01-07", a.events, a.instrument, a.t0, a.t1, source="x", meta=a.meta)
    late.save(tmp_path / "normalized")
    with pytest.raises(ValueError, match="overlap"):
        adapters.load_dataset("itch_TEST", tmp_path)


def test_a_run_on_one_day_ends_on_that_day(week):
    """No order, position or markout may reach into the next session."""
    s = adapters.load_dataset("itch_TEST", week[0])
    a, b = trading_window(s, 1, 120)
    cfg = merge(base_config(s, latency=latency(1.0)), {"features": FEATURES, "strategy": dict(kind=0, base_half_spread=0.5)})
    r = run(s, cfg, a, b)
    alone = run(week[1][1], cfg, a, b)
    assert len(r.fills) > 20 and r.equity["pos"][-1] == 0 and r.fills["ts"].max() < s.day(2).t0
    assert r.fills.tobytes() == alone.fills.tobytes() and r.mids_after.tobytes() == alone.mids_after.tobytes()


# -------------------------------------------------------------------- ITCH
def ts6(s: float) -> bytes:
    return int(s * 1e9).to_bytes(6, "big")


def msg(kind: str, loc: int, ts: float, body: bytes) -> bytes:
    b = kind.encode() + struct.pack(">HH", loc, 0) + ts6(ts) + body
    return struct.pack(">H", len(b)) + b


def itch_file() -> bytes:
    """One small day: two stocks, orders before the open, a trade, a partial cancel, a replace, a hidden trade, a delete, an execution at another price."""
    n = lambda s: s.ljust(8).encode()  # noqa: E731
    R = lambda loc, s: msg("R", loc, 1, n(s) + b"QN" + struct.pack(">I", 100) + b"NC   PNN  ".ljust(14))  # noqa: E731
    A = lambda loc, t, ref, side, q, s, px: msg("A", loc, t, struct.pack(">Q", ref) + side + struct.pack(">I", q) + n(s) + struct.pack(">I", px))  # noqa: E731
    return b"".join([msg("S", 0, 1, b"O"), R(7, "MSFT"), R(8, "XYZ"), A(7, 33000, 1, b"B", 100, "MSFT", 1000000), A(7, 33001, 2, b"S", 200, "MSFT", 1000300), A(8, 33001, 3, b"S", 200, "XYZ", 5000),
                     msg("S", 0, 34200, b"Q"), A(7, 34300, 4, b"B", 50, "MSFT", 1000000), msg("E", 7, 34301, struct.pack(">QIQ", 1, 60, 9)), msg("X", 7, 34302, struct.pack(">QI", 2, 50)), msg("U", 7, 34303, struct.pack(">QQII", 2, 5, 120, 1000200)),
                     msg("P", 7, 34304, struct.pack(">Q", 0) + b"B" + struct.pack(">I", 10) + n("MSFT") + struct.pack(">IQ", 1000200, 1)), msg("D", 7, 34305, struct.pack(">Q", 4)), msg("C", 7, 34307, struct.pack(">QIQ", 1, 40, 9) + b"N" + struct.pack(">I", 1000000)),
                     msg("S", 0, 57600, b"M"), msg("S", 0, 72000, b"C")])


def test_itch_file_becomes_the_same_book_however_it_is_cut():
    data = itch_file()
    z = gzip.compress(data)
    out = [itch.read_day(iter([z[i:i + cut] for i in range(0, len(z), cut)]), "2025-12-08", ["MSFT", "NOPE"], "test")[0] for cut in (len(z), 7, 1)]
    d = out[0]
    assert all(x.events.tobytes() == d.events.tobytes() for x in out[1:])
    book = _core.OrderBook()
    book.apply(d.events)
    assert book.depth(1, 5) == [] and [tuple(x) for x in book.depth(-1, 5)] == [(1000200, 120, 1)]  # order 5 replaced order 2; both bids are gone
    t = np.bincount(d.events["type"], minlength=8)
    assert t[EXECUTE] == 1 and t[5] == 1 and t[ADD] == 4 and t[CANCEL] == 4  # the execution marked "not printed" leaves the book without counting as a trade
    assert d.instrument.symbol == "MSFT" and day_of(d.t0) == "2025-12-08"
    p = _core.ItchParser(["MSFT"], 0, 10**18)
    for x in data:
        p.feed(bytes([x]))
    q = _core.ItchParser(["MSFT"], 0, 10**18)
    q.feed(data)
    assert p.take("MSFT")[0].tobytes() == q.take("MSFT")[0].tobytes() and p.left_over == 0


def test_a_damaged_itch_file_is_refused():
    z = gzip.compress(itch_file())
    with pytest.raises(ValueError):
        itch.read_day(iter([z[:-9]]), "2025-12-08", ["MSFT"], "test")
    broken = bytearray(z)
    broken[-6] ^= 0xFF  # the checksum at the end no longer fits
    with pytest.raises(ValueError):
        itch.read_day(iter([bytes(broken)]), "2025-12-08", ["MSFT"], "test")


# ----------------------------------------------------------------- quality
def rows(ds) -> dict:
    return {r["check"]: r for r in audit(ds)["rows"]}


FAULTS = {  # check -> how to plant one more fault of this kind
    "Orphan executions": lambda e, i: e["id"].__setitem__(i["execute"], 888_888_888),
    "Cancel before add": lambda e, i: e["id"].__setitem__(i["cancel"], 888_888_889),
    "Impossible executions": lambda e, i: e["qty"].__setitem__(i["execute"], 10_000_000),
    "Invalid prices": lambda e, i: e["price"].__setitem__(i["add"], 0),
    "Negative or zero sizes": lambda e, i: e["qty"].__setitem__(i["add"], 0),
    "Off-grid prices": lambda e, i: e["price"].__setitem__(i["add"], e["price"][i["add"]] + 37),
    "Duplicate order ids": lambda e, i: e["id"].__setitem__(i["add"], e["id"][i["other"]]),
}


@pytest.mark.parametrize("check", FAULTS)
def test_every_planted_fault_is_counted(check):
    ds = wild_market(21)
    ev = ds.events.copy()
    adds, cancels, execs = (np.flatnonzero(ev["type"] == t) for t in (ADD, CANCEL, EXECUTE))
    at = dict(add=adds[-15], other=adds[-16], cancel=cancels[-10], execute=execs[-5])
    before = rows(ds)[check]
    FAULTS[check](ev, at)
    after = rows(Dataset("x", ev, ds.instrument, ds.t0, ds.t1, synthetic=True))[check]
    assert after["value"] > before["value"] and after["status"] != "ok"


def test_clean_data_pass_and_a_gap_does_not(week):
    ds = week[1][0]
    clean = rows(ds)
    assert not [k for k, r in clean.items() if r["status"] == "bad"] and clean["Time order"]["value"] == 0 and clean["Crossed books"]["value"] == 0
    ev = ds.events.copy()
    ev["ts"][len(ev) // 2:] += 900 * SEC
    assert rows(Dataset("x", ev, ds.instrument, ds.t0, ds.t1 + 900 * SEC, synthetic=True))["Longest silence, s"]["value"] >= 899


def test_installed_sessions_have_no_failed_check():
    import json
    f = ROOT / "results/catalog.json"
    if not f.exists():
        pytest.skip("no catalog")
    c = json.loads(f.read_text())
    assert c and not [k for k, r in c.items() for x in r["checks"] if x["status"] == "bad"]
    u = Universe()
    known = {s.file.stem for m in u.markets for s in u.sessions(m)}
    assert known <= set(c)  # every installed session has been looked at


# ------------------------------------------------------------ five days
@pytest.fixture(scope="module")
def studied(week):
    """The complete study of a small five-day market in a folder of its own."""
    from quantlob.research import experiments, study
    d = week[0]
    keep = study.trading_window, study.load_dataset, frames.load_dataset, frames.trading_window
    study.trading_window = frames.trading_window = lambda f, i: trading_window(f, i, 120)
    study.load_dataset = frames.load_dataset = lambda n: adapters.load_dataset(n, d)
    try:
        reg = experiments.Registry(d / "experiments", "T")
        yield d, study.run_study("itch_TEST", out=d / "results", registry=reg, log=lambda *a, **k: None), reg
    finally:
        study.trading_window, study.load_dataset, frames.load_dataset, frames.trading_window = keep


def test_five_days_are_split_by_session(studied):
    _, doc, reg = studied
    days = [day_of(doc["split"][k][0]) for k in ("train", "validation", "test")]
    assert days == DAYS[2:] and all(day_of(doc["split"][k][1]) == d for k, d in zip(("train", "validation", "test"), days))
    steps = doc["walk_forward"]["steps"]  # roll forward by a day; the locked day is not among the traded ones
    assert [[day_of(s[k][0]) for k in ("train", "validation", "test")] for s in steps] == [DAYS[0:3], DAYS[1:4]]
    assert set(doc["test"]["baseline"]) == set(doc["test"]["families"]) and len(doc["test_openings"]) == 1


def test_compact_experiments_reproduce(studied):
    d, doc, reg = studied
    s = adapters.load_dataset("itch_TEST", d)
    for i in [*doc["test"]["experiments"].values()][:1] + [x["experiment"] for x in doc["test"]["baseline"].values()][:1]:
        e = reg.load(i)
        assert "digest" in e and not (d / "experiments" / i / "series.npz").exists()
        assert reg.reproduce(i, s.before(doc["split"]["test"][0]) if e["dataset"]["name"].endswith("_dev") else s)["identical"]


def test_the_locked_day_accepts_one_configuration(studied):
    from quantlob.research.validation import TestLock
    d, doc, reg = studied
    s = adapters.load_dataset("itch_TEST", d)
    with pytest.raises(Exception, match="(?i)already|opened|locked"):
        TestLock(reg.root / "test_lock.json").open(s, {"another": "configuration"}, tuple(doc["split"]["test"]), lambda: {})


def test_one_more_day_does_not_unlock_the_test_day(tmp_path):
    """Regression: the ledger knew a market by the hash of all its files, so a newly installed day opened the old test day again."""
    from quantlob.research.validation import TestLock, TestSetLocked
    for i, x in enumerate(DAYS[:4]):
        day_file(tmp_path, x, 70 + i, 12000)
    a = adapters.load_dataset("itch_TEST", tmp_path)
    w = trading_window(a, 3, 5)
    assert w[0] < w[1]
    lock = TestLock(tmp_path / "lock.json")
    assert lock.open(a, {"c": 1}, w, lambda: {"net": 1.0}) == {"net": 1.0}
    day_file(tmp_path, DAYS[4], 74, 12000)
    b = adapters.load_dataset("itch_TEST", tmp_path)
    assert a.sha != b.sha and trading_window(b, 3, 5) == w
    with pytest.raises(TestSetLocked):
        TestLock(tmp_path / "lock.json").open(b, {"c": 2}, w, lambda: {"net": 2.0})
    assert TestLock(tmp_path / "lock.json").open(b, {"c": 2}, trading_window(b, 4, 5), lambda: {"net": 3.0}) == {"net": 3.0}  # the new day itself is free


def test_replay_of_another_day(studied, monkeypatch):
    """The terminal can show every session; a window of events holds nothing from another day."""
    d, doc, reg = studied
    monkeypatch.setattr(frames, "home", lambda n: (d / "results", reg))
    for key, day in (("itch_TEST", DAYS[4]), ("itch_TEST@2025-01-07", DAYS[1])):
        v = frames.View(key)
        assert day_of(v.t0) == day_of(v.events["ts"][-1]) == day and v.windows >= 1
        assert all(v.t0 <= v.bounds(k)[0] < v.bounds(k)[1] <= v.end for k in range(v.windows))
        rid = v.ids()["fixed"]
        assert v.text("market").startswith(f'QL.pack("market/{key}/0"') and v.text("orders", rid).startswith(f'QL.pack("orders/{rid}/0"') and v.text("exp", rid).startswith(f'QL.pack("exp/{rid}"')
    with pytest.raises(FileNotFoundError, match="no session"):
        frames.View("itch_TEST@2025-02-01")
    with pytest.raises(FileNotFoundError):
        frames.View("itch_TEST").text("market", k=10_000)
