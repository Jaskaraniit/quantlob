"""Reports. Every number is read from stored results; the verdict follows fixed rules."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from ..metrics import markouts, net_curve, sharpe_stats
from ..sim import RunResult
from ..data.adapters import load_dataset
from ..data.dataset import Instrument
from ..data.sessions import day_of
from .analysis import MIN_FILLS, capacity_note, latency_note, queue_flags, readable_regimes
from .experiments import ROOT, Registry, load_study
from .verdict import grade

RESULTS = ROOT / "results"

ASSUMPTIONS = [
    "**No reaction.** Other traders behave exactly as recorded. Our quotes do not change their orders. This is weakest for quotes inside the spread and for large size.",
    "**Displaced orders.** When we take a fill that history gave to someone else, that order still trades in the replay as recorded.",
    "**Queue.** Strict price-time priority on the reconstructed book. We never claim a trade that real orders ahead of us did not get.",
    "**Latency.** Constant per leg unless stated (feed 40%, decision 10%, network 40%, exchange 10%). Ties go to the market.",
    "**Aggressive orders** walk the recorded visible book. Extra impact follows a square-root law with chosen, not measured, coefficients (eta 0.5, permanent share 0.3).",
    "**Passive signalling cost.** Showing size moves the book imbalance; its cost uses the slope of mid changes on imbalance measured in training.",
    "**Fees** follow typical published schedules, not the bill of a specific member. The same stock schedule is assumed for 2012 and 2025. Data, connectivity, clearing and borrow costs are not included.",
    "**Mid price** is this venue's own mid, not the consolidated market's.",
]


def f(x, d=2, plus=False) -> str:
    return "n/a" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:{'+' if plus else ''},.{d}f}"


def pct(x) -> str:
    return "n/a" if x is None else f"{100 * x:.{2 if 0 < abs(x) < 0.01 else 1}f}%"  # a fill rate of 0.06% is not 0.1%


def p_value(m: dict) -> str:
    """The engine records 1 for every losing run without testing it; say so instead of printing a number."""
    return f(m["p_value"], 3) if m["sharpe_session"] > 0 else "not tested, a loss"


def table(head: list[str], rows: list[list]) -> str:
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "|".join(["---"] * len(head)) + "|"] + ["| " + " | ".join(map(str, r)) + " |" for r in rows])


def weaknesses(doc: dict, m: dict) -> list[str]:
    out = []
    if doc["dataset"].get("synthetic"):
        out.append("Synthetic order flow. Its patterns are simpler and steadier than a real market's, and other traders never adapt. A profit here says nothing about any real market.")
    elif doc.get("days"):
        out.append(f"One locked trading day ({day_of(doc['split']['test'][0])}); the settings come from the two days before it. Minutes of one day share the same market mood, and all days lie in one week.")
        out.append("The fee schedule is a typical one of 2012 and is assumed for 2025 as well.")
    elif doc["day_clock"]:
        out.append("One trading day (21 June 2012). Minutes of one day share the same market mood; no statistic here speaks for other days.")
    else:
        q = doc["dataset"]["quality"]
        out.append(f"One recording of {q['minutes']:.0f} minutes. The feed clock has millisecond resolution, so delays below about 1 ms cannot be told apart.")
        if q.get("repaired_gaps"):
            out.append(gap_note(q["repaired_gaps"], load_dataset(f"bitstamp_{doc['dataset']['instrument']['symbol']}").t0, doc["split"]["test"]))
    if m["maker_fills"] < 100:
        out.append(f"Only {m['maker_fills']} maker fills, so every average has a wide error band." if m["maker_fills"] >= MIN_FILLS else
                   f"Only {m['maker_fills']} maker fills. The numbers describe single trades, not the strategy.")
    if (m.get("improving_quote_share") or 0) > 0.3:
        out.append(f"{pct(m['improving_quote_share'])} of filled volume came from quotes inside the spread. In reality others would react to such quotes, so these fills are the least certain ones.")
    if m["pnl_net"] and abs(m["pnl_inventory"]) > abs(m["pnl_net"]):
        out.append("Inventory P&L is larger than net P&L: the result is dominated by where the price went, not by market making.")
    void = [o for o in doc.get("test_openings", []) if o["void"]]
    if void:
        out.append(f"The test window was opened {len(doc['test_openings'])} times. The first result of the chosen strategy (session Sharpe {f(void[0]['sharpe'])}) was voided: {void[0]['void']} "
                   "The corrected run used the same procedure, but a second look is weaker evidence than a first one.")
    if (doc["shadow"]["fill"].get("skill") or 0) < 0.1:
        out.append(f"The fill-probability model has little skill on unseen data (skill {f(doc['shadow']['fill']['skill'], 3)} against always predicting the average).")
    return out


def gap_note(gaps: list[dict], t0: int, test: tuple[int, int]) -> str:
    """What was repaired after connection drops, and whether the test window is affected. `t0` is the start of the recording."""
    inside = sum(test[0] <= t0 + g["at_minute"] * 6e10 <= test[1] for g in gaps)
    n, where = len(gaps), "The test window has no gap." if not inside else f"{inside} of {len(gaps)} gaps lie in the test window."
    return (f"The connection dropped {'once' if n == 1 else f'{n} times'}, for {' and '.join(f(g['seconds'], 1) for g in gaps)} seconds. The book was repaired from the exchange's next full snapshot; "
            f"trades inside a gap are unknown. {where}")


def significance(m: dict) -> str:
    if m["sharpe_lo"] > 0:
        s = "this profit is statistically distinguishable from zero"
    elif m["sharpe_hi"] < 0:
        s = "this loss is statistically distinguishable from zero"
    else:
        s = "this is not statistically distinguishable from zero"
    return s + (f", but {m['maker_fills']} fills describe single trades, not the strategy." if m["maker_fills"] < MIN_FILLS else ".")


def _result(reg: Registry, eid: str) -> tuple[dict, RunResult]:
    e = reg.load(eid)
    if "digest" in e:  # only fingerprints were stored: run it again, which also proves that it comes out the same
        from .study import rerun
        return e, rerun(eid)
    s = reg.series(eid)
    d = load_study(RESULTS / f"{e['dataset']['name'].removesuffix('_dev')}.json")
    ins = Instrument(**d["dataset"]["instrument"])
    return e, RunResult(e["config"], ins, s["orders"], s["fills"], s["equity"], s["mids_after"], e["stats"], e["results"]["market_volume"], *e["window"])


def _clock(ns: int, day: bool) -> str:
    s = ns // 10**9
    if day and ns >= 86400 * 10**9:  # exchange clock counted from 1970
        return f"{day_of(ns)} {s % 86400 // 3600:02d}:{s % 3600 // 60:02d}"
    if day:
        return f"{s // 3600:02d}:{s % 3600 // 60:02d}"
    import time
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(s))


def experiment_report(eid: str, root: Path | None = None) -> str:
    """Write experiments/<id>/report.md with figures and return its path."""
    from . import figures as F
    reg = Registry(root)
    d = reg.root / eid
    e = reg.load(eid)
    if e.get("void"):
        (d / "report.md").write_text(f"# {eid}: withdrawn\n\nThis result is void and must not be used.\n\n**Reason.** {e['void']}\n\nThe configuration and data stay on disk so the record is complete.\n")
        return str(d / "report.md")
    e, r = _result(reg, eid)
    doc = load_study(RESULTS / f"{e['dataset']['name'].removesuffix('_dev')}.json")
    m, ins = e["results"], r.instrument
    figs = d / "figures"
    figs.mkdir(exist_ok=True)
    mk = r.fills["maker"] == 1
    marks = dict(all=markouts(r, mk), buy=markouts(r, mk & (r.fills["side"] > 0)), sell=markouts(r, mk & (r.fills["side"] < 0)), aggressive=markouts(r, ~mk))
    ts, net = net_curve(r)
    F.waterfall(m, figs / "waterfall.png", ins.currency)
    if marks["all"]["n"] >= 5:
        F.markout(marks, figs / "markout.png")
    F.curves({e["strategy"]: ((ts - r.t0) / 6e10, net)}, figs / "pnl.png", "Net P&L after all costs", ins.currency)
    primary, t = bool(e.get("primary")), doc["test"]
    day = doc["day_clock"]
    L = [f"# {eid}: {F.LABEL[e['strategy']]} on {ins.symbol}", ""]
    L += ["## Executive summary", "",
          f"{e['role'].capitalize()} window {_clock(r.t0, day)} to {_clock(r.t1, day)}, latency {e['latency_ms']:g} ms, {e['queue_model']} queue model. "
          f"Net P&L **{f(m['pnl_net'], 2, True)} {ins.currency}** (gross {f(m['pnl_gross'], 2, True)}) from {m['maker_fills']} maker fills. "
          f"Session Sharpe {f(m['sharpe_session'])}, 95% interval {f(m['sharpe_lo'])} to {f(m['sharpe_hi'])}: {significance(m)}", ""]
    if primary:
        v = grade(doc)
        L += [f"**Verdict: {v['headline'].lower()}** ({v['passed']} of {v['total']} edge checks passed). Queue realism judges the simulator, and capacity matters only once there is an edge; neither is counted.", "",
              table(["Check", "Grade", "Evidence", "Rule"], [[x["title"], x["grade"], x["evidence"], x["rule"]] for x in v["questions"]]), ""]
    L += ["## Market conditions", "", f"- Data: {e['dataset']['source']} (hash `{e['dataset']['sha']}`)", f"- Traded volume in the window: {f(m['market_volume'], 2)} {ins.unit}; we were {pct(m['participation'])} of it as maker",
          f"- Typical spread {f(doc['calibration']['intensity']['median_spread'], 0)} tick(s), one-second volatility scale {f(doc['calibration']['price_step'], 1)} ticks",
          f"- One tick is {ins.tick_value:g} {ins.currency} per {ins.unit.removesuffix('s')}", ""]
    if primary:
        L += [table(["Regime (labelled from the previous 5 minutes)", "Minutes", "P&L per minute", "95% interval", "Adverse selection, ticks"],
                    [[x["regime"], x["minutes"], f(x.get("pnl_per_min"), 3, True), f"{f(x.get('lo'), 3)} to {f(x.get('hi'), 3)}", f(x.get("adverse_selection_ticks"))] for x in readable_regimes(t["regimes"], m["maker_fills"])]), ""]
    p = e["parameters"]
    L += ["## Strategy", "", f"`{e['strategy']}` with " + ", ".join(f"{k}={v:.4g}" if isinstance(v, float) else f"{k}={v}" for k, v in p.items() if k != "weights")]
    if p.get("weights"):
        L += ["", "Alpha in ticks = " + " ".join(f"{v:+.4g}*{k}" for k, v in p["weights"].items())]
    L += ["", "![Net P&L](figures/pnl.png)", "", "## Execution assumptions", ""] + [f"- MODEL ASSUMPTION. {a}" for a in ASSUMPTIONS]
    L += ["", "## Fill statistics", "", table(["Metric", "Value"], [
        ["Quotes accepted", m["quotes"]], ["Fill rate", pct(m["fill_rate"])], ["Partial fill rate", pct(m["partial_fill_rate"])], ["Cancel rate", pct(m["cancel_rate"])],
        ["Rejected (would have crossed)", pct(m["reject_rate"])], ["Cancels that came too late", m["late_cancels"]], ["Median quote life", f"{f(m['quote_life_median_s'], 3)} s"],
        ["Median time to first fill", f"{f(m['time_to_fill_median_s'], 3)} s"], ["Median queue ahead, all quotes", f"{f(m['queue_ahead_all'], 4 if ins.unit == 'coins' else 0)} {ins.unit}"],
        ["Median queue ahead, filled quotes", f"{f(m['queue_ahead_filled'], 4 if ins.unit == 'coins' else 0)} {ins.unit}"], ["Half-spread captured", f"{f(m['half_spread_captured_ticks'])} ticks"],
        ["Effective spread", f"{f(m['effective_spread_ticks'])} ticks"], ["Realized half-spread after 1 s", f"{f(m['realized_half_spread_ticks'])} ticks"],
        ["Volume from quotes inside the spread", pct(m["improving_quote_share"])], ["How fills happened", ", ".join(f"{k} {pct(v)}" for k, v in m["fill_reasons"].items() if v)]]), ""]
    L += ["## Adverse selection", ""]
    if marks["all"]["n"] >= 5:
        h = marks["all"]["horizons_ms"]
        cell = lambda s, k, j: f(marks[s][k]["bps"][j], 2, True) if marks[s]["n"] >= 5 else "n/a"  # noqa: E731
        L += ["Markout per share against the fill price, in basis points (positive is good for us).", "",
              table(["After", "Passive buys", "Passive sells", "Aggressive", "All passive, against mid"],
                    [[f"{x} ms" if x < 1000 else f"{x // 1000} s", cell("buy", "vs_price", j), cell("sell", "vs_price", j), cell("aggressive", "vs_price", j), cell("all", "vs_mid", j)] for j, x in enumerate(h)]),
              "", "![Markouts](figures/markout.png)", ""]
    else:
        L += ["Too few fills to measure.", ""]
    L += ["## P&L attribution", "", table(["Source", ins.currency], [["Spread capture", f(m["pnl_spread_capture"], 2, True)], ["Adverse selection (first second)", f(m["pnl_adverse_selection"], 2, True)],
          ["Inventory (after the first second)", f(m["pnl_inventory"], 2, True)], ["Slippage of aggressive orders", f(m["pnl_slippage"], 2, True)], ["**Gross**", f"**{f(m['pnl_gross'], 2, True)}**"],
          ["Modelled market impact", f(m["pnl_impact"], 2, True)], ["Fees (negative) or rebates (positive)", f(m["pnl_fees"], 2, True)], ["**Net**", f"**{f(m['pnl_net'], 2, True)}**"]]),
          "", "The parts add up to the simulator's cash accounting exactly; the code stops if they do not.", "", "![Attribution](figures/waterfall.png)", ""]
    L += ["## Risk", "", table(["Metric", "Value"], [["Maximum drawdown", f"{f(m['max_drawdown'])} {ins.currency}"], ["Largest position", f"{f(m['inventory_max'], 4 if ins.unit == 'coins' else 0)} {ins.unit}"],
          ["Position standard deviation", f(m["inventory_std"], 4 if ins.unit == "coins" else 1)], ["Time with more than half the limit", pct(m["time_outside_half_limit"])], ["Final position", f(m["final_position"], 4 if ins.unit == "coins" else 0)]]), ""]
    other = f"Not run separately for this experiment. See the primary strategy's report, {t['experiments'].get(doc['primary'])}."
    if primary:
        mc = t["monte_carlo"]
        F.histogram(mc["trade_sequence"], figs / "monte_carlo.png", ins.currency), F.latency(t["latency"]["rows"], figs / "latency.png"), F.capacity(t["capacity"]["rows"], figs / "capacity.png")
        F.bars([x["model"] for x in t["queue"]["rows"]], [x["pnl_net"] for x in t["queue"]["rows"]], figs / "queue.png", "Net P&L by queue model", ins.currency)
        F.queue_value(doc["queue_value"], figs / "queue_value.png"), F.reliability(doc["shadow"]["fill"], figs / "fill_model.png")
        F.curves({k: (x["curve"]["t"], x["curve"]["net"]) for k, x in t["families"].items()}, figs / "families.png", "Four strategies on the locked test window", ins.currency)
        a, b = mc["trade_sequence"], mc["fills_and_latency"]
        L += ["Monte Carlo. Resampling assumes the test session's average minute is the truth, so it measures spread around the result, not whether the result is right.", "",
              table(["Source of randomness", "Mean", "5th percentile", "Loses money"], [["Order of trades (bootstrap)", f(a["mean"]), f(a["var95"]), pct(a["prob_loss"])],
                    ["Random queue and 50% latency jitter (40 engine re-runs)", f(b["mean"]), f(float(np.percentile(b["runs"], 5))), pct(b["prob_loss"])], ["Both", f(mc["combined"]["mean"]), f(mc["combined"]["var95"]), pct(mc["combined"]["prob_loss"])],
                    ["Wide-spread minutes three times as likely", f(mc["wide_spread_stress"]["mean"]), f(mc["wide_spread_stress"]["var95"]), pct(mc["wide_spread_stress"]["prob_loss"])],
                    ["High-volatility minutes three times as likely", f(mc["high_volatility_stress"]["mean"]), f(mc["high_volatility_stress"]["var95"]), pct(mc["high_volatility_stress"]["prob_loss"])]]),
              "", f"Expected loss in the worst 5% of resampled sessions: {f(a['cvar95'])} {ins.currency}.", "", "![Monte Carlo](figures/monte_carlo.png)", ""]
        _, note = capacity_note(t["capacity"]["rows"])
        L += ["## Capacity", "", f"**{note[0].upper() + note[1:]}.**", "", table(["Capital", "Quote size", "Quote / touch depth", "Fill rate", "Half-spread, ticks", "Impact cost", "Net P&L", "Sharpe", "Return, bps"],
              [[f"${x['capital']:,.0f}", f(x["quote_size"], 4 if ins.unit == "coins" else 0), pct(x["quote_vs_touch_depth"]), pct(x["fill_rate"]), f(x["half_spread_captured_ticks"]), f(x["pnl_impact"]), f(x["pnl_net"], 2, True), f(x["sharpe_session"]),
                f(x["return_on_capital_bps"], 2, True)] for x in t["capacity"]["rows"]]), "", "![Capacity](figures/capacity.png)", ""]
        _, note = latency_note(t["latency"]["rows"])
        L += ["## Latency sensitivity", "", f"**{note[0].upper() + note[1:]}.**", "", table(["Latency", "Net P&L", "Sharpe", "95% interval", "Maker fills", "Adverse selection, ticks"],
              [[f"{x['latency_ms']:g} ms", f(x["pnl_net"], 2, True), f(x["sharpe_session"]), f"{f(x['sharpe_lo'])} to {f(x['sharpe_hi'])}", x["maker_fills"], f(x["adverse_selection_ticks"])] for x in t["latency"]["rows"]]), "", "![Latency](figures/latency.png)", ""]
        L += ["## Queue model sensitivity", ""] + [f"**{x}**" for x in queue_flags(t["queue"]["rows"])] + ["", table(["Model", "Net P&L", "Maker fills", "Fill rate", "Adverse selection, ticks"],
              [[x["model"], f(x["pnl_net"], 2, True), x["maker_fills"], pct(x["fill_rate"]), f(x["adverse_selection_ticks"])] for x in t["queue"]["rows"]]), "", "![Queue models](figures/queue.png)", "",
              f"Value of queue position on development data: {doc['queue_value']['note']}.", "", "![Queue position](figures/queue_value.png)", ""]
        L += ["## Fees", "", table(["Schedule", "Fees or rebates", "Net P&L"], [[x["schedule"], f(x["fees"], 2, True), f(x["net"], 2, True)] for x in t["fees"]]), ""]
        w = doc["walk_forward"]
        L += ["## Out-of-sample results", "", table(["Strategy (chosen before the test)", "Train Sharpe", "Validation Sharpe", "Test Sharpe", "Test net P&L", "p-value"],
              [[F.LABEL[k], f(doc["selection"][k]["train"]["sharpe_session"]), f(doc["selection"][k]["validation"]["sharpe_session"]), f(x["metrics"]["sharpe_session"]), f(x["metrics"]["pnl_net"], 2, True), p_value(x["metrics"])] for k, x in t["families"].items()]),
              "", f"{doc['sweep']['n']} configurations were tried in training. The best of that many useless strategies would be expected to show a Sharpe of about {f(t['dsr']['benchmark'])}. Deflated Sharpe probability: {f(t['dsr']['dsr'], 3)}.", "",
              f"Walk-forward on development data ({len(w['steps'])} steps, everything re-estimated each step): net {f(w.get('net'), 2, True)}, Sharpe {f(w.get('sharpe_session'))}, {pct(w.get('positive_steps'))} of steps profitable, "
              f"same parameters chosen as the step before in {pct(w.get('same_choice_as_previous'))}.", "", "![Strategies](figures/families.png)", "", "![Fill model](figures/fill_model.png)", ""]
    else:
        L += ["## Capacity", "", other, "", "## Latency sensitivity", "", other, "", "## Out-of-sample results", "", {"train": "This is an in-sample run.", "validation": "This window was used to choose the strategy, so it is not out of sample.",
              "test": "This run is on the locked test window."}[e["role"]] + " " + other, ""]
    L += ["## Weaknesses", ""] + [f"- {x}" for x in weaknesses(doc, m)] + ["", "## Conclusion", ""]
    if primary:
        v = grade(doc)
        bad = [x["title"].lower() for x in v["questions"] if x["grade"] != "PASS" and x["key"] not in ("queue_realism", "capacity")]
        L += ["The strategy passed every check. Confirm it on more days before trusting it." if v["edge"] else
              f"No genuine edge was demonstrated. Not passed: {', '.join(bad)}."]
    else:
        L += [f"Net {f(m['pnl_net'], 2, True)} {ins.currency} with a Sharpe interval of {f(m['sharpe_lo'])} to {f(m['sharpe_hi'])}. " + ("In-sample results are no evidence of an edge." if e["role"] != "test" else "One of four strategies compared on this window; read it together with the primary result.")]
    L += ["", f"Reproduce: `python -m quantlob reproduce {eid}`. Engine `{e['engine']}`, seed {e['seed']}.", ""]
    (d / "report.md").write_text("\n".join(L))
    return str(d / "report.md")


def pooled(docs: list[dict], family: str | None = None) -> dict:
    """All instruments of one session as a portfolio: each scaled to equal validation-window risk, summed minute by minute."""
    xs = []
    for d in docs:
        k = family or d["primary"]
        c = d["test"]["families"][k]["curve"]
        t, y = np.array(c["t"]), np.array(c["net"])
        n = int(round((d["split"]["test"][1] - d["split"]["test"][0]) / 6e10))
        v = np.interp(np.arange(1, n + 1), t, y)
        v[-1] = y[-1]
        sd = d["selection"][k]["validation"]["max_drawdown"] or 1.0
        xs.append(np.diff(np.concatenate([[0], v])) / max(sd, 1e-9))
    n = min(map(len, xs))
    return sharpe_stats(np.sum([x[:n] for x in xs], 0))


def write_all(workers: int = 2) -> list[str]:
    """One report per experiment. Of the whole-day studies only the chosen strategy gets one; the terminal writes the others on request."""
    reg = Registry()
    ids = [i for i in reg.ids() if "digest" not in (e := reg.load(i)) or (e.get("primary") and e["role"] == "test")]
    with ProcessPoolExecutor(workers, max_tasks_per_child=8) as ex:
        return list(ex.map(experiment_report, ids))
