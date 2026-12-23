"""MODEL against OBSERVED. Did what the models say about the market come true?

Every forecast here is one that the strategies or the simulator really use. Its parameters were fitted on an earlier, separate window
(the training session of a study) and are applied unchanged to a later one: the validation session of the study, or a live session.
The locked test window is not touched. Nothing is fitted here, and nothing is chosen from the result.

    fill        P(an order that joins the best price is filled within 10 s), logistic model
    markout     value of that fill after 1 s, linear model
    capture     half the spread at the moment of the order, as earned by the fill
    volatility  the sigma that sets the width of every quote, against the next minute
    queue       how fast the queue ahead shrinks when only sizes are visible, against the real order-by-order queue
    signal      expected move of the mid after 1 s and 10 s
    spread      the usual spread, to which all distances are scaled

Intervals come from resampling whole minutes, because neighboring orders see the same market.
"""
from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from .. import _core
from ..data.dataset import SEC, Cut, Instrument
from ..published import study_file
from . import analysis, calibration, signals
from .probes import asof, mid_path, touch_probes

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "results" / "validation.json"
H_MS = (1, 5, 10, 50, 100, 500, 1000)
MODELS = {"fifo": 0, "probabilistic": 1, "depletion": 2, "conservative": 3}
FEW = 30  # below this many observations nothing is concluded


class Blocks:
    """Bootstrap over whole minutes: one set of weights for all averages of a window."""

    def __init__(self, ts: np.ndarray, t0: int, n: int = 400, seed: int = 0):
        self.block = ((ts - t0) // (60 * SEC)).astype(np.int64)
        self.k = int(self.block.max()) + 1 if len(ts) else 1
        used = np.unique(self.block)
        w = np.random.default_rng(seed).multinomial(max(1, len(used)), np.full(max(1, len(used)), 1 / max(1, len(used))), n)
        self.w = np.zeros((n, self.k))
        self.w[:, used] = w

    def interval(self, x: np.ndarray, m: np.ndarray) -> tuple[float | None, float | None]:
        """95% interval of the mean of x where m holds."""
        if m.sum() < FEW or len(np.unique(self.block[m])) < 5:
            return None, None
        s, c = np.bincount(self.block[m], x[m], self.k), np.bincount(self.block[m], minlength=self.k)
        d = self.w @ c
        v = (self.w @ s)[d > 0] / d[d > 0]
        return float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))


def score(pred: np.ndarray, real: np.ndarray, ts: np.ndarray, t0: int, buckets: int = 10, edges: np.ndarray | None = None) -> dict:
    """Error, bias, RMSE and calibration of a forecast. Error is forecast minus outcome."""
    ok = np.isfinite(pred) & np.isfinite(real)
    pred, real, ts = pred[ok].astype(float), real[ok].astype(float), ts[ok]
    n = len(pred)
    if n < FEW:
        return dict(n=n, enough=False)
    b, e = Blocks(ts, t0), pred - real
    lo, hi = b.interval(e, np.ones(n, bool))
    var = float(real.var())
    if edges is None:
        edges = np.unique(np.quantile(pred, np.linspace(0, 1, buckets + 1)))
    i = np.clip(np.searchsorted(edges, pred, side="right") - 1, 0, max(0, len(edges) - 2))
    rows = []
    for j in np.unique(i):
        m = i == j
        c = b.interval(real, m)
        rows.append(dict(predicted=float(pred[m].mean()), observed=float(real[m].mean()), n=int(m.sum()), lo=c[0], hi=c[1], bucket=int(j)))
    slope = float(np.cov(pred, real)[0, 1] / pred.var()) if pred.var() > 1e-18 else None
    return dict(n=n, enough=True, predicted=float(pred.mean()), observed=float(real.mean()), bias=float(e.mean()), bias_lo=lo, bias_hi=hi, rmse=float(np.sqrt((e**2).mean())), mae=float(np.abs(e).mean()),
                spread_of_outcomes=float(np.sqrt(var)), skill=1 - float((e**2).mean()) / var if var > 0 else None, slope=slope,
                correlation=float(np.corrcoef(pred, real)[0, 1]) if pred.std() > 1e-12 and real.std() > 1e-12 else None, rows=rows)


def probability(p: np.ndarray, hit: np.ndarray, ts: np.ndarray, t0: int) -> dict:
    """Calibration of a probability in ten fixed buckets, with Brier score and calibration errors."""
    s = score(p, hit, ts, t0, edges=np.linspace(0, 1, 11))
    if not s["enough"]:
        return s
    w = np.array([r["n"] for r in s["rows"]]) / s["n"]
    gap = np.array([abs(r["predicted"] - r["observed"]) for r in s["rows"]])
    base = s["observed"]
    return s | dict(brier=s["rmse"] ** 2, brier_of_the_average=base * (1 - base), ece=float((w * gap).sum()), worst_bucket=float(gap[w * s["n"] >= FEW].max(initial=0)))


def labels(ev: np.ndarray, ins: Instrument, t0: int, t1: int, thr: dict | None, ts: np.ndarray) -> dict[str, np.ndarray]:
    """Market regime of every moment, known before the minute began. Thresholds are those of the training window."""
    if not thr:
        return {}
    st = analysis.minute_state(Cut(ev, ins), t0, t1)
    m = np.minimum((ts - t0) // (60 * SEC), len(st["vol"]) - 1).astype(int) if len(st["vol"]) else None
    if m is None:
        return {}
    out = {}
    for name, (k, s) in analysis.REGIMES.items():
        x = st[k][m]
        out[name] = np.isfinite(x) & ((x > thr[k]) if s > 0 else (x <= thr[k]))
    return out


def fills_after(ev: np.ndarray, ins: Instrument, t0: int, t1: int, every_s: float) -> dict:
    """Value of a passive fill and of a market order after each horizon, in ticks, for orders placed on a fixed grid of moments."""
    r = touch_probes(Cut(ev, ins), t0, t1, every_s=every_s)
    mt, mm = mid_path(ev, ins.tick)
    px, f = r["price"] / ins.tick, r["filled_any"]
    r["passive"] = np.stack([np.where(f, r["side"] * (asof(mt, mm, r["ts_first"] + h * 1_000_000) - px), np.nan) for h in H_MS], 1)
    mid0 = asof(mt, mm, r["ts"])
    paid = mid0 + r["side"] * r["spread"] / 2  # a market order at the same moment pays the other side of the book
    r["aggressive"] = np.stack([r["side"] * (asof(mt, mm, r["ts"] + h * 1_000_000) - paid) for h in H_MS], 1)
    r["mid_path"] = mt, mm
    return r


def expectation(ev: np.ndarray, ins: Instrument, t0: int, t1: int, thr: dict, every_s: float = 1.0) -> dict:
    """What fills were worth on the training window: the forecast for later windows, per horizon, side, kind of order and regime."""
    r = fills_after(ev, ins, t0, t1, every_s)
    lab = labels(ev, ins, t0, t1, thr, r["ts"])
    cells = {"all": np.ones(len(r["ts"]), bool), "buy": r["side"] > 0, "sell": r["side"] < 0, **lab}
    mean = lambda x, m: [float(np.nanmean(x[m, j])) if np.isfinite(x[m, j]).sum() >= FEW else None for j in range(len(H_MS))]  # noqa: E731
    return dict(passive={k: mean(r["passive"], m) for k, m in cells.items()}, aggressive={k: mean(r["aggressive"], m) for k, m in cells.items()}, n=int(r["filled_any"].sum()), window=[int(t0), int(t1)])


def check(ev: np.ndarray, ins: Instrument, t0: int, t1: int, cal: dict, *, thr: dict | None = None, expected: dict | None = None, orders: bool = True, every_s: float = 1.0) -> dict:
    """All forecasts against [t0, t1]. `ev` needs some minutes before and 70 s after it. `orders`: single orders are visible, so the
    real queue is known. With sizes per price only, nobody can say whether an order would have been filled, and that is left out."""
    out: dict = dict(window=[int(t0), int(t1)], horizons_ms=list(H_MS), orders_visible=orders)
    metrics: dict = {}
    if orders and "fill_coef" in cal:
        r = fills_after(ev, ins, t0, t1, every_s)
        ts, f = r["ts"], r["filled_any"]
        p, hit = calibration.fill_probability(r, cal["fill_coef"]), f.astype(float)
        lab = labels(ev, ins, t0, t1, thr, ts)
        metrics["fill"] = probability(p, hit, ts, t0)
        out["fill"] = dict(all=metrics["fill"], side={k: probability(p[m], hit[m], ts[m], t0) for k, m in (("buy", r["side"] > 0), ("sell", r["side"] < 0))},
                           regime={k: probability(p[m], hit[m], ts[m], t0) for k, m in lab.items()}, queue_model={})
        ahead = r["ahead0"] > 0
        gone = lambda x: np.clip(np.where(x["filled_any"], 1.0, (x["exec_ahead"] + x["cancel_ahead"]) / np.maximum(x["ahead0"], 1e-9)), 0, 1)  # noqa: E731
        real = gone(r)
        for name, kind in MODELS.items():
            q = r if kind == 0 else touch_probes(Cut(ev, ins), t0, t1, every_s=every_s, kind=kind, phi=cal["phi"])
            g = q["filled_any"]
            out["fill"]["queue_model"][name] = dict(share=float(g.mean()), observed=float(f.mean()), agrees=float((g == f).mean()), false_fills=float((g & ~f).mean()), missed_fills=float((~g & f).mean()), n=len(g),
                                                    gone=float(gone(q)[ahead].mean()) if ahead.any() else None)
            if name == "depletion" and ahead.any():
                metrics["queue"] = score(gone(q)[ahead], real[ahead], ts[ahead], t0)
        metrics["markout"] = score(np.where(f, calibration.predict_markout(r, cal["markout_coef"]), np.nan), r["edge_1.0"], ts, t0)
        metrics["capture"] = score(np.where(f, r["spread"] / 2, np.nan), np.where(f, r["side"] * (r["mid_fill"] - r["price"] / ins.tick), np.nan), ts, t0)
        if expected:
            b = Blocks(ts, t0)
            cells = {"all": np.ones(len(ts), bool), "buy": r["side"] > 0, "sell": r["side"] < 0, **lab}
            table = {}
            for kind in ("passive", "aggressive"):
                table[kind] = {}
                for name, m in cells.items():
                    rows = []
                    for j, h in enumerate(H_MS):
                        x = r[kind][:, j]
                        ok = m & np.isfinite(x)
                        want = (expected[kind].get(name) or [None] * len(H_MS))[j]
                        got = float(x[ok].mean()) if ok.sum() >= FEW else None
                        lo, hi = b.interval(np.nan_to_num(x), ok)
                        rows.append(dict(ms=h, expected=want, observed=got, error=want - got if want is not None and got is not None else None, lo=lo, hi=hi, n=int(ok.sum())))
                    table[kind][name] = rows
            out["markout"] = table | dict(expected_from=expected["window"])
    # --- what needs no order of ours
    feats = cal.get("features") or dict(windows=[10, 50, 100, 500])
    pan = signals.panel(Cut(ev, ins), t0, t1, feats, horizons_s=(1.0, 10.0), every_s=1.0)
    ts, mid = pan["ts"], pan["mid"]
    d = np.diff(mid)
    cs = np.r_[0.0, np.cumsum(np.nan_to_num(d) ** 2)]
    k = np.arange(0, max(0, len(mid) - 61), 10)
    if len(k):
        metrics["volatility"] = score(pan["x"][k, signals.NAMES.index("vol")], np.sqrt((cs[k + 60] - cs[k]) / 60), ts[k], t0)
    for h in ("1.0", "10.0"):
        w = (cal.get("alphas") or {}).get(h, {}).get("weights")
        if w:
            a = sum(v * pan["x"][:, signals.NAMES.index(m)] for m, v in w.items())
            metrics[f"signal_{h.split('.')[0]}s"] = score(np.asarray(a, float), pan["y"][float(h)], ts, t0)
    usual = (cal.get("intensity") or {}).get("median_spread")
    if usual:
        x = pan["x"][:, signals.NAMES.index("spread")]
        s = score(np.full(len(x), float(usual)), x, ts, t0)
        if s["enough"]:  # the forecast is a median, so it is held against the median of what came, not against its mean
            minute = (ts - t0) // (60 * SEC)
            m = np.array([np.median(x[minute == i]) for i in np.unique(minute)])
            draws = np.median(np.random.default_rng(0).choice(m, (400, len(m))), 1) if len(m) >= 5 else None
            s |= dict(observed=float(np.median(x)), bias=float(usual) - float(np.median(x)), bias_lo=None if draws is None else float(usual - np.percentile(draws, 97.5)), bias_hi=None if draws is None else float(usual - np.percentile(draws, 2.5)), mean=float(x.mean()), rows=[])
        metrics["spread"] = s
    return out | dict(metrics=metrics)


def study(name: str) -> dict:
    """Models of a study, fitted on its training session, against its validation session."""
    from ..data.adapters import load_dataset
    from .experiments import ROOT as home, load_study
    doc, ds = load_study(home / "results" / f"{name}.json"), load_dataset(name)
    (a0, a1), (b0, b1) = doc["split"]["train"], doc["split"]["validation"]
    ins, thr = ds.instrument, doc["regime_thresholds"]
    coins = ins.unit == "coins"
    every = 1.0
    exp = expectation(ds.window(a0, a1, warmup_s=600, tail_s=70), ins, a0, a1, thr, every)
    out = check(ds.window(b0, b1, warmup_s=600, tail_s=70), ins, b0, b1, doc["calibration"], thr=thr, expected=exp, every_s=every)
    return out | dict(name=name, symbol=ins.symbol.upper(), kind="recorded", coins=coins, fitted_on=[int(a0), int(a1)], expected=exp, day=doc["dataset"].get("day"), engine=_core_version(), sha=doc["dataset"]["sha"])


def _core_version() -> str:
    from .experiments import engine_version
    return engine_version()


def session(s, home: Path = ROOT) -> dict | None:
    """The same for a recorded live session: models of the study of that market, observed live, days or weeks later."""
    ds, i = s.dataset, s.info
    ev, ins = ds.events, ds.instrument
    t0, t1 = max(int(i["cut"]), int(ev["ts"][0]) + 60 * SEC), int(ev["ts"][-1]) - 70 * SEC
    if t1 - t0 < 60 * SEC:
        return dict(note="shorter than three minutes: nothing can be concluded", metrics={})
    name = f"{i['venue']}_{i['symbol'].lower()}"
    p = study_file(name) if home == ROOT else home / "results" / f"{name}.json"
    orders = i.get("level") == "L3"
    if not p.exists():
        half = (t0 + t1) // 2
        x = check(ev, ins, t0, half, {}, orders=False)
        spr = _core.feature_series(ev, dict(windows=[10, 50, 100, 500]), ins.tick, t0, half, SEC)[2][:, signals.NAMES.index("spread")]
        out = check(ev, ins, half, t1, dict(intensity=dict(median_spread=float(np.median(spr)))), orders=False)
        return out | dict(name=s.id, symbol=ins.symbol, kind="live", fitted_on=[int(t0), int(half)], note="No study of this market. The usual spread comes from the first half of the session. " + PRICE_LEVELS, first_half=x["metrics"])
    doc = json.loads(p.read_text())
    known = json.loads((home / "results/validation.json").read_text())["markets"] if (home / "results/validation.json").exists() else {}
    exp = known.get(p.stem, {}).get("expected")
    out = check(ev, ins, t0, t1, doc["calibration"], thr=doc["regime_thresholds"], expected=exp, orders=orders)
    return out | dict(name=s.id, symbol=ins.symbol, kind="live", fitted_on=doc["split"]["train"], note="" if orders else PRICE_LEVELS)


PRICE_LEVELS = "This exchange publishes sizes per price. Whether an order would have been filled, and how its queue moved, cannot be observed there, so those forecasts are not judged."


def run(names: list[str] | None = None, workers: int = 3) -> dict:
    """All studies. Writes results/validation.json."""
    from .experiments import load_study
    if not names:
        names = [p.stem for p in sorted((ROOT / "results").glob("*_*.json")) if p.stem.split("_")[0] in ("itch", "lobster", "bitstamp") and not load_study(p).get("dry_run")]
    old = json.loads(OUT.read_text())["markets"] if OUT.exists() else {}
    size = lambda n: max((f.stat().st_size for f in (ROOT / "data/normalized").glob(f"{n}*.npy")), default=0)  # noqa: E731
    with ProcessPoolExecutor(workers) as ex:
        for n, x in zip(names := sorted(names, key=size), ex.map(study, names)):
            old[n] = x
            m = x["metrics"]
            print(f"{n:18s} fill: said {m['fill']['predicted']:.3f}, was {m['fill']['observed']:.3f}, Brier {m['fill']['brier']:.3f} (average alone {m['fill']['brier_of_the_average']:.3f})   volatility: said {m['volatility']['predicted']:.2f}, was {m['volatility']['observed']:.2f}", flush=True)
    from .study import clean
    OUT.write_text(json.dumps(clean(dict(markets={k: old[k] for k in sorted(old)}, engine=_core_version(), horizons_ms=list(H_MS))), indent=None, separators=(",", ":")))
    return old


__all__ = ["check", "expectation", "score", "probability", "study", "session", "run", "Cut", "Blocks", "H_MS"]
