"""The central claim: overlaying a virtual order on recorded history gives the same
fill as if the order had really been in the book.

The same exogenous command stream is run twice. In world 1 our order does not exist and
the resulting tape is replayed with an overlay probe. In world 2 the order is submitted
to the real matching engine. The first fill must agree exactly: same time, or no fill in
both. After a first PARTIAL fill the two worlds can legitimately diverge, because in
world 2 the displaced order is still in the book; for one-lot orders there is no such
difference and the whole fill must agree.
"""
import numpy as np
import pytest
from conftest import A, B
from quantlob import _core


def both_worlds(cmds, tape, ts, side, price, qty):
    probe = _core.run_probes(tape, ts, side, price, qty, 10**15, 100)
    real = [_core.run_commands(cmds, (int(t), int(s), int(p), int(q)))[1] for t, s, p, q in zip(ts, side, price, qty)]
    return probe, real


@pytest.mark.parametrize("seed", range(8))
def test_first_fill_is_identical(synth, seed):
    cmds, tape = synth(seed=seed, n=20000, informed=0.4, marketable=0.1, mo_alpha=1.0, mo_beta=4.0)
    rng = np.random.default_rng(seed)
    t_all, px, _ = _core.book_series(tape, 1, 0)
    at = np.sort(rng.integers(300, len(t_all) - 1500, 250))
    side = rng.choice([B, A], len(at)).astype(np.int8)
    touch = np.where(side == B, px[at, 0], px[at, 1])
    price = touch - side * 100 * rng.integers(-1, 3, len(at))  # improve, join, or sit deeper
    qty = np.where(np.arange(len(at)) % 2 == 0, 1, rng.integers(100, 900, len(at)))
    probe, real = both_worlds(cmds, tape, t_all[at], side, price, qty)
    filled = exact_full = big = 0
    for i, (placed, first, full, q) in enumerate(real):
        if probe["reason"][i] == 254:
            assert not placed  # both worlds reject a crossing post-only order
            continue
        assert placed
        assert probe["ts_first"][i] == first, i
        if qty[i] == 1:
            assert probe["ts_full"][i] == full and probe["filled"][i] == q
        elif first:
            big += 1
            exact_full += probe["ts_full"][i] == full
        filled += first > 0
    assert filled >= 120
    assert exact_full / max(1, big) > 0.8  # larger orders: nearly always identical too
