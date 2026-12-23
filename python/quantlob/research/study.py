"""One complete, honest study of a dataset.

    calibrate + sweep on TRAIN -> choose on VALIDATION -> freeze -> open the locked TEST window once
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np

from .. import _core
from ..config import FEES, base_config, latency, merge
from ..data.adapters import load_dataset
from ..data.dataset import SEC, Dataset
from ..data.markets import trading_window
from ..metrics import bucket_pnl, markouts, net_curve
from ..sim import run, run_many
from . import analysis, probes, signals
from .baseline import baseline_configs
from .calibration import apply, calibrate
from .experiments import ROOT, Registry, engine_version, load_study
from .live import LiveJournal, shadow_validation
from .strategies import points
from .sweep import CRITERIA, neighborhood, rank, summarize, sweep
from .validation import Split, TestLock, deflated_sharpe
from .walkforward import roll_forward, walk_forward

FAMILIES = ("fixed", "avellaneda_stoikov", "inventory_aware", "signal")
HOUR = 3600 * SEC


def clean(x):
    """JSON-safe copy: numpy -> python, NaN/inf -> None."""
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, np.ndarray):
        return clean(x.tolist())
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return float(x) if np.isfinite(x) else None
    return x


def all_markouts(r) -> dict:
    f = r.fills
    mk = f["maker"] == 1
    return dict(all=markouts(r, mk), buy=markouts(r, mk & (f["side"] > 0)), sell=markouts(r, mk & (f["side"] < 0)), aggressive=markouts(r, ~mk))


def curve(r, every_s: int = 15) -> dict:
    ts, net = net_curve(r)
    e = r.equity
    # Rows after the final flattening only follow prices for the last markouts.
    done = max(r.t1, int(r.fills["ts"].max())) if len(r.fills) else r.t1
    n = min(len(ts), int(np.searchsorted(ts, done, side="right")) + 1)
    k = np.unique(np.concatenate([np.arange(0, n, every_s), [n - 1]]))
    tv = r.instrument.tick_value
    return dict(t=((ts[k] - r.t0) / 6e10).round(3), net=net[k].round(4), pos=(e["pos"][k] / r.instrument.qty_scale), mid=(e["mid"][k] * tv).round(6),
                reservation=np.where((e["reservation"][k] > 0) & (ts[k] < r.t1), e["reservation"][k] * tv, np.nan).round(6), alpha=e["alpha"][k].round(4), sigma=e["sigma"][k].round(4))


def settings(ds: Dataset) -> dict:
    """Instrument-specific sizing and costs. Everything else is shared by all datasets."""
    if ds.instrument.unit == "coins":
        ts, px, _ = _core.book_series(ds.events, 1, 60 * SEC)
        price = float(np.median(px[:, 0][px[:, 0] > 0])) / ds.instrument.price_scale
        lot = int(round(1000 / price * ds.instrument.qty_scale))  # about $1,000 per quote
        return dict(quote=lot, max_pos=10 * lot, fees="crypto_mid",
                    schedules=("zero", "crypto_best", "crypto_mid", "crypto_retail"), min_fills=20, wf=(1500, 600))
    return dict(quote=100, max_pos=1000, fees="nasdaq_base", schedules=("zero", "nasdaq_no_rebate", "nasdaq_base", "nasdaq_top_tier"), min_fills=100, wf=(1500, 600) if ds.synthetic else (3600, 900))


def select(dev, base: dict, train: tuple[int, int], validation: tuple[int, int], min_fills: int, size: str = "full", light: bool = False, say=lambda s: None) -> dict:
    """Calibrate and search on `train`, choose on `validation`. Shortlist by train score blended with its neighborhood (plateaus
    beat peaks), then rank the shortlist on validation."""
    cal = calibrate(dev, *train, check=None if light else validation, light=light)
    base = apply(base, cal)
    say(f"calibrated: A={cal['intensity']['A']:.3g} k={cal['intensity']['k']:.3g}")
    pts = points(cal, size)
    rows = sweep(dev, base, pts, *train, min_fills=min_fills)
    neighborhood(rows)
    ranked = [r for r in rows if r["score"] is not None]
    say(f"sweep: {len(pts)} configurations, {len(ranked)} traded enough to rank")
    chosen, val_rows = {}, []
    for fam in FAMILIES:
        mine = sorted((r for r in ranked if r["strategy"] == fam), key=lambda r: -(r["score"] + r["neighbor_score"]))[:12]
        if not mine:
            mine = sorted((r for r in rows if r["strategy"] == fam), key=lambda r: -r["maker_fills"])[:1]
        val_rows += [dict(train=r, strategy=fam, params=r["params"], override=r["override"]) for r in mine]
    vs = run_many(dev, [merge(base, v["override"]) for v in val_rows], *validation, keep=summarize)
    for v, m in zip(val_rows, vs):
        v |= m
    rank(val_rows, min_fills=max(10, min_fills // 4))
    combined = lambda v: (v["score"] if v["score"] is not None else -1) + (v["train"]["score"] or 0)  # noqa: E731
    for fam in FAMILIES:
        chosen[fam] = max((v for v in val_rows if v["strategy"] == fam), key=combined)
    return dict(cal=cal, base=base, points=pts, ranked=ranked, chosen=chosen, primary=max(chosen, key=lambda f: combined(chosen[f])))


def destination(dry_run: bool, out: Path | None = None) -> Path:
    """Where a study is stored. A rehearsal never shares a folder with real results, so it cannot overwrite them."""
    return Path(out) if out else ROOT / "results" / "rehearsal" if dry_run else ROOT / "results"


def run_study(name: str, latency_ms: float = 1.0, dry_run: bool = False, out: Path | None = None, registry: Registry | None = None, log=print) -> dict:
    clock = time.time()
    say = lambda s: log(f"[{name}] {time.time() - clock:5.1f}s {s}", flush=True)  # noqa: E731
    full = load_dataset(name)
    cfg0 = settings(full)
    days: list[tuple[int, int]] = []  # traded part of every development session, when there are several
    if hasattr(full, "days"):
        days = [trading_window(full, i) for i in range(len(full.days))]
        if dry_run:
            full, days = full.before(days[-1][0]), days[:-1]
        t0, t1 = days[-3][0], days[-1][1]
    elif full.instrument.unit == "coins" or full.synthetic:
        t0, t1 = full.t0 + 600 * SEC, full.t1 - 120 * SEC
    else:
        t0, t1 = int(9.75 * HOUR), int(15.75 * HOUR)  # skip the open and the close
    split = Split.by_session(days[-3:]) if days else Split.by_fraction(t0, t1)
    if dry_run and not days:  # rehearse the whole pipeline on development data; the real test window stays untouched
        full = split.development(full)
        split = Split.by_fraction(t0, split.validation[1])
    dev = split.development(full)
    base = base_config(dev, **{"latency": latency(latency_ms), "fees": FEES[cfg0["fees"]], "strategy.quote_qty": cfg0["quote"], "risk.max_pos": cfg0["max_pos"]})
    base["fees"] = dict(FEES[cfg0["fees"]])
    tv = full.instrument.tick_value

    # ---------------------------------------------------------------- train
    raw = base
    picked = select(dev, raw, split.train, split.validation, cfg0["min_fills"], say=say)
    cal, base, pts, ranked, chosen, primary = (picked[k] for k in ("cal", "base", "points", "ranked", "chosen", "primary"))
    table = signals.predictive_table(signals.panel(dev, *split.train, cal["features"]))
    say(f"chosen: {primary} {chosen[primary]['params']}")
    pr = merge(base, chosen[primary]["override"])
    pr_train, pr_val = run(dev, pr, *split.train), run(dev, pr, *split.validation)
    dsr = deflated_sharpe(bucket_pnl(pr_val), np.array([r["sharpe_session"] for r in ranked]) if ranked else np.zeros(2))

    # validation-window diagnostics that need no test data
    rebate = -base["fees"].get("maker_per_unit", 0) / tv - base["fees"].get("maker_bps", 0) * 1e-4 * float(pr_val.equity["mid"][0])
    qv = probes.queue_position_value(dev, *(split.validation if days else (split.train[0], split.validation[1])), rebate, every_s=2)
    real = probes.compare_with_real_orders(dev, *split.validation)
    out = destination(dry_run, out)
    out.mkdir(parents=True, exist_ok=True)
    journal = out / f"{name}_shadow_journal.csv"
    if journal.exists():
        journal.unlink()
    shadow = shadow_validation(dev, cal, *split.validation, journal=LiveJournal(journal))
    if days:
        wf = roll_forward(dev, raw, days[:-1], lambda tr, va: select(dev, raw, tr, va, cfg0["min_fills"], size="small", light=True), say)
    else:
        wf = walk_forward(dev, base, split.train[0], split.validation[1], *cfg0["wf"])
    thr = analysis.regime_thresholds(dev, *split.train)
    say(f"walk-forward: {len(wf['steps'])} steps, net {wf.get('net', 0):.2f}")

    # ----------------------------------------------- freeze and open the test
    frozen = {"primary": primary, "configs": {f: merge(base, chosen[f]["override"]) for f in FAMILIES}, "engine": engine_version()}
    if days:  # the untuned settings are frozen together with the chosen ones, before the test session is opened
        frozen["baseline"] = baseline_configs(base, cal)
    reg = registry or Registry()
    lock = TestLock(reg.root / "test_lock.json")

    def evaluate() -> dict:
        w = split.test
        res = dict(zip(FAMILIES, run_many(full, [frozen["configs"][f] for f in FAMILIES], *w)))
        p = res[primary]
        ids = {}
        if not dry_run:
            reg.record(dev, pr_train, "train", "primary strategy, in-sample", compact=bool(days))
            ids["validation"] = reg.record(dev, pr_val, "validation", "primary strategy, selection window", compact=bool(days))
            for f in FAMILIES:
                ids[f] = reg.record(full, res[f], "test", "locked test" + (" (primary)" if f == primary else ""), {"primary": f == primary}, compact=bool(days))
        untuned = {}
        if days:
            plain = dict(zip(FAMILIES, run_many(full, [frozen["baseline"][f] for f in FAMILIES], *w)))
            for f, r in plain.items():
                untuned[f] = dict(metrics=r.metrics, curve=curve(r), experiment=None if dry_run else reg.record(full, r, "test", "locked test, baseline settings", {"primary": False, "baseline": True}, compact=True))
        cap = analysis.capacity(full, pr, *w)
        return clean(dict(
            window=w, experiments=ids, **({"baseline": untuned} if days else {}), families={f: dict(metrics=r.metrics, curve=curve(r), params=chosen[f]["params"]) for f, r in res.items()},
            markouts=all_markouts(p), latency=analysis.latency_sensitivity(full, pr, *w), queue=analysis.queue_comparison(full, pr, *w),
            capacity=cap, regimes=analysis.regimes(full, p, thr), monte_carlo=analysis.monte_carlo(full, p),
            fees=analysis.fee_scenarios(p, {k: FEES[k] for k in cfg0["schedules"]}), dsr=deflated_sharpe(bucket_pnl(p), np.array([r["sharpe_session"] for r in ranked] or [0, 0]))))

    if dry_run:
        test = evaluate()
    else:
        test = lock.open(full, clean(frozen), split.test, evaluate, note=f"study {name}")
    say(f"{'rehearsal on development data' if dry_run else 'test window opened'}: net {test['families'][primary]['metrics']['pnl_net']:.2f}")

    slim = lambda r: {k: v for k, v in r.items() if k not in ("pnl_1min", "override", "train")}  # noqa: E731
    doc = clean(dict(
        name=name, dry_run=dry_run, created=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), engine=engine_version(),
        dataset=dict(source=full.source, sha=full.sha, events=len(full), synthetic=full.synthetic, instrument=asdict(full.instrument), quality=full.meta),
        split=asdict(split), days=getattr(full, "days", None), day_clock=full.instrument.unit != "coins", latency_ms=latency_ms, fee_schedule=cfg0["fees"], base=base, rebate_ticks=rebate, calibration=cal,
        signals=table, sweep=dict(n=len(pts), ranked=len(ranked), profitable_share=float(np.mean([r["pnl_net"] > 0 for r in ranked])) if ranked else None,
                                  criteria={k: dict(metric=m, weight=w, direction=s) for k, (m, w, s) in CRITERIA.items()}, rows=[slim(r) for r in ranked[:200]]),
        selection={f: dict(params=chosen[f]["params"], train=slim(chosen[f]["train"]), validation=slim(chosen[f])) for f in FAMILIES}, primary=primary,
        test_openings=[dict(opened=e["opened"], void=e.get("void"), net=e["result"]["families"][e["config"]["primary"]]["metrics"]["pnl_net"],
                            sharpe=e["result"]["families"][e["config"]["primary"]]["metrics"]["sharpe_session"], primary=e["config"]["primary"])
                       for e in lock.openings(full.sha, *split.test, full.name)] if not dry_run else [],
        validation=dict(metrics=pr_val.metrics, curve=curve(pr_val), dsr=dsr), train=dict(metrics=pr_train.metrics, curve=curve(pr_train)),
        queue_value=qv, real_orders=real, shadow=shadow, walk_forward=wf, regime_thresholds=thr, test=test))
    (out / f"{name}.json").write_text(json.dumps(doc))
    say("done")
    return doc


def recorded(eid: str) -> tuple[Registry, object]:
    """The registry that holds an experiment (the demo has its own) and the data it was made with."""
    if eid.startswith("DEMO"):
        from .demo import HOME, registry
        reg, home = registry(), HOME / "results"
    else:
        reg, home = Registry(), ROOT / "results"
    if eid not in reg.ids():
        raise KeyError(f"unknown experiment {eid}")
    name = reg.load(eid)["dataset"]["name"]
    ds = load_dataset(name.removesuffix("_dev"))
    if name.endswith("_dev"):  # recorded on development data: remove the test window again
        split = load_study(home / f"{ds.name}.json")["split"]
        ds = Split(*(tuple(split[k]) for k in ("train", "validation", "test"))).development(ds)
    return reg, ds


def reproduce(eid: str) -> dict:
    """Re-run a recorded experiment, of the demo registry too, from its stored configuration and compare every byte."""
    reg, ds = recorded(eid)
    return reg.reproduce(eid, ds)


def rerun(eid: str):
    """The complete result of an experiment that stored only fingerprints. Raises when it does not come out as recorded."""
    from ..regression import ARRAYS, fingerprint
    reg, ds = recorded(eid)
    e = reg.load(eid)
    r = run(ds, e["config"], *e["window"])
    now = fingerprint(r)
    if any(now[k] != e["digest"][k] for k in ARRAYS):
        raise AssertionError(f"{eid} does not reproduce")
    return r
