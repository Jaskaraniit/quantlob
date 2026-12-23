"""The whole C++ simulator against the independent Python engine: same fills, to the share."""
import pytest
from quantlob import _core
from quantlob.reference import RefSim

SEC = 10**9


def cpp(ev, half, qty, max_pos, t0, t1, feed, dec, entry, tick):
    cfg = dict(tick=tick, t_start=int(t0), t_end=int(t1), latency=dict(feed_ns=feed, decision_ns=dec, network_ns=entry, exchange_ns=0),
               strategy=dict(kind=0, base_half_spread=half, quote_qty=qty), risk=dict(max_pos=max_pos, flatten_grace_ns=0),
               impact=dict(eta=0.0))
    r = _core.simulate(ev, cfg, [SEC])
    f = r["fills"]
    f = f[f["maker"] == 1]
    return [(int(a), int(b), int(round(p * tick)), int(q)) for a, b, p, q in zip(f["ts"], f["side"], f["price"], f["qty"])], r


def ref(ev, half, qty, max_pos, t0, t1, feed, dec, entry, tick):
    return RefSim(tick, half, qty, max_pos, t0, t1, feed, dec, entry).run(ev)


@pytest.mark.parametrize("seed,half,lat", [(1, 0.5, 0), (2, 0.5, 5_000_000), (3, 1.5, 50_000_000), (4, 1.0, 300_000_000)])
def test_same_fills_on_synthetic(synth, seed, half, lat):
    _, ev = synth(seed=seed, n=40000, informed=0.3)
    a = (half, 200, 2000, ev["ts"][500], ev["ts"][-500], lat // 2, 0, lat // 2, 100)
    got, _ = cpp(ev, *a)
    want = ref(ev, *a)
    assert len(want) > 50
    assert got == want


@pytest.mark.parametrize("half,lat", [(0.5, 1_000_000), (1.5, 20_000_000)])
def test_same_fills_on_real_msft(msft, half, lat):
    t0 = msft.t0 + 1800 * SEC
    ev = msft.window(t0, t0 + 1200 * SEC, warmup_s=5, tail_s=1)
    a = (half, 100, 1000, t0, t0 + 1200 * SEC, lat // 2, 0, lat // 2, 100)
    got, _ = cpp(ev, *a)
    want = ref(ev, *a)
    assert len(want) >= 5
    assert got == want
