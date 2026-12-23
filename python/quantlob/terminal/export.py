"""The static build of the terminal.

index                universe, sessions, experiments, benchmark, tests, assumptions
watch                one-minute path of every market, for the command center
cross                the cross-market study
doc/<study>          study, robustness laboratory, verdict and data audit
session, exp, market, orders     see frames.py

Licensed order-level data enter this build only as one short window per market. The local server adds every other window and every
other installed session on request. No number is computed for show: series come from the C++ engine, results from the registry.
"""
from __future__ import annotations

import json
import shutil
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from .. import _core, about, published
from ..data.adapters import available
from ..data.catalog import catalog, center
from ..data.dataset import SEC
from ..data.markets import MISSING, Universe
from ..metrics import HORIZONS_MS, net_curve
from ..research import analysis
from ..research.demo import HOME as DEMO, NAME as DEMO_NAME, registry as demo_registry
from ..research.experiments import ROOT, Registry, engine_version
from ..research.fingerprint import fingerprint
from ..research.report import ASSUMPTIONS, gap_note, weaknesses
from ..research.study import FAMILIES, clean
from ..research.verdict import grade
from .frames import View, config_hash, home
from .pack import write_doc, write_pack

STATIC, SITE = Path(__file__).with_name("static"), ROOT / "terminal"
FREE_WINDOWS = 4  # event windows on disk per market whose data may be passed on
RESULTS = ("pnl_net", "pnl_gross", "pnl_spread_capture", "pnl_adverse_selection", "pnl_inventory", "pnl_slippage", "pnl_impact", "pnl_fees", "sharpe_session", "sharpe_lo", "sharpe_hi", "p_value", "max_drawdown",
           "quotes", "maker_fills", "taker_fills", "fill_rate", "partial_fill_rate", "cancel_rate", "reject_rate", "late_cancels", "quote_life_median_s", "time_to_fill_median_s", "queue_ahead_all", "queue_ahead_filled", "volume",
           "participation", "market_volume", "half_spread_captured_ticks", "effective_spread_ticks", "adverse_selection_ticks", "realized_half_spread_ticks", "net_per_unit_ticks", "improving_quote_share", "fill_reasons",
           "latency_cost", "inventory_mean", "inventory_std", "inventory_max", "time_outside_half_limit", "final_position", "fill_prob_mean_predicted")
SHORT = ("pnl_net", "sharpe_session", "sharpe_lo", "sharpe_hi", "max_drawdown", "maker_fills", "fill_rate", "adverse_selection_ticks", "realized_half_spread_ticks", "pnl_fees", "pnl_spread_capture", "pnl_adverse_selection", "pnl_inventory", "pnl_slippage", "pnl_impact", "inventory_std", "half_spread_captured_ticks", "volume")


def dataset_names() -> list[str]:
    """All finished studies in the order of the universe; the newest source of a market first, demo last."""
    out = [m.study_name(s) for m in Universe().markets for s in m.sources if (home(m.study_name(s))[0] / f"{m.study_name(s)}.json").exists()]
    return sorted(out, key=lambda n: n == DEMO_NAME)


def experiment_card(e: dict) -> dict:
    """What the experiment table and the header need, without the heavy parts."""
    r = e["results"]
    return dict(id=e["id"], created=e["created"], role=e["role"], note=e["note"], dataset=e["dataset"]["name"].removesuffix("_dev"), sha=e["dataset"]["sha"], window=e["window"], strategy=e["strategy"],
                latency_ms=e["latency_ms"], latency=e["latency"], queue=e["queue_model"], seed=e["seed"], engine=e["engine"], config_hash=config_hash(e["config"]), config=e["config"], primary=bool(e.get("primary")), baseline=bool(e.get("baseline")),
                void=e.get("void"), results={k: r.get(k) for k in RESULTS}, stats=e["stats"])



def experiment_row(c: dict) -> dict:
    """The line of an experiment in the registry table."""
    return {k: c[k] for k in ("id", "created", "role", "note", "dataset", "sha", "strategy", "latency_ms", "queue", "seed", "engine", "config_hash", "primary", "baseline", "void")} | dict(window=c["window"], fees=fee_label(c["config"]["fees"]), results={k: c["results"].get(k) for k in SHORT})


def fee_label(f: dict) -> str:
    if not f:
        return "none"
    return f"{f['maker_bps']:g} / {f.get('taker_bps', 0):g} bps" if "maker_bps" in f else f"{100 * f.get('maker_per_unit', 0):+.2f} / {100 * f.get('taker_per_unit', 0):+.2f} c"


def busiest(fills: np.ndarray, view: View) -> int:
    """The event window with the most passive fills."""
    ts = fills["ts"][fills["maker"] == 1]
    if not len(ts):
        return 0
    return int(np.bincount(((ts - view.t0) // (view.window_s * SEC)).astype(int), minlength=view.windows)[:view.windows].argmax())


def minutes(view: View, r) -> dict:
    """One value per minute: what the command center shows of a market while the clock runs."""
    ins, a, b = view.ds.instrument, view.t0, view.t1
    ts, px, q = _core.book_series(view.events, 5, SEC)
    n = int((b - a) // (60 * SEC))
    at = a + np.arange(n + 1) * 60 * SEC
    i = np.clip(np.searchsorted(ts, at, side="right") - 1, 0, None)
    mid, q = (px[:, 0] + px[:, 5]) / 2, q / ins.qty_scale
    j = np.searchsorted(ts, at)
    mean = lambda v: np.array([v[x:y].mean() if y > x else np.nan for x, y in zip(j[:-1], j[1:])])  # noqa: E731
    e = view.events
    e = e[(e["ts"] >= a) & (e["ts"] < a + n * 60 * SEC)]
    m = ((e["ts"] - a) // (60 * SEC)).astype(int)
    t = (e["type"] == 4) | (e["type"] == 5)
    first = t & np.r_[True, np.diff(e["ts"]) > 0]
    cts, net = net_curve(r)
    k = np.clip(np.searchsorted(cts, at[1:], side="right") - 1, 0, None)
    d = np.diff(mid) / mid[:-1] * 1e4
    vol = np.array([d[x:max(x, y - 1)].std() * np.sqrt(60) if y - x > 5 else np.nan for x, y in zip(j[:-1], j[1:])])
    return dict(mid=mid[i] / ins.price_scale, spread=mean((px[:, 5] - px[:, 0]) / ins.tick), depth=mean(q.sum(1) / 2 * mid / ins.price_scale), imb=mean((q[:, :5].sum(1) - q[:, 5:].sum(1)) / np.maximum(q.sum(1), 1e-12)), vol=vol,
                trades=np.bincount(m[first], minlength=n), signed=np.bincount(m[t], np.where(e["side"][t] < 0, 1, -1) * e["qty"][t] / ins.qty_scale, n), net=net[k], pos=r.equity["pos"][k] / ins.qty_scale)


# --------------------------------------------------------------- one study
def export_study(name: str, site: str) -> tuple[dict, dict, list[dict]]:
    clock, out = time.time(), Path(site) / "data"
    v = View(name)
    doc, ins, ids = v.doc, v.ds.instrument, v.ids()
    prim = ids[doc["primary"]]
    _, r, _ = v.result(prim)
    free = v.free
    size = 0

    def put(kind: str, rid: str = "", k: int = 0, **kw) -> None:
        nonlocal size
        path = out / kind / (f"{rid or name}/{k}.js" if kind in ("market", "orders") else f"{rid or name}.js")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(v.text(kind, rid, k, **kw))
        size += path.stat().st_size
    k0 = busiest(r.fills, v)
    first = max(0, min(k0 - 1, v.windows - FREE_WINDOWS))
    keep = list(range(first, min(v.windows, first + FREE_WINDOWS))) if free else [k0]  # the server makes every other one
    put("session")
    near = v.bounds(keep[len(keep) // 2])
    for k in keep:
        put("market", k=k)
        put("orders", prim, k)
    put("exp", prim, near=near)
    others = [i for f, i in ids.items() if i != prim and not f.startswith("baseline")]
    if free or hasattr(v.ds, "days") is False:
        for i in others:
            put("exp", i)
            for k in keep:
                put("orders", i, k)
    lab = v.home / "lab" / f"{name}.json"
    t = doc["test"]
    t["latency"]["threshold_ms"], t["latency"]["note"] = analysis.latency_note(t["latency"]["rows"])
    t["queue"]["flags"] = analysis.queue_flags(t["queue"]["rows"])
    t["capacity"]["limit"], t["capacity"]["note"] = analysis.capacity_note(t["capacity"]["rows"])
    m = t["families"][doc["primary"]]["metrics"]
    cards = [experiment_card(v.reg.load(i)) for i in v.reg.ids() if v.reg.load(i)["dataset"]["name"].removesuffix("_dev") == name]
    doc |= dict(grade=grade(doc), weaknesses={f: weaknesses(doc, x["metrics"]) for f, x in t["families"].items()}, lab=brief(clean(slim_lab(json.loads(lab.read_text())))) if lab.exists() else None, config_hash=config_hash(doc["base"]), cards=cards)
    if doc["dataset"]["quality"].get("repaired_gaps"):
        doc["gap_note"] = gap_note(doc["dataset"]["quality"]["repaired_gaps"], v.ds.t0, (v.t0, v.t1))
    for k in ("train", "validation"):
        doc[k].pop("curve", None)
    for fam in [*t["families"].values(), *t.get("baseline", {}).values()]:
        fam.pop("curve", None)
    for s in doc["selection"].values():
        s["train"].pop("pnl_1min", None)
    doc["sweep"].pop("rows", None)  # the laboratory holds the complete grid
    size += write_doc(out / f"doc/{name}.js", f"doc/{name}", clean(doc))
    print(f"  {name}: {size / 1e6:.1f} MB, {v.windows} event windows of {v.window_s // 60} min, {len(keep)} on disk, {time.time() - clock:.1f}s", flush=True)
    u = Universe()
    mk, source = (u.by_study(name))
    meta = v.meta() | dict(venue=mk.venue, market=mk.symbol, label=mk.name, asset=mk.asset, source=v.ds.source, source_key=source, demo=v.ds.synthetic, events=len(v.events), sha=v.ds.sha, split=doc["split"], days=doc.get("days"), headline=doc["grade"]["headline"], confidence=doc["grade"]["confidence"],
                           net=m["pnl_net"], sharpe=m["sharpe_session"], sharpe_lo=m["sharpe_lo"], sharpe_hi=m["sharpe_hi"], fills=m["maker_fills"], models={x["model"]: x["pnl_net"] for x in t["queue"]["rows"]}, on_disk=dict(windows=keep, runs=[prim, *(others if free or not hasattr(v.ds, "days") else [])]), free=free,
                           stats={k: x for k, x in fingerprint(v.events, ins, v.t0, v.t1).items() if k not in ("profile", "counts")}, bytes=size)
    return clean(meta), clean(minutes(v, r)), [experiment_row(c) for c in cards]


def brief(x, digits: int = 7):
    """Numbers with seven significant digits: more than any screen shows, at half the size. Only for what-if results; the results
    of the locked tests keep every digit."""
    if isinstance(x, dict):
        return {k: brief(v, digits) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [brief(v, digits) for v in x]
    return float(f"{x:.{digits}g}") if isinstance(x, float) and np.isfinite(x) else x


def slim_lab(lab: dict) -> dict:
    """Monte Carlo as bands and a few sample paths instead of 500 whole ones; everything else unchanged."""
    m = lab["monte_carlo"]
    m["step"] = step = max(1, len(m["paths"][0]) // 180)  # minutes between two points, the same for P&L and position
    for k in ("paths", "position"):
        x = np.array(m[k], float)[:, ::step]
        m[k + "_pct"] = np.percentile(x, (5, 25, 50, 75, 95), axis=0).round(3)
        m[k] = x[:40].round(3)
    return lab


LARGE = 5_000_000  # messages in the largest session of a study


def rows_of(rows: dict, name: str) -> int:
    """Messages in the largest installed session of a study, from the catalog."""
    return max((r["events"] for k, r in rows.items() if k.startswith(name)), default=0)


def load(p: Path):
    return json.loads(p.read_text()) if p.exists() else None


def records(site: Path | None = None) -> None:
    """Test, benchmark and regression records in a small file of their own, so that a new test run shows up without a new build."""
    data = Path(site or SITE) / "data"
    if (data / "index.js").exists():
        write_doc(data / "records.js", "records", clean(dict(benchmark=load(ROOT / "results/benchmark.json"), comparison=load(ROOT / "results/comparison.json"), tests=load(ROOT / "results/tests.json"), golden=load(ROOT / "tests/golden.json"), live_bench=load(ROOT / "results/livebench.json"), safety=load(ROOT / "results/safety.json"))))
        if v := load(ROOT / "results/validation.json"):
            write_doc(data / "validation.js", "validation", brief(clean(v), 5))


def statistics(names: list[str], data: Path) -> tuple[list[dict], list[dict]]:
    """Published studies (published.py): their documents, without anything that would need the market data."""
    metas, rows = [m for m in published.index()["datasets"] if m["name"] in names], []
    for m in metas:
        doc = published.document(m["name"])
        write_doc(data / f"doc/{m['name']}.js", f"doc/{m['name']}", doc)
        rows += [experiment_row(c) for c in doc["cards"]]
    return [m | dict(statistics=True, free=False, on_disk=dict(windows=[], runs=[])) for m in metas], rows


def build(site: Path | None = None, only: list[str] | None = None, workers: int = 2, public: bool = False, static: bool = False) -> str:
    """`public`: only what may be passed on to anybody. The synthetic market complete, every other market as published statistics,
    whatever is installed on this computer. `static`: these files will be served without the server behind them."""
    site = Path(site or SITE)
    names = [n for n in dataset_names() if (not only or n in only) and (not public or n == DEMO_NAME)]
    told = [n for n in published.names() if n not in names and (not only or n in only)]
    gone = [n for n in names if not available(n)]
    if gone:  # before anything is touched: the terminal that exists stays as it is
        raise FileNotFoundError(f"no market data for {', '.join(gone)}. Stocks of December 2025: python -m quantlob.data.itch. Stocks of 2012: ./scripts/download_lobster.sh. Coins: unpack the data archive in the project folder. The existing terminal was not changed.")
    data, mark = site / "data", site / "data/GENERATED"
    if data.exists():
        if not mark.exists() and not (data / "index.js").exists():  # `--out .` must not wipe the market recordings
            raise FileExistsError(f"{data} was not written by this command; choose another folder")
        shutil.rmtree(data)
    data.mkdir(parents=True)
    write_doc(data / "about.js", "about", about.about() | dict(static=static))
    mark.write_text("Written by python -m quantlob terminal. Deleted and rebuilt every time.\n")
    for f in STATIC.iterdir():
        shutil.copy(f, site / f.name)
    u = Universe()
    rows = catalog(u) if not public else {k: r for k, r in catalog(u).items() if k == DEMO_NAME}
    size = {n: rows_of(rows, n) for n in names}
    done = {}
    for batch, w in ((names, 1), ([], 0)) if workers == 1 else (([n for n in names if size[n] <= LARGE], workers), ([n for n in names if size[n] > LARGE], 1)):  # large days one at a time: they need the memory
        if batch:
            with ProcessPoolExecutor(w, max_tasks_per_child=1 if w == 1 else None) as ex:
                done |= dict(zip(batch, ex.map(export_study, batch, [str(site)] * len(batch))))
    parts = [done[n] for n in names]
    write_pack(data / "watch.js", "watch", {f"{m['name']}|{k}": ("f64" if k == "mid" else "f32", np.array(x, float)) for m, w, _ in parts for k, x in w.items()})
    told_metas, told_rows = statistics(told, data)
    write_doc(data / "catalog.js", "catalog", clean({k: v for k, v in published.index()["catalog"].items() if k not in rows} | {k: {x: r[x] for x in ("checks", "per_minute", "gap_hist", "types")} for k, r in rows.items()}))
    cross = load(ROOT / "results/cross/summary.json") if not public else None
    if told and not cross and not only:
        cross = published.document("cross")
        write_doc(data / "cross.js", "cross", cross)
    elif cross and not only:
        cross["markets"] = {n: load(ROOT / f"results/cross/{n}.json") for n in cross["names"]}
        for m in cross["markets"].values():
            for f in m["baseline"].values():
                for k in ("pnl_1min", "markouts"):
                    f["base"].pop(k, None)
        write_doc(data / "cross.js", "cross", brief(clean(cross)))
    known = {r["id"] for _, _, e in parts for r in e} | {r["id"] for r in told_rows}
    markets = center(u, rows)
    if told:  # a market without data here, but with published statistics, says so
        have = {m["symbol"]: m for m in published.index()["markets"]}
        markets = [have[m["symbol"]] | dict(status="published", get=m["get"] or [u.source_info[x]["get"].format(day="2025-12-08", symbol=m["symbol"], pair=m["symbol"].lower()) for x in m["sources"]]) if m["symbol"] in have and (public or m["status"] == MISSING) else m for m in markets]
    void = [experiment_row(experiment_card(reg.load(i))) for reg in (Registry(), demo_registry() if DEMO.exists() else None) if reg for i in reg.ids() if i not in known] if not only else []
    write_doc(data / "index.js", "index", clean(dict(
        built=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), engine=engine_version(), public=public, universe=dict(venues=u.venues, sources=u.source_info, markets=markets), datasets=[m for m, _, _ in parts] + told_metas, experiments=[r for _, _, e in parts for r in e] + told_rows + void, has_cross=bool(cross) and not only,
        assumptions=ASSUMPTIONS, horizons_ms=list(HORIZONS_MS))))
    records(site)
    total = sum(f.stat().st_size for f in site.rglob("*") if f.is_file())
    return f"{site / 'index.html'} ({total / 1e6:.0f} MB with data)"


__all__ = ["build", "records", "dataset_names", "FAMILIES", "DEMO_NAME"]
