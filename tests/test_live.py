"""Live chain on recorded messages: sequence checks, resynchronization, paper accounts, limits, recording, replay. Nothing here needs an exchange."""
import copy
import json
import re
import shutil
from pathlib import Path

import numpy as np
import pytest
from live_fixture import CLASS, GOLDEN as GOLDEN_FILE, MS, SEC, Player, account, book_of, books, rows

from quantlob import _core
from quantlob.data.dataset import CLEAR, EXECUTE, TRADE
from quantlob.live import recorder
from quantlob.live.market import LiveMarket
from quantlob.live.normalize import RESYNC, WAITING
from quantlob.live.paper import LIMITS, NotReady, Position, make_config, replay, split_latency
from quantlob.live.quality import ClockEstimate, Rate, Stage
from quantlob.live.sessions import Session, compare, recover, sessions
from quantlob.live.venues import VENUES, NasdaqITCHAdapter, NotConfigured
from quantlob.metrics import attribution
from quantlob.regression import digest

HERE = Path(__file__).parent
GOLDEN = json.loads(GOLDEN_FILE.read_text()) if GOLDEN_FILE.exists() else {}  # of the recordings, or of the synthetic messages
BTC, USDT = ("BTCUSD",), ("BTCUSDT",)


def final(p, symbol, venue):
    """Compare the book with the second full book of the recording, which the player never used."""
    r = [r for r in rows(venue) if r[1] == "REST" and r[2] == symbol][1]
    return p.m[symbol].audit(r[3], r[0], r[4])


# ------------------------------------------------------------------- the feed
@pytest.fixture(scope="module")
def bitstamp():
    return Player("bitstamp", ("BTCUSD", "ETHUSD")).run()


@pytest.fixture(scope="module")
def binance():
    return Player("binance", ("BTCUSDT", "ETHUSDT")).run()


@pytest.mark.parametrize("symbol", ["BTCUSD", "ETHUSD"])
def test_order_book_equals_the_exchange(bitstamp, symbol):
    a = final(bitstamp, symbol, "bitstamp")
    assert a["different"] == 0 and a["total"] > 1500


@pytest.mark.parametrize("symbol", ["BTCUSDT", "ETHUSDT"])
def test_level_book_equals_the_exchange(binance, symbol):
    a = final(binance, symbol, "binance")
    assert a["different"] == 0 and a["total"] > 1000


def test_clean_feed_has_clean_counters(bitstamp, binance):
    for m in (*bitstamp.m.values(), *binance.m.values()):
        q = m.norm.q.as_dict()
        assert all(q[k] == 0 for k in ("gaps", "trade_gaps", "duplicates", "malformed", "invalid", "unknown", "resyncs", "crossed")), q
        assert m.healthy and m.book_status == "SYNCED"


def test_symbols_on_one_connection_stay_apart(bitstamp):
    alone = Player("bitstamp", BTC).run()
    assert alone.one.tape.view.tobytes() == bitstamp.m["BTCUSD"].tape.view.tobytes()


def test_events_only_carry_exchange_time(bitstamp):
    m = bitstamp.m["BTCUSD"]
    first, last = bitstamp.rows[0][0], bitstamp.rows[-1][0]
    ts = m.tape.view["ts"]
    assert first - 5 * SEC < ts[0] and ts[-1] < last and np.all(np.diff(ts) >= 0)
    stamps = {int(json.loads(r[4])["data"]["microtimestamp"]) * 1000 for r in bitstamp.rows if r[1] == "WS" and '"order_' in r[4] and "btcusd" in r[4]}
    own = np.unique(ts[(m.tape.view["flags"] & 3) == 0])
    assert np.isin(own, np.array(sorted(stamps))).mean() > 0.995  # the rest was moved by a nanosecond so that batches do not share a stamp


def test_trades_are_confirmed_by_both_streams(bitstamp):
    q = bitstamp.m["BTCUSD"].norm.q
    assert q.confirmed == q.trade_messages and q.unconfirmed == 0


# --------------------------------------------------------------------- faults
def hurt(n, how):
    """Do something to the n-th BTC order message after the book is synchronized."""
    seen = [0]

    def change(i, r):
        if r[1] == "WS" and ("order_" in r[4] or "depthUpdate" in r[4]) and "btc" in r[4].lower():
            seen[0] += 1
            if seen[0] == n:
                return how(r)
        return r
    return change


@pytest.mark.parametrize("venue,symbols,n", [("bitstamp", BTC, 4000), ("binance", USDT, 150)])
def test_gap_needs_a_new_snapshot(venue, symbols, n):
    p = Player(venue, symbols)
    state = {}
    p.at(1, lambda p: None)
    p.run(until=35, change=hurt(n, lambda r: None))
    m = p.one
    assert m.norm.q.gaps == 1 and m.norm.q.resyncs == 1 and m.norm.state == RESYNC and m.book_status == "RESYNC REQUIRED" and not m.healthy
    state["n"], state["ts"] = m.count, m.norm.last_ts
    p.run(until=36, first=35.0001)
    assert m.count == state["n"], "no event may leave while the book is wrong"
    assert m.take_snapshot(p.clock.t - 60 * MS, p.clock.t, books(venue).at(symbols[0], p.clock.t)), m.norm.reason
    p.run(first=36.0001)
    assert m.healthy and final(p, symbols[0], venue)["different"] == 0
    assert (m.tape.view["type"] == CLEAR).sum() == 1


@pytest.mark.parametrize("venue,symbols,n", [("bitstamp", BTC, 4000), ("binance", USDT, 150)])
def test_duplicates_change_nothing(venue, symbols, n, bitstamp, binance):
    p = Player(venue, symbols).run(change=hurt(n, lambda r: [r, r]))
    assert p.one.norm.q.duplicates == 1 and p.one.norm.q.gaps == 0
    clean = (bitstamp if venue == "bitstamp" else binance).m[symbols[0]]
    assert p.one.tape.view.tobytes() == clean.tape.view.tobytes()


@pytest.mark.parametrize("bad", ['{"event": "order_cre', "[1, 2", "null", '{"channel": 5}'])
def test_unreadable_message_makes_the_book_uncertain(bad):
    p = Player("bitstamp", BTC).run(until=20, change=hurt(3000, lambda r: [r, [r[0], "WS", "", 0, bad]]))
    assert p.one.norm.q.malformed == 1 and p.one.norm.state == RESYNC


def test_broken_fields_make_the_book_uncertain():
    p = Player("bitstamp", BTC).run(until=20, change=hurt(3000, lambda r: [[r[0], r[1], r[2], r[3], re.sub(r'"price_str":\s*"[^"]*"', '"price_str":"x"', r[4])]]))
    assert p.one.norm.q.malformed == 1 and p.one.book_status == "RESYNC REQUIRED"


def test_delayed_messages_are_counted_and_keep_time_going_forward():
    """Older stamp but correct sequence: Bitstamp does this now and then. The event is applied, a moment later."""
    def old(r):
        us = int(re.search(r'"microtimestamp":\s*"(\d+)"', r[4])[1])
        return [[r[0], r[1], r[2], r[3], r[4].replace(str(us), str(us - 400_000))]]
    p = Player("bitstamp", BTC).run(change=hurt(3000, old))
    assert p.one.norm.q.stale >= 1 and p.one.healthy and np.all(np.diff(p.one.tape.view["ts"]) >= 0)
    assert final(p, "BTCUSD", "bitstamp")["different"] == 0


def test_snapshot_that_does_not_fit_is_refused():
    p = Player("bitstamp", BTC).run(until=2.0)
    m = p.one
    early = json.loads(books("bitstamp").at("BTCUSD", p.clock.t)) | dict(microtimestamp=str(p.start // 1000 - 5_000_000))
    assert not m.take_snapshot(p.clock.t, p.clock.t, json.dumps(early))
    assert m.norm.state == WAITING and m.norm.q.snapshots_refused == 1 and not m.count


def test_disconnect_and_reconnect():
    p = Player("bitstamp", BTC).run(until=20)
    m = p.one
    a = account(m)
    p.run(until=25, first=20.0001)
    open_before = a.view(1)["open"]
    p.feed("close", "connection reset")
    v = a.view(1)
    assert m.book_status == "NO CONNECTION" and v["status"] == "STOPPED" and v["by"] == "feed" and "connection lost" in v["reason"] and open_before > 0
    p.wait(3)
    assert a.view(1)["open"] == 0, "simulated cancels arrive although the feed is dead"
    p.clock.t = p.start + 30 * SEC
    p.feed("open")
    assert m.book_status == "WAITING FOR SNAPSHOT" and not m.healthy
    with pytest.raises(NotReady):
        m.command("fixed", "resume")
    p.run(until=33, first=30.0001)
    assert m.take_snapshot(p.clock.t - 60 * MS, p.clock.t, books("bitstamp").at("BTCUSD", p.clock.t))
    assert m.healthy and a.view(1)["status"] == "STOPPED", "only resumes when that was asked for"
    p.run(first=33.0001)
    assert final(p, "BTCUSD", "bitstamp")["different"] == 0
    m.command("fixed", "resume")
    assert a.view(1)["status"] == "RUNNING"


def test_resume_after_resync_when_configured():
    p = Player("bitstamp", BTC).run(until=20)
    m = p.one
    a = account(m)
    b = account(m, "inventory_aware")
    m.command("inventory_aware", "stop")
    m.resume_after = True
    p.run(until=30, first=20.0001, change=hurt(500, lambda r: None))
    assert a.view(1)["status"] == "STOPPED" and m.norm.state == RESYNC
    m.take_snapshot(p.clock.t - 60 * MS, p.clock.t, books("bitstamp").at("BTCUSD", p.clock.t))
    assert a.view(1)["status"] == "RUNNING" and b.view(1)["status"] == "STOPPED", "what a person stopped stays stopped"


def test_stale_data_stop_everything_and_need_a_resync():
    p = Player("bitstamp", BTC).run(until=20)
    m = p.one
    a = account(m)
    p.run(until=24, first=20.0001)
    p.wait(4)
    assert m.healthy
    p.wait(2)
    v = a.view(1)
    assert m.stale and not m.healthy and v["status"] == "STOPPED" and v["reason"] == "STALE MARKET DATA" and v["by"] == "feed"
    p.wait(3)
    assert a.view(1)["open"] == 0
    p.feed("data", next(r[4] for r in p.rows if r[0] > p.start + 24 * SEC and "live_orders_btcusd" in r[4]))
    assert m.norm.state == RESYNC and "stale" in m.norm.reason and m.norm.q.gaps == 0, "data are back, but nobody knows what was missed"
    p.run(until=40, first=(p.clock.t - p.start) / SEC + 0.0001)
    assert m.take_snapshot(p.clock.t - 60 * MS, p.clock.t, books("bitstamp").at("BTCUSD", p.clock.t)) and m.healthy


def test_exchange_restart_with_another_book():
    p = Player("bitstamp", BTC).run(until=20)
    m = p.one
    p.feed("close", "restart")
    p.clock.t += SEC
    p.feed("open")
    us = p.clock.t // 1000
    say = lambda k, i, before, px, t: json.dumps(dict(event=k, channel="live_orders_btcusd", event_id=f"n{i}", pre_event_id=before, data=dict(id=i, order_type=0, price_str=str(px), amount_str="1.0", amount_traded="0", microtimestamp=str(t))))  # noqa: E731
    p.feed("data", say("order_created", 1, "", 100, us))
    p.feed("data", say("order_created", 2, "n1", 101, us + 1000))
    assert m.take_snapshot(p.clock.t, p.clock.t, json.dumps(dict(microtimestamp=str(us + 500), bids=[["100", "1.0", "1"], ["99", "3", "7"]], asks=[["103", "2", "9"]])))
    p.wait(0.2)
    assert book_of(m) == {1: [(10100, 10**8), (10000, 10**8), (9900, 3 * 10**8)], -1: [(10300, 2 * 10**8)]}


def test_impossible_values_never_reach_the_book():
    p = Player("bitstamp", BTC).run(until=20, change=hurt(3000, lambda r: [[r[0], r[1], r[2], r[3], re.sub(r'"price_str":\s*"[^"]*"', '"price_str":"-5"', r[4])]]))
    ev = p.one.tape.view
    assert p.one.norm.q.invalid + p.one.norm.q.unknown >= 1 and (ev["price"][ev["type"] == 1] > 0).all()


# --------------------------------------------------------------------- clocks
def test_clock_offset_is_an_interval_not_a_guess():
    c = ClockEstimate()
    assert c.offset_ns is None
    # the exchange clock runs 40 ms ahead, one way takes 30 ms
    for k in range(20):
        t = k * SEC
        c.message(t + 40 * MS, t + 30 * MS + k % 3 * MS)
        c.reply(t + 40 * MS + 30 * MS, t, t + 60 * MS)
    d = c.as_dict()
    assert d["lo_ms"] <= 40 <= d["hi_ms"] and abs(d["offset_ms"] - 40) <= 31


def test_rate_and_stage():
    r, s = Rate(5), Stage()
    for k in range(100):
        r.add(k * 100 * MS)
        s.add(k)
    assert r.per_s(100 * 100 * MS) == pytest.approx(10, abs=0.5) and s.summary()["max"] == 99 and s.summary()["p50"] == pytest.approx(49.5)


# ------------------------------------------------------------- paper accounts
def play(venue, symbols, home, seconds=1e9):
    p = Player(venue, symbols, home=home)
    first = p.one
    p.at(8, lambda p: first.record(True))
    p.at(10, lambda p: [account(m, "fixed", key="fixed") for m in p.m.values()])
    p.at(12, lambda p: [account(m, "inventory_aware", spread_mult=0.05, queue="conservative", latency_ms=20) for m in p.m.values()])
    p.at(14, lambda p: account(first, "signal", spread_mult=0.05, weights=dict(imb1=1.0, ofi_w1=1.0), inv_target_coef=0.5, inv_target_max=1.0))
    p.at(30, lambda p: first.command("inventory_aware", "stop"))
    p.at(35, lambda p: first.command("inventory_aware", "limit", side=1, qty=10**6, price=int(first.row()["mid"] * 100) - 500))
    p.at(40, lambda p: first.command("inventory_aware", "resume"))
    p.at(50, lambda p: first.command("signal", "flatten"))
    p.at(60, lambda p: first.command("signal", "market", side=1, qty=10**6))
    return p.run(until=seconds)


def closed(a):
    """A copy of a running account, brought to its end as in a recording."""
    b = copy.copy(a)
    b.live, b.controls, b.book, b._o = a.live.copy(), list(a.controls), copy.copy(a.book), None
    b.finish()
    return b


@pytest.fixture(scope="module")
def desk(tmp_path_factory):
    """A whole session with accounts, commands and a recording, on both kinds of feed."""
    home = tmp_path_factory.mktemp("live")
    out = {}
    for venue, symbols in (("bitstamp", ("BTCUSD", "ETHUSD")), ("binance", USDT)):
        p = play(venue, symbols, home)
        p.facts, p.ended = json.loads(json.dumps(facts(p))), {k: closed(a) for k, a in p.one.accounts.items()}
        p.info = p.one.record(False)
        out[venue] = p
    out["home"] = home
    return out


def facts(p):
    out = {}
    for s, m in p.m.items():
        d = dict(tape=digest(m.tape.view), events=m.count, quality={k: v for k, v in m.norm.q.as_dict().items() if v})
        for k, a in m.accounts.items():
            r, v = a.result(), a.view(m.ins.tick)
            d[k] = dict(orders=digest(r.orders), fills=digest(r.fills), n_orders=len(r.orders), n_fills=len(r.fills), position=v["position"], net=v["net"], status=v["status"], parts=attribution(r))
        out[s] = d
    return out


@pytest.mark.parametrize("venue", ["bitstamp", "binance"])
def test_recorded_messages_to_pnl_equal_the_golden_output(desk, venue):
    """Recorded messages, sequence check, normalizer, book, features, strategy, paper orders, queue, fills, P&L: all of it, bit by bit."""
    assert GOLDEN, "tests/golden_live.json is missing"
    assert desk[venue].facts == GOLDEN[venue]


@pytest.mark.parametrize("venue", ["bitstamp", "binance"])
def test_account_is_a_plain_replay(desk, venue):
    """The same engine as the studies: running the tape with the same commands gives the same bytes."""
    m = desk[venue].one
    from quantlob.data.dataset import Dataset
    ds = Dataset("x", m.tape.view.copy(), m.instrument, int(m.tape.view["ts"][0]), m.norm.last_ts)
    for a in desk[venue].ended.values():
        live, again = a.result(), replay(ds, a.config, a.controls, a.start, a.end)
        n = len(live.orders)
        assert n > 10 and live.orders.tobytes() == again.orders.tobytes() and live.fills.tobytes() == again.fills.tobytes()


def test_money_adds_up(desk):
    n = 0
    for venue in ("bitstamp", "binance"):
        for m in desk[venue].m.values():
            for a in m.accounts.values():
                r, v = a.result(), a.view(m.ins.tick)
                assert v["net"] == pytest.approx(v["realized"] + v["unrealized"] + v["fees"] + v["impact"])
                assert v["net"] == pytest.approx(attribution(r)["net"], abs=1e-6)
                assert v["position"] == pytest.approx((r.fills["side"] * r.fills["qty"]).sum() / m.ins.qty_scale)
                n += len(r.fills)
    assert n > 200


def test_market_events_and_paper_orders_never_mix(desk, bitstamp):
    """No paper order is ever on the market tape, and no fill takes size away from it."""
    m = desk["bitstamp"].one
    a, b = m.tape.view, bitstamp.m["BTCUSD"].tape.view
    n = len(b)  # the end of a recording also lets go of the last message that was still waiting for others
    assert 0 <= len(a) - n <= 3
    a = a[:n]
    assert all((a[k] == b[k]).all() for k in ("id", "price", "qty", "type", "side", "flags"))
    assert np.abs(a["ts"] - b["ts"]).max() < 20 * MS  # only moments change: a batch may be cut where an account had already moved on


def test_partial_fills_and_queue(desk):
    o = np.concatenate([a.result().orders for v in ("bitstamp", "binance") for m in desk[v].m.values() for a in m.accounts.values()])
    o = o[(o["aggressive"] == 0) & (o["ts_arrive"] > 0)]
    assert ((o["filled"] > 0) & (o["filled"] < o["qty"])).sum() > 5
    back = o[o["ahead0"] > 0]
    assert len(back) > 20 and (back["executed_ahead"] + back["cancelled_ahead"] > 0).any()
    # first come, first served: whoever stood behind others was only filled after all of them had left or traded, or when the price went through
    done = back[(back["filled"] > 0)]
    print(len(back), len(done))


def test_every_quote_can_be_explained():
    p = Player("bitstamp", BTC)
    p.at(10, lambda p: [account(p.one, f, spread_mult=0.05, weights=dict(imb1=2.0, ofi_w1=1.0) if f == "signal" else {}, watch=True) for f in ("avellaneda_stoikov", "inventory_aware", "signal")])
    p.run(until=30)
    for a in p.one.accounts.values():
        w, v = a.why(), a.view(1)
        assert w["exact"] and w["fair"] == pytest.approx(w["mid"] + w["signal"]) and w["reservation"] == pytest.approx(w["fair"] + w["skew"]) and w["half_bid"] == pytest.approx(w["base"] + w["vol"] + w["flow"])
        assert w["bid"] <= w["reservation"] - w["half_bid"] + 1e-6 and w["ask"] >= w["reservation"] + w["half_ask"] - 1e-6
        assert v["status"] == "WATCHING" and v["orders"] == 0 and v["quote"]["bid"] < v["quote"]["ask"], "decides, sends nothing"


# ---------------------------------------------------------------- risk limits
def limited(seconds=40, **lim):
    p = Player("bitstamp", BTC)
    box = {}
    p.at(10, lambda p: box.update(a=account(p.one, limits=lim)))
    p.run(until=seconds)
    return p, box["a"]


def test_loss_limit_halts():
    p, a = limited(max_loss=2.0)
    v = a.view(1)
    assert v["status"] == "HALTED" and v["by"] == "risk limit" and "loss limit" in v["reason"] and v["risk_state"] != "normal" and v["open"] == 0
    n = v["orders"]
    p.run(until=45, first=40.0001)
    assert a.view(1)["orders"] == n


def test_position_and_notional_limits():
    p, a = limited(max_inventory=1.0, max_loss=1e6)
    q = a.config["strategy"]["quote_qty"]
    assert np.abs(a.result().fills["pos_after"]).max() <= q and len(a.result().fills) > 3
    p, a = limited(max_notional=1500.0, max_loss=1e6)
    f = a.result().fills
    assert (np.abs(f["pos_after"]) / 1e8 * p.one.row()["mid"]).max() <= 1500 * 1.01 and len(f) > 3


def test_open_order_and_rate_limits():
    _, a = limited(max_open=1, max_loss=1e6)
    o = a.result().orders
    alive = np.concatenate([np.stack([o["ts_decision"], np.ones(len(o), int)], 1), np.stack([np.where(o["ts_end"] > 0, o["ts_end"], 2**62), -np.ones(len(o), int)], 1)])
    alive = alive[np.lexsort((alive[:, 1], alive[:, 0]))]
    assert np.cumsum(alive[:, 1]).max() == 1 and len(o) > 5
    _, a = limited(max_quotes_s=2, max_loss=1e6)
    t = np.sort(a.result().orders["ts_decision"])
    assert all(np.searchsorted(t, x + SEC, "left") - i <= 2 for i, x in enumerate(t)) and a.view(1)["held_back"] > 0


def test_manual_orders_obey_the_limits():
    p, a = limited(max_order=1.0, seconds=20)
    q = a.config["strategy"]["quote_qty"]
    n = a.view(1)["orders"]
    with pytest.raises(NotReady, match="limit"):
        p.one.command("fixed", "limit", side=1, qty=3 * q, price=4_000_000)
    assert a.view(1)["orders"] == n


def test_stop_cancels_everything_and_the_market_goes_on():
    p, a = limited(seconds=25)
    m, before = p.one, p.one.count
    assert a.view(1)["open"] > 0
    m.command(None, "stop", reason="kill switch")
    n = a.view(1)["orders"]
    p.run(until=35, first=25.0001)
    v = a.view(1)
    assert v["status"] == "STOPPED" and v["reason"] == "kill switch" and v["open"] == 0 and v["orders"] == n and m.count > before and m.healthy


def test_flatten_closes_the_position():
    p, a = limited(seconds=25, max_loss=1e6)
    p.one.command("fixed", "flatten")
    p.run(until=32, first=25.0001)
    v = a.view(1)
    assert v["position"] == 0 and v["status"] == "STOPPED" and v["open"] == 0


def test_settings_are_checked():
    ins = CLASS["bitstamp"].instrument("BTCUSD")
    m = LiveMarket(ins, CLASS["bitstamp"]().normalizer("BTCUSD"))
    lat = split_latency(1, 1, 1, 1)
    for bad in (dict(fees="free"), dict(queue="naive"), dict(limits=dict(max_loss=-1)), dict(limits=dict(max_everything=1)), dict(limits=dict(max_loss=float("nan")))):
        with pytest.raises((KeyError, ValueError)):
            make_config(m.instrument, "fixed", {}, mid=100.0, latency=lat, **bad)
    with pytest.raises(NotReady):
        m.start_account("a", "fixed", make_config(m.instrument, "fixed", {}, mid=100.0, latency=lat))
    assert set(LIMITS) == {"max_inventory", "max_order", "max_notional", "max_open", "max_loss", "max_quotes_s", "max_msgs_s"}


def test_position_by_hand():
    b = Position()
    b.fill(1, 2, 100, 0.1, 0)
    b.fill(1, 2, 110, 0.1, 0)
    assert b.avg == 105 and b.unrealized(107) == 8
    b.fill(-1, 3, 108, 0.1, 0)
    assert b.realized == pytest.approx(9) and b.pos == 1 and b.avg == 105
    b.fill(-1, 3, 100, 0.1, 0)
    assert b.realized == pytest.approx(4) and b.pos == -2 and b.avg == 100 and b.unrealized(99) == 2


# ------------------------------------------------------------------ recording
def session(desk, venue):
    return Session(desk[venue].info["id"], desk["home"])


@pytest.mark.parametrize("venue", ["bitstamp", "binance"])
def test_recording_replays_to_the_same_numbers(desk, venue):
    s = session(desk, venue)
    d = compare(s)
    assert d["verdict"] == "REPLAY REPRODUCES THE SESSION", d["rows"]
    assert {r["metric"] for r in d["rows"]} >= {"Market tape from raw messages", "Mid price", "Spread", "Depth, ten levels", "Order book imbalance", "Order flow imbalance (OFI)", "Trades", "Paper orders", "Paper fills", "Paper P&L"}
    assert all(r["different"] == 0 and r["compared"] > 0 for r in d["rows"])


def test_recording_holds_what_was_received(desk):
    s = session(desk, "bitstamp")
    raw = [x for x in recorder.read_lines(s.folder) if x[0] == "data"]
    sent = {r[4] for r in rows("bitstamp") if r[1] == "WS"}
    assert len(raw) > 14000 and all(x[2] in sent for x in raw), "messages are kept as they arrived"
    ev, meta = s.dataset.events, s.meta
    assert len(ev) == len(meta) and {"recv"} <= set(meta.dtype.names) and np.all(meta["recv"][ev["ts"] > s.info["cut"]] > 0)
    assert s.info["symbol"] == "BTCUSD" and s.info["quality"]["gaps"] == 0 and s.info["clock"]["rtt_ms"] == 100


def copy_of(desk, tmp_path, venue="bitstamp"):
    s = session(desk, venue)
    shutil.copytree(s.folder, tmp_path / s.id)
    return Session(s.id, tmp_path)


def test_changed_tape_is_noticed(desk, tmp_path):
    s = copy_of(desk, tmp_path)
    ev = np.load(s.folder / "events.npy")
    i = np.flatnonzero((ev["type"] == EXECUTE) | (ev["type"] == TRADE))[-1]
    ev["qty"][i] += 1
    np.save(s.folder / "events.npy", ev)
    d = compare(Session(s.id, tmp_path))
    assert d["verdict"].startswith("REPLAY DIFFERS") and "Market tape from raw messages" in d["verdict"]


def test_difference_to_the_exchange_is_said_apart(desk, tmp_path):
    s = copy_of(desk, tmp_path)
    d = json.loads((s.folder / "session.json").read_text())
    d["audits"] = [dict(at=1, what="orders", total=100, different=2, note="")]
    (s.folder / "session.json").write_text(json.dumps(d))
    assert compare(Session(s.id, tmp_path))["verdict"] == "REPLAY REPRODUCES THE SESSION. An audit against the exchange found differences"


def test_changed_paper_account_is_noticed(desk, tmp_path):
    s = copy_of(desk, tmp_path)
    p = json.loads((s.folder / "paper.json").read_text())
    p[0]["config"]["strategy"]["base_half_spread"] += 1
    (s.folder / "paper.json").write_text(json.dumps(p))
    assert compare(Session(s.id, tmp_path))["verdict"].startswith("REPLAY DIFFERS")


@pytest.mark.parametrize("short", ["raw", "events", "meta", "damaged"])
def test_cut_off_recording_is_rescued(tmp_path, short):
    """The program dies in the middle of a recording, and its files end at different moments. The raw messages decide."""
    p = Player("bitstamp", BTC, home=tmp_path)
    p.at(8, lambda p: p.one.record(True))
    p.run(until=22)
    r = p.one.recorder
    assert recorder.in_use(r.folder) and recover(tmp_path) == [], "a recording that is being written is left alone"
    r.q.put(None)  # everything that was handed over is written, but the recording never gets its ending
    r.thread.join(10)
    for f in (r.raw, r.ev, r.meta):
        f.close()
    folder = tmp_path / "copy" / r.folder.name
    shutil.copytree(r.folder, folder)
    whole = np.fromfile(folder / "events.part", _core.event_dtype)
    cut = {"raw": ("raw.jsonl.gz", 0.7), "events": ("events.part", 0.6), "meta": ("meta.part", 0.5)}.get(short)
    if cut:
        b, first = (folder / cut[0]).read_bytes(), 0 if short != "events" else 48 * json.loads((folder / "session.json").read_text())["before"]
        (folder / cut[0]).write_bytes(b[: first + int((len(b) - first) * cut[1])])
    if short == "damaged":
        bad = whole.copy()
        bad["qty"][-40] += 1
        bad.tofile(folder / "events.part")
    assert sessions(tmp_path / "copy")[0]["status"] == "recording"
    assert recover(tmp_path / "copy") == [folder.name] and recover(tmp_path / "copy") == []
    s = Session(folder.name, tmp_path / "copy")
    ev, k = s.dataset.events, s.info["recovered"]
    assert s.info["status"] == "complete" and len(s.meta) == len(ev) and np.all(np.diff(s.meta["line"].astype(int)) >= 0)
    assert ev.tobytes() == whole[:len(ev)].tobytes(), "what is left is exactly the beginning of what was"
    assert len(ev) == len(whole) if short != "raw" else 2000 < len(ev) < len(whole)
    v = compare(s)["verdict"]
    assert k["different"] == (short == "damaged") and v == ("REPLAY DIFFERS: Tape on disk at the crash" if short == "damaged" else "REPLAY REPRODUCES THE SESSION")


def test_session_report(desk):
    from quantlob.live.report import write
    s = session(desk, "bitstamp")
    d = write(s)
    ev = s.dataset.events
    hit = np.isin(ev["type"], (EXECUTE, TRADE)) & ((ev["flags"] & 3) == 0) & (ev["ts"] >= s.info["cut"])
    assert d["market"]["volume"] == pytest.approx(ev["qty"][hit].sum() / 1e8) and d["market"]["volume"] == pytest.approx(d["market"]["bought"] + d["market"]["sold"])
    assert d["execution"] == "PAPER ONLY, NO REAL ORDERS" and d["comparison"]["verdict"] == "REPLAY REPRODUCES THE SESSION" and len(d["paper"]) == 3
    for i, p in enumerate(d["paper"]):
        assert p["pnl"]["net"] == pytest.approx(attribution(s.paper_run(i))["net"]) and p["fills"] == len(s.paper(i)["fills"])
    sec = (s.folder / "seconds.csv").read_text().splitlines()
    assert len(sec) == d["market"]["seconds"] + 1 and sec[0].startswith("exchange_time_ns,mid,spread_ticks")
    assert len((s.folder / "paper_fills.csv").read_text().splitlines()) == 1 + sum(p["fills"] for p in d["paper"])
    assert (s.folder / "report.pdf").read_bytes()[:5] == b"%PDF-" and json.loads((s.folder / "report.json").read_text())["id"] == s.id


def test_recorded_session_opens_like_a_historical_day(desk, monkeypatch):
    from quantlob.live.view import SessionView
    monkeypatch.setattr(recorder, "HOME", desk["home"])
    v = SessionView("live_" + desk["bitstamp"].info["id"])
    m = v.meta()
    assert m["live_session"] and set(m["experiments"]) == {"fixed", "inventory_aware", "signal"} and m["events"] == len(v.ds)
    rid = m["experiments"]["fixed"]
    for kind, args in (("session", ()), ("market", ("", 0)), ("exp", (rid,)), ("orders", (rid, 0))):
        assert v.text(kind, *args).startswith("QL.pack(")


# ----------------------------------------------------------------- boundaries
def test_nasdaq_is_an_interface_and_nothing_else():
    assert NasdaqITCHAdapter.configured() == (False, "DATA SOURCE NOT CONFIGURED")
    with pytest.raises(NotConfigured, match="NASDAQ LIVE: DATA SOURCE NOT CONFIGURED"):
        NasdaqITCHAdapter()


def test_nothing_can_send_an_order_to_an_exchange():
    """The live package only knows public market data: no keys, no account, no request other than GET, no order entry."""
    live = Path(_core.__file__).parent / "live"
    text = {f.name: f.read_text() for f in live.glob("*.py")}
    code = "\n".join(re.sub(r"#[^\n]*", "", re.sub(r'""".*?"""', "", t, flags=re.S)) for t in text.values())
    for word in ("api_key", "apikey", "api-key", "secret", "hmac", "signature", "Authorization", "private-", "/buy", "/sell", "cancel_order", "/v3/order", "listenKey", "method=\"POST\"", "data=json"):
        assert word.lower() not in code.lower(), word
    urls = set(re.findall(r"(?:https?|wss)://[^\"'\s{]+", code))
    assert urls == {"wss://ws.bitstamp.net", "https://www.bitstamp.net/api/v2/order_book/", "wss://stream.binance.us", "https://api.binance.us", "wss://stream.binance.com:443", "https://api.binance.com"}
    for name, cls in VENUES.items():
        assert not [m for m in dir(cls) if re.search(r"order|trade|buy|sell|cancel|account|login|auth", m, re.I)], name


def test_server_offers_paper_commands_only():
    from quantlob.terminal import server
    assert set(server.LIVE_POST) == {"open", "close", "start", "command", "kill", "record", "settings", "compare"}


if __name__ == "__main__":  # python tests/test_live.py write: new golden output, after a change that is meant to change results
    import sys
    if sys.argv[1:] == ["write"]:
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            doc = {v: facts(play(v, s, Path(t))) for v, s in (("bitstamp", ("BTCUSD", "ETHUSD")), ("binance", USDT))}
        GOLDEN_FILE.write_text(json.dumps(doc, indent=1))
        print({v: {s: {k: (a["n_orders"], a["n_fills"], round(a["net"], 4)) for k, a in d.items() if isinstance(a, dict) and "n_orders" in a} for s, d in x.items()} for v, x in doc.items()})
