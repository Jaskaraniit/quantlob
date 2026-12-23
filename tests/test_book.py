"""Order book, FIFO, partial fills, cancels, matching."""
import numpy as np
import pytest
from conftest import A, ADD, B, CANCEL, EXECUTE, MODIFY, ev
from quantlob import _core
from quantlob.reference import RefBook


def test_levels_and_mid():
    b = _core.OrderBook()
    for i, (s, p, q) in enumerate([(B, 100, 5), (B, 101, 7), (A, 103, 2), (A, 104, 9), (B, 101, 1)], 1):
        assert b.add(i, s, p, q)
    assert b.best(B) == (101, 8) and b.best(A) == (103, 2)
    assert b.mid() == 102 and b.spread() == 2
    assert b.depth(B, 5) == [(101, 8, 2), (100, 5, 1)]
    assert b.validate() == ""


def test_fifo_and_partial_execution():
    b = _core.OrderBook()
    for i in (1, 2, 3):
        b.add(i, B, 100, 10)
    assert [o for o, _ in b.queue(B, 100)] == [1, 2, 3]
    assert b.qty_ahead(3) == 20
    ok, head, px, q = b.reduce(1, 4)
    assert (ok, head, px, q) == (True, True, 100, 4)
    assert b.queue(B, 100) == [(1, 6), (2, 10), (3, 10)]  # a partial fill keeps its place
    b.reduce(1, 6)
    assert b.queue(B, 100) == [(2, 10), (3, 10)] and b.qty_ahead(3) == 10


def test_modify_priority_rules():
    b = _core.OrderBook()
    for i in (1, 2, 3):
        b.add(i, A, 50, 10)
    b.modify(1, 50, 4)  # smaller: keeps priority
    assert b.queue(A, 50) == [(1, 4), (2, 10), (3, 10)]
    b.modify(1, 50, 9)  # larger: back of the queue
    assert b.queue(A, 50) == [(2, 10), (3, 10), (1, 9)]
    b.modify(2, 49, 10)  # new price: leaves the queue
    assert b.queue(A, 50) == [(3, 10), (1, 9)] and b.best(A) == (49, 10)
    b.modify(3, 50, 0)
    assert b.queue(A, 50) == [(1, 9)] and b.validate() == ""


def test_cancel_last_order_removes_level():
    b = _core.OrderBook()
    b.add(1, B, 10, 1), b.add(2, B, 9, 1)
    b.reduce(1)
    assert b.best(B) == (9, 1) and b.n_levels(B) == 1 and b.n_orders() == 1


def test_bad_input_is_rejected():
    b = _core.OrderBook()
    assert b.add(1, B, 10, 5)
    assert not b.add(1, B, 11, 5)  # duplicate id
    assert not b.add(2, B, 11, 0)
    assert not b.add(3, 0, 11, 5)
    assert b.reduce(99)[0] is False
    assert not b.modify(99, 1, 1)


def test_insert_by_id_takes_old_place():
    b = _core.OrderBook()
    for i in (10, 20, 30):
        b.add(i, B, 5, 1)
    e = ev((1, ADD, 15, B, 5, 1, 4), (1, ADD, 5, B, 5, 1, 4), (1, ADD, 40, B, 5, 1, 4))
    assert b.apply(e) == 0
    assert [o for o, _ in b.queue(B, 5)] == [5, 10, 15, 20, 30, 40] and b.validate() == ""


@pytest.mark.parametrize("seed", range(4))
def test_book_equals_reference_on_random_streams(seed):
    """Fuzz: random (also invalid) operations, C++ against the naive Python book."""
    rng = np.random.default_rng(seed)
    b, r = _core.OrderBook(), RefBook()
    ids = []
    for k in range(6000):
        u = rng.random()
        if u < 0.5 or not ids:
            s, oid = (B if rng.random() < 0.5 else A), k + 1
            px, q = int(100 - s * rng.integers(1, 40)), int(rng.integers(1, 20))
            assert b.add(oid, s, px, q) == r.add(oid, s, px, q)
            ids.append(oid)
        elif u < 0.8:
            oid, q = int(rng.choice(ids)), int(rng.integers(0, 12))
            x, y = b.reduce(oid, q), r.reduce(oid, q)
            assert x[0] == (y is not None) and (y is None or (x[2], x[3]) == (y[1], y[2]))
        else:
            oid, q = int(rng.choice(ids)), int(rng.integers(1, 20))
            if oid in r.where:
                s, p = r.where[oid]
                np_ = p if rng.random() < 0.6 else p - s
                old = next(o[1] for o in r.levels[s][p] if o[0] == oid)
                if np_ == p and q <= old:
                    if q < old:
                        r.reduce(oid, old - q)
                else:
                    r.remove(oid)
                    r.add(oid, s, np_, q)
                assert b.modify(oid, np_, q)
        if k % 500 == 0:
            assert b.validate() == ""
    for s in (B, A):
        assert {p: b.queue(s, p) for p, _, _ in b.depth(s, 10**6)} == r.snapshot(s)


# ------------------------------------------------------------ matching engine
def test_matching_price_time_priority():
    m = _core.MatchingEngine()
    for oid, px, q in [(1, 101, 5), (2, 100, 5), (3, 100, 5)]:
        m.submit(0, oid, A, "limit", px, q)
    assert m.submit(1, 9, B, "limit", 100, 7) == (True, 7, 0, 700.0)
    t = m.tape()
    ex = t[t["type"] == EXECUTE]
    assert ex["id"].tolist() == [2, 3] and ex["qty"].tolist() == [5, 2]  # best price, then oldest
    assert m.book.queue(A, 100) == [(3, 3)]


def test_matching_order_types():
    m = _core.MatchingEngine()
    m.submit(0, 1, A, "limit", 100, 5)
    m.submit(0, 2, A, "limit", 101, 5)
    assert m.submit(1, 3, B, "post_only", 100, 1)[0] is False
    assert m.submit(1, 4, B, "fok", 100, 6)[0] is False
    assert m.submit(1, 5, B, "ioc", 100, 6) == (True, 5, 0, 500.0)  # remainder is dropped
    assert m.submit(1, 6, B, "limit", 101, 8) == (True, 5, 3, 505.0)  # remainder rests
    assert m.book.best(B) == (101, 3) and not m.book.depth(A, 1)
    assert m.submit(1, 7, A, "market", 0, 10) == (True, 3, 0, 303.0)


def test_tape_rebuilds_the_same_book(synth):
    cmds, tape = synth(seed=3)
    b = _core.OrderBook()
    assert b.apply(tape) == 0 and b.validate() == ""
    r = RefBook()
    for e in tape.tolist():
        ts, oid, px, q, typ, side, *_ = e
        if typ == ADD:
            r.add(oid, side, px, q)
        elif typ in (CANCEL, EXECUTE):
            r.reduce(oid, q)
        elif typ == MODIFY:
            s, p = r.where[oid]
            old = next(o[1] for o in r.levels[s][p] if o[0] == oid)
            if px == p and q <= old:
                r.reduce(oid, old - q) if q < old else None
            else:
                r.remove(oid)
                r.add(oid, s, px, q)
    for s in (B, A):
        assert {p: b.queue(s, p) for p, _, _ in b.depth(s, 10**6)} == r.snapshot(s)
