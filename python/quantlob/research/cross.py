"""One question over all markets: does market-making behavior generalize, or does each market have its own?

Two kinds of strategy settings are kept apart everywhere:
  BASELINE    the same untuned settings on every market (research/baseline.py)
  CALIBRATED  the settings each market's own study chose on its training and validation data
What-if runs use each market's VALIDATION window, which is development data. Locked test windows are only read from stored studies.

The behaviors that are tested, the tests and the thresholds of the answer are fixed below, not adjusted to results.
"""
from __future__ import annotations

import json
import time

import numpy as np
from scipy import stats

from .. import _core
from ..config import QUEUE_MODELS, STRATEGIES, latency, merge
from ..data.adapters import load_dataset
from ..data.dataset import SEC
from ..data.markets import Universe, trading_window
from ..data.sessions import day_of
from ..metrics import _block_index, bucket_pnl, markouts
from ..sim import RunResult, run_many
from . import probes
from .baseline import baseline_configs
from .experiments import ROOT, engine_version, load_study
from .fingerprint import adverse_map, fingerprint, liquidity_scores
from .lab import _scaled
from .study import FAMILIES, clean
from .validation import Split

LATENCIES = (0, 1, 2, 5, 10, 25, 50, 100, 250)
QUEUES = ("fifo", "depletion", "probabilistic", "conservative", "naive")
SCALES = {"spread": (0.5, 1, 2), "quote_size": (0.5, 1, 2, 5), "inventory_limit": (0.25, 1, 4), "impact": (0, 1, 4)}
FEE_RATES = (0.0, 0.0001, 0.0002, 0.0004, 0.0006, 0.0008, 0.0010)  # of traded value, on every fill. SCENARIOS, not fees of any venue
CAPITAL_LEVELS = (1e3, 5e3, 1e4, 5e4, 1e5, 5e5, 1e6, 5e6)
KEEP = ("pnl_net", "pnl_gross", "pnl_spread_capture", "pnl_adverse_selection", "pnl_inventory", "pnl_slippage", "pnl_impact", "pnl_fees", "sharpe_session", "sharpe_lo", "sharpe_hi",
        "max_drawdown", "fill_rate", "maker_fills", "taker_fills", "quotes", "volume", "participation", "adverse_selection_ticks", "half_spread_captured_ticks", "realized_half_spread_ticks",
        "time_to_fill_median_s", "inventory_std", "inventory_max")
MIN_FILLS = 20


# ------------------------------------------------------------- one market
def value_weighted(r: RunResult, block: int = 5, n: int = 1000) -> dict:
    """Net and gross P&L in basis points of traded value, with a block-bootstrap interval: comparable between a 38-dollar stock and a coin."""
    pnl = bucket_pnl(r)
    f, k = r.fills, len(pnl)
    val = f["qty"] * f["price"] * r.instrument.tick_value / r.instrument.qty_scale
    m = np.clip((f["ts"] - r.t0) // (60 * SEC), 0, k - 1).astype(int)
    v = np.bincount(m, val, k)
    total = float(v.sum())
    out = dict(value=total, fee_rate_paid=float(-r.metrics["pnl_fees"] / total) if total else None)
    if len(f) < MIN_FILLS:
        return out | dict(net_bps=None, net_bps_lo=None, net_bps_hi=None)
    i = _block_index(k, block, n, 0)
    boot = 1e4 * pnl[i].sum(1) / np.maximum(v[i].sum(1), 1e-9)
    return out | dict(net_bps=float(1e4 * pnl.sum() / total), net_bps_lo=float(np.percentile(boot, 2.5)), net_bps_hi=float(np.percentile(boot, 97.5)))


def _keep(r: RunResult) -> dict:
    m = r.metrics
    return {k: m[k] for k in KEEP} | value_weighted(r)


def _full(r: RunResult) -> dict:
    """Base runs also keep markouts by side and the P&L path."""
    f, out = r.fills, _keep(r)
    out["pnl_1min"] = bucket_pnl(r).round(5)
    out["markouts"] = {n: markouts(r, m, n_boot=200) for n, m in (("passive buy", (f["maker"] == 1) & (f["side"] > 0)), ("passive sell", (f["maker"] == 1) & (f["side"] < 0)), ("aggressive buy", (f["maker"] == 0) & (f["side"] > 0)), ("aggressive sell", (f["maker"] == 0) & (f["side"] < 0))) if m.any()}
    return out


def scaled(cfg: dict, what: str, x) -> dict:
    if what == "latency":
        return merge(cfg, {"latency": latency(x)})
    if what == "queue":
        return merge(cfg, {"queue.kind": QUEUE_MODELS[x]})
    return merge(cfg, _scaled(cfg, what, x))


def queue_dynamics(ds, t0: int, t1: int) -> dict:
    """One virtual order at each best price every few seconds, held for a minute: how queues move, independent of any strategy."""
    n = (t1 - t0) / SEC
    p = probes.touch_probes(ds, t0, t1, every_s=max(2.0, n / 5000), qty=max(1, int(ds.instrument.qty_scale * 1e-3)) if ds.instrument.unit == "coins" else 100, horizon_s=60.0)
    f = p["filled_any"]
    wait = (p["ts_first"] - p["ts"])[f] / SEC
    gone = p["exec_ahead"].sum() + p["cancel_ahead"].sum()
    q = ds.instrument.qty_scale
    curve = [dict(s=h, p=float((f & ((p["ts_first"] - p["ts"]) <= h * SEC)).mean())) for h in (0.1, 0.5, 1, 2, 5, 10, 20, 30, 60)]
    return dict(n=len(f), ahead_median=float(np.median(p["ahead0"]) / q), ahead_pct=[float(v / q) for v in np.percentile(p["ahead0"], (10, 25, 50, 75, 90))], fill_prob=float(f.mean()), fill_curve=curve,
                time_to_fill_s=float(np.median(wait)) if f.any() else None, wait_pct=[float(v) for v in np.percentile(wait, (10, 25, 50, 75, 90))] if f.any() else None,
                executed_share=float(p["exec_ahead"].sum() / gone) if gone else None, cancelled_ahead=float(p["cancel_ahead"].mean() / q), executed_ahead=float(p["exec_ahead"].mean() / q),
                partial_share=float((f & ~p["filled_full"]).sum() / max(1, f.sum())), edge_1s_ticks=float(np.nanmean(p["edge_1.0"])) if "edge_1.0" in p and f.any() else None)


def value_of(dev, doc: dict) -> float | None:
    """Traded value of the chosen strategy on the validation window, to express its re-runs in basis points."""
    w = doc["split"]["validation"]
    m = doc["selection"][doc["primary"]]["validation"]
    ts, px, _ = _core.book_series(dev.window(*w), 1, 60 * SEC)
    ok = (px[:, 0] > 0) & (px[:, 1] > 0)
    return m["volume"] * float(np.median((px[ok, 0] + px[ok, 1]) / 2)) / dev.instrument.price_scale or None


def market_study(name: str, log=print) -> dict:
    """Everything the comparison needs from one market, on its validation window."""
    t = time.time()
    doc, full = load_study(ROOT / "results" / f"{name}.json"), load_dataset(name)
    split = Split(*(tuple(doc["split"][k]) for k in ("train", "validation", "test")))
    dev, w, ins = split.development(full), split.validation, full.instrument
    ev = dev.window(*w)
    cal, base = doc["calibration"], doc["base"]
    cfgs = baseline_configs(base, cal)
    cap = doc["test"]["capacity"]
    plan = [((f, "base", 0), c) for f, c in cfgs.items()]
    for f, c in cfgs.items():
        plan += [((f, "latency", x), scaled(c, "latency", x)) for x in LATENCIES] + [((f, "queue", x), scaled(c, "queue", x)) for x in QUEUES]
        plan += [((f, k, x), scaled(c, k, x)) for k, v in SCALES.items() for x in v]
        for x in CAPITAL_LEVELS:
            lim = max(1, int(x / cap["price"] * ins.qty_scale))
            plan.append(((f, "capacity", x), merge(c, {"strategy.quote_qty": max(1, int(0.1 * lim)), "risk.max_pos": lim, "risk.emergency_pos": 0})))
    res = run_many(dev, [c for _, c in plan], *w, keep=lambda r: _full(r))
    runs: dict = {}
    for (f, kind, x), r in zip((k for k, _ in plan), res):
        if kind == "base":
            runs.setdefault(f, {})["base"] = r
        else:
            runs[f].setdefault(kind, []).append({"x": x} | {k: v for k, v in r.items() if k not in ("pnl_1min", "markouts")})
    for f in FAMILIES:
        b = runs[f]["base"]
        before = b["pnl_net"] - b["pnl_fees"]  # P&L without the assumed schedule
        runs[f]["fees"] = [dict(x=x, pnl_net=before - x * b["value"]) for x in FEE_RATES]
        runs[f]["fee_breakeven"] = before / b["value"] if b["value"] > 0 else None
    # settings that the market's own study chose, on the same window
    sel = doc["selection"]
    test = {f: {k: x["metrics"][k] for k in KEEP} for f, x in doc["test"]["families"].items()}
    out = dict(name=name, study=doc["created"], window=list(w), engine=engine_version(), print=fingerprint(ev, ins, *w), adverse=adverse_map(ev, ins, *w), queue=queue_dynamics(dev, *w), baseline=runs,
               calibrated=dict(validation={f: {k: sel[f]["validation"].get(k) for k in KEEP if k in sel[f]["validation"]} for f in FAMILIES}, test=test, primary=doc["primary"], value=value_of(dev, doc),
                               params={f: sel[f]["params"] for f in FAMILIES}),
               baseline_test={f: {k: x["metrics"][k] for k in KEEP} for f, x in doc["test"].get("baseline", {}).items()}, queue_value=doc["queue_value"]["rows"], price_step=cal["price_step"], fee_schedule=doc["fee_schedule"],
               days=doc.get("days"), walk_forward=dict(net=doc["walk_forward"].get("net"), sharpe=doc["walk_forward"].get("sharpe_session"), steps=len(doc["walk_forward"]["steps"]), positive=doc["walk_forward"].get("positive_steps")))
    out["regimes"] = doc["test"]["regimes"]
    if hasattr(full, "days"):  # the same description for every session: is a market the same market tomorrow?
        out["day_prints"] = {}
        for i, d in enumerate(full.days):
            z = trading_window(full, i)
            f = fingerprint(full.window(*z), ins, *z)
            out["day_prints"][d] = {k: v for k, v in f.items() if k not in ("profile", "counts", "spread_hist")}
        out["rolls"] = [dict(day=day_of(x["test"][0]), net=x["net"], sharpe=x["sharpe"], fills=x["fills"], strategy=x["strategy"], train_net=x["train_net"], validation_net=x.get("validation_net"), as_ticks=x["as_ticks"], fill_rate=x.get("fill_rate"), A=x["A"], k=x["k"], params=x["params"])
                        for x in doc["walk_forward"]["steps"]]
        m = doc["test"]["families"][doc["primary"]]["metrics"]
        out["rolls"].append(dict(day=day_of(split.test[0]), net=m["pnl_net"], sharpe=m["sharpe_session"], fills=m["maker_fills"], strategy=doc["primary"], train_net=sel[doc["primary"]]["train"]["pnl_net"], validation_net=sel[doc["primary"]]["validation"]["pnl_net"],
                                 as_ticks=m["adverse_selection_ticks"], fill_rate=m["fill_rate"], A=cal["intensity"]["A"], k=cal["intensity"]["k"], params=sel[doc["primary"]]["params"], locked=True))
    log(f"[{name}] {time.time() - t:5.1f}s {len(plan)} runs", flush=True)
    return clean(out)


def monte_carlo(name: str, m: dict) -> dict | None:
    """Spread of the 500 re-runs of a market's laboratory, if it has one."""
    lab = ROOT / "results/lab" / f"{name}.json"
    if not lab.exists():
        return None
    mc, f = json.loads(lab.read_text())["monte_carlo"], m["calibrated"]["primary"]
    return dict(n=mc["n"], strategy=f, pct={k: [float(v) for v in np.percentile(np.array(x, float), (5, 25, 50, 75, 95))] for k, x in mc["stats"].items()},
                loss=float((np.array(mc["stats"]["pnl_net"], float) < 0).mean()), value=m["calibrated"]["value"])


# ------------------------------------------------ settings moved between markets
def transfer(names: list[str], docs: dict[str, dict], log=print) -> dict:
    """The configuration chosen on market A, run on market B (validation window). Risk aversion and spreads are carried over in
    units of the usual price step, so a setting means the same thing on a one-tick and on a thousand-tick market."""
    def carry(a: dict, b: dict) -> tuple[str, dict]:
        f, p = a["primary"], dict(a["selection"][a["primary"]]["params"])
        s = b["calibration"]["price_step"] / a["calibration"]["price_step"]
        for k in ("gamma",):
            if k in p:
                p[k] /= s
        if "base_half_spread" in p:
            p["base_half_spread"] *= s
        return f, p
    from .calibration import signal_strategy
    net = {}
    for b in names:
        t, db = time.time(), docs[b]
        full = load_dataset(b)
        split = Split(*(tuple(db["split"][k]) for k in ("train", "validation", "test")))
        dev = split.development(full)
        cf = []
        for a in names:
            f, p = carry(docs[a], db)
            if f == "signal":
                q = {k: p[k] for k in ("gamma", "spread_mult", "hysteresis", "size_coef")}
                st = signal_strategy(db["calibration"], p["alpha_h"], p["alpha_scale"], inv_target_coef=0.5, inv_target_max=1.0, **q)
            else:
                st = dict(kind=STRATEGIES[f], **p)
            cf.append(merge(db["base"], {"strategy": st}))
        net[b] = run_many(dev, cf, *split.validation, keep=lambda r: {"pnl_net": r.metrics["pnl_net"], "sharpe": r.metrics["sharpe_session"], "fills": r.metrics["maker_fills"]} | value_weighted(r))
        log(f"[transfer to {b}] {time.time() - t:5.1f}s", flush=True)
    return dict(names=names, bps=[[net[b][i]["net_bps"] for b in names] for i in range(len(names))], sharpe=[[net[b][i]["sharpe"] for b in names] for i in range(len(names))],
                fills=[[net[b][i]["fills"] for b in names] for i in range(len(names))])


# ------------------------------------------------------------- the question
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    p = k / n
    d = 1 + z * z / n
    c, h = (p + z * z / 2 / n) / d, z * np.sqrt(p * (1 - p) / n + z * z / 4 / n / n) / d
    return float(max(0, c - h)), float(min(1, c + h))


def bh(p: list[float], q: float = 0.1) -> list[bool]:
    """Benjamini-Hochberg: which of many correlations survive when the share of false discoveries is held at q."""
    o = np.argsort(p)
    ok, n = np.zeros(len(p), bool), len(p)
    k = max((i + 1 for i, j in enumerate(o) if p[j] <= q * (i + 1) / n), default=0)
    ok[o[:k]] = True
    return ok.tolist()


GENERAL, SPECIFIC = 0.80, 0.60  # share of markets that must show a behavior for "general", and below which it is "market-specific"
OUTCOMES = {"net_bps": "Net P&L, bps of traded value", "fill_rate": "Fill rate", "adverse_bps": "Adverse selection, bps", "capture_bps": "Spread capture, bps", "latency_cost_bps": "Cost of 50 ms, bps", "queue_illusion_bps": "Naive queue overstatement, bps"}
DRIVERS = {"spread_ticks": "Spread, ticks", "spread_bps": "Spread, bps", "depth_touch_usd": "Depth at the best price, USD", "vol_1m_bps": "Volatility, bps per minute", "trades_per_min": "Trades per minute", "cancel_add": "Cancels per new order",
           "ofi_r2": "Price moves explained by order flow", "price": "Price, USD"}


def outcomes(m: dict, f: str) -> dict:
    """The numbers of one strategy on one market that the comparison looks at."""
    b = m["baseline"][f]
    x, px = b["base"], m["print"]["price"]
    tick_bps = 1e4 / px * (m["print"]["spread_bps"] / 1e4 * px / max(m["print"]["spread_ticks"], 1e-9))
    lat = {r["x"]: r for r in b["latency"]}
    q = {r["x"]: r for r in b["queue"]}
    diff = lambda a, c: None if a["net_bps"] is None or c["net_bps"] is None else a["net_bps"] - c["net_bps"]  # noqa: E731
    return dict(net_bps=x["net_bps"], fill_rate=x["fill_rate"], adverse_bps=None if x["adverse_selection_ticks"] is None else x["adverse_selection_ticks"] * tick_bps,
                capture_bps=None if x["half_spread_captured_ticks"] is None else x["half_spread_captured_ticks"] * tick_bps, latency_cost_bps=diff(lat[0], lat[50]), queue_illusion_bps=diff(q["naive"], q["fifo"]))


def behaviors(ms: list[dict]) -> list[dict]:
    """Yes/no questions per market. A market without enough fills to tell is counted as unknown, not as a no."""
    out = []

    def ask(key: str, text: str, test) -> None:
        v = {m["name"]: test(m) for m in ms}
        known = [x for x in v.values() if x is not None]
        k, n = sum(known), len(known)
        lo, hi = wilson(k, n) if n else (0.0, 1.0)
        share = k / n if n else None
        # "general" may also mean that a behavior is absent almost everywhere
        grade = "UNKNOWN" if n < 5 else "GENERAL" if max(share, 1 - share) >= GENERAL else "MARKET-SPECIFIC" if max(share, 1 - share) < SPECIFIC else "MIXED"
        out.append(dict(key=key, text=text, yes=k, known=n, share=share, lo=lo, hi=hi, p=float(stats.binomtest(k, n).pvalue) if n else None, grade=grade, per={a: b for a, b in v.items()}))
    F = "fixed"
    base = lambda m, f=F: m["baseline"][f]["base"]  # noqa: E731
    enough = lambda x: x["maker_fills"] >= MIN_FILLS  # noqa: E731
    ask("adverse", "After a passive fill the price moves against the market maker within one second", lambda m: base(m)["adverse_selection_ticks"] < 0 if enough(base(m)) else None)
    ask("spread_short", "The captured spread does not cover that move", lambda m: base(m)["realized_half_spread_ticks"] < 0 if enough(base(m)) else None)
    ask("real_adverse", "Real resting orders lose to the aggressor as well: the realized spread after one second is negative", lambda m: m["adverse"]["rows"][-1]["realized_spread"] < 0 if m["adverse"].get("rows") else None)
    ask("queue_front", "The front of the queue is worth more than the back", lambda m: m["queue_value"][0]["net_ticks"] > m["queue_value"][-1]["net_ticks"] if m["queue_value"][-1]["n"] and m["queue_value"][-1]["net_ticks"] is not None and m["queue_value"][0]["net_ticks"] is not None else None)

    def naive(m):
        q = {r["x"]: r for r in m["baseline"][F]["queue"]}
        return q["naive"]["pnl_net"] > q["fifo"]["pnl_net"] if enough(q["fifo"]) else None
    ask("naive", "A backtest that ignores the queue reports more profit", naive)

    def slow(m):
        x = {r["x"]: r for r in m["baseline"][F]["latency"]}
        return x[250]["pnl_net"] < x[0]["pnl_net"] if enough(x[0]) else None
    ask("latency", "250 ms of delay earn less than none", slow)
    ask("signal", "Reading order flow reduces adverse selection against fixed quoting", lambda m: base(m, "signal")["adverse_selection_ticks"] > base(m)["adverse_selection_ticks"] if enough(base(m)) and enough(base(m, "signal")) else None)
    ask("inventory", "Leaning against inventory lowers the spread of positions", lambda m: base(m, "inventory_aware")["inventory_std"] < base(m)["inventory_std"] if enough(base(m)) and enough(base(m, "inventory_aware")) else None)
    ask("loses", "The untuned fixed quoter loses money after costs", lambda m: base(m)["pnl_net"] < 0 if enough(base(m)) else None)
    return out


def heterogeneity(ms: list[dict], f: str) -> dict:
    """Cochran's Q and I²: is the difference between markets larger than the noise inside each market?"""
    x = [m["baseline"][f]["base"] for m in ms]
    x = [r for r in x if r.get("net_bps") is not None and r["net_bps_hi"] > r["net_bps_lo"]]
    if len(x) < 3:
        return dict(n=len(x), i2=None, p=None)
    y, s = np.array([r["net_bps"] for r in x]), np.array([(r["net_bps_hi"] - r["net_bps_lo"]) / 3.92 for r in x])
    w = 1 / s**2
    mu = float((w * y).sum() / w.sum())
    q, k = float((w * (y - mu) ** 2).sum()), len(x)
    return dict(n=k, mean_bps=mu, q=q, i2=float(max(0, (q - (k - 1)) / q)) if q > 0 else 0.0, p=float(stats.chi2.sf(q, k - 1)), lo=float(y.min()), hi=float(y.max()), median=float(np.median(y)))


def drivers(ms: list[dict], f: str) -> list[dict]:
    """Rank correlation of market properties with outcomes over markets, permutation p-value, false discoveries controlled."""
    out, rng = [], np.random.default_rng(0)
    O = [outcomes(m, f) for m in ms]
    for d in DRIVERS:
        for o in OUTCOMES:
            xy = [(m["print"][d], r[o]) for m, r in zip(ms, O) if m["print"][d] is not None and r[o] is not None]
            if len(xy) < 8 or any(len(set(v)) < 2 for v in zip(*xy)):  # too few markets, or a property that does not vary
                out.append(dict(driver=d, outcome=o, n=len(xy), rho=None, p=None))
                continue
            a, b = (stats.rankdata(v) for v in zip(*xy))
            r = float(np.corrcoef(a, b)[0, 1])
            perm = np.array([np.corrcoef(a, rng.permutation(b))[0, 1] for _ in range(2000)])
            out.append(dict(driver=d, outcome=o, n=len(xy), rho=r, p=float((np.abs(perm) >= abs(r) - 1e-12).mean())))
    k = [r for r in out if r["p"] is not None]
    for r, ok in zip(k, bh([r["p"] for r in k])):
        r["survives"] = ok
    return out


def agreement(ms: list[dict]) -> dict:
    """Kendall's W: do markets put the four strategies in the same order (net P&L in bps)? 1 = always, 0 = no agreement."""
    M = [[m["baseline"][f]["base"].get("net_bps") for f in FAMILIES] for m in ms]
    M = [r for r in M if None not in r]
    if len(M) < 3:
        return dict(n=len(M), w=None, p=None)
    R = np.array([stats.rankdata([-v for v in r]) for r in M])
    m, k = R.shape
    s = float(((R.sum(0) - R.sum(0).mean()) ** 2).sum())
    w = 12 * s / (m**2 * (k**3 - k))
    return dict(n=m, w=float(w), p=float(stats.chi2.sf(m * (k - 1) * w, k - 1)), mean_rank=dict(zip(FAMILIES, R.mean(0).round(2).tolist())))


def edge_count(ms: list[dict]) -> dict:
    """How many markets show a profit that is distinguishable from zero, per strategy and kind of settings."""
    def tally(rows):
        c = dict(above=0, below=0, zero=0, few=0)
        for r in rows:
            c["few" if r["maker_fills"] < MIN_FILLS else "above" if r["sharpe_lo"] > 0 else "below" if r["sharpe_hi"] < 0 else "zero"] += 1
        return c
    return {f: dict(baseline=tally([m["baseline"][f]["base"] for m in ms]), test=tally([m["calibrated"]["test"][f] for m in ms])) for f in FAMILIES}


def answer(b: list[dict], het: dict, agree: dict, edges: dict, n: int) -> dict:
    """The rule. Mechanics generalize when most tested behaviors are GENERAL; results generalize when markets do not differ by more
    than their noise. The four combinations have fixed names."""
    known = [x for x in b if x["grade"] != "UNKNOWN"]
    g = sum(x["grade"] == "GENERAL" for x in known)
    mech = bool(known) and g / len(known) >= 2 / 3
    i2 = [h["i2"] for h in het.values() if h["i2"] is not None]
    med = float(np.median(i2)) if i2 else None
    same = med is not None and med < 0.5
    head = {(True, True): "IT GENERALIZES", (True, False): "THE MECHANICS GENERALIZE, THE RESULTS DO NOT", (False, True): "NO COMMON MECHANICS, SIMILAR RESULTS", (False, False): "IT IS SPECIFIC TO EACH MARKET"}[(mech, same)]
    up = sum(e["test"]["above"] for e in edges.values())
    tot = sum(sum(e["test"].values()) for e in edges.values())
    return dict(headline=head if len(known) >= 5 and i2 else "NOT ENOUGH MARKETS TO TELL", mechanics=mech, results=same, general=g, tested=len(known), median_i2=med, markets=n, profitable_tests=up, tests=tot)


def subsets(ms: list[dict]) -> list[dict]:
    """The same rule applied to fewer sessions: does the answer hang on markets that are counted twice, or on the coins? This was
    added after the answer was known. It cannot change it, only show how firmly it stands."""
    dated = lambda m: m["name"].startswith("itch")  # noqa: E731
    ticker = lambda m: m["name"].partition("_")[2].upper()  # noqa: E731
    new = {ticker(m) for m in ms if dated(m)}
    out = []
    for name, keep in (("each market once, its newest session", [m for m in ms if dated(m) or ticker(m) not in new]), ("the stocks of one day in December 2025", [m for m in ms if dated(m)])):
        if 5 <= len(keep) < len(ms):
            b, het = behaviors(keep), {f: heterogeneity(keep, f) for f in FAMILIES}
            out.append(dict(name=name) | answer(b, het, agreement(keep), edge_count(keep), len(keep)) | dict(grades={x["key"]: f"{x['yes']} of {x['known']}, {x['grade'].lower()}" for x in b}))
    return out


def assemble(ms: list[dict], trans: dict | None = None) -> dict:
    scores = liquidity_scores({m["name"]: m["print"] for m in ms})
    b = behaviors(ms)
    het = {f: heterogeneity(ms, f) for f in FAMILIES}
    ag, ed = agreement(ms), edge_count(ms)
    return dict(names=[m["name"] for m in ms], liquidity=scores, behaviors=b, heterogeneity=het, drivers={f: drivers(ms, f) for f in ("fixed", "signal")}, agreement=ag, edges=ed, answer=answer(b, het, ag, ed, len(ms)), subsets=subsets(ms),
                outcomes={m["name"]: {f: outcomes(m, f) for f in FAMILIES} for m in ms}, transfer=trans, labels=dict(outcomes=OUTCOMES, drivers=DRIVERS), thresholds=dict(general=GENERAL, specific=SPECIFIC, i2=0.5))


def studied() -> list[str]:
    """Every finished study of a real market. All of them, profitable or not."""
    u, out = Universe(), []
    for m in u.markets:
        for s in m.sources:
            if s != "demo" and (ROOT / "results" / f"{m.study_name(s)}.json").exists():
                out.append(m.study_name(s))
    return out


def run_cross(names: list[str] | None = None, log=print, fresh: bool = False) -> dict:
    folder = ROOT / "results/cross"
    folder.mkdir(parents=True, exist_ok=True)
    names = names or studied()
    docs = {n: load_study(ROOT / "results" / f"{n}.json") for n in names}
    ms = []
    for n in names:
        p = folder / f"{n}.json"
        m = json.loads(p.read_text()) if p.exists() and not fresh else {}
        if m.get("study") != docs[n]["created"] or not equivalent(m.get("engine")):  # stored results of this study and this engine are used again
            m = market_study(n, log)
        m["monte_carlo"] = monte_carlo(n, m)
        p.write_text(json.dumps(clean(m), separators=(",", ":")))
        ms.append(json.loads(p.read_text()))
    out = clean(assemble(ms, transfer(names, docs, log)))
    out |= dict(created=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), engine=engine_version())
    (folder / "summary.json").write_text(json.dumps(out, separators=(",", ":")))
    return out
