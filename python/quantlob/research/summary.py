"""docs/results.md: the twelve questions, answered from stored results."""
from __future__ import annotations

import json
from pathlib import Path

from ..terminal.export import dataset_names
from ..data.adapters import load_dataset, snapshot_checks
from .analysis import MIN_FILLS, capacity_note, latency_note, queue_flags, readable_regimes
from .experiments import ROOT, load_study
from .figures import LABEL
from .report import f, gap_note, p_value, pct, pooled, table
from .verdict import grade


def sessions(d: dict) -> int:
    """Installed sessions of a study without a failed check. A failed one stops the report."""
    c = json.loads((ROOT / "results/catalog.json").read_text())
    mine = [r for k, r in c.items() if k.startswith(d["name"] + "_")]
    bad = [r["name"] for r in mine if any(x["status"] == "bad" for x in r["checks"])]
    if bad or not mine:
        raise ValueError(f"{d['name']}: failed quality checks in {bad or 'no catalog'}")
    return len(mine)


def rolled(docs: list[dict], sym) -> str:
    days = docs[0]["days"][2:]
    rows = [[sym(d), *[f(x["net"], 0, True) for x in d["walk_forward"]["steps"]], f(d["test"]["families"][d["primary"]]["metrics"]["pnl_net"], 0, True)] for d in docs]
    up = sum(float(x.replace(",", "")) > 0 for r in rows for x in r[1:])
    return table(["Market", *days[:-1], days[-1] + ", locked"], rows) + f"\n\n{up} of {len(rows) * len(days)} unseen market days made money."


def generality() -> list[str]:
    """The answer of the cross-market study, in the words and with the numbers it stored."""
    p = ROOT / "results/cross/summary.json"
    if not p.exists():
        return []
    x = json.loads(p.read_text())
    a, e = x["answer"], x["edges"]
    n = lambda kind, k: sum(e[s][kind][k] for s in e)  # noqa: E731
    L = ["## Does market making generalize across markets?", "", f"**{a['headline'][0] + a['headline'][1:].lower()}.** {a['general']} of {a['tested']} tested behaviors hold in, or are absent from, at least {x['thresholds']['general']:.0%} of {a['markets']} studied sessions"
         + (f"; {a['median_i2']:.0%} of the differences in net P&L between markets is more than noise." if a["median_i2"] is not None else "."), "",
         "The behaviors, the tests and the thresholds were fixed before the December 2025 data were opened. Baseline settings, the same on every market, on validation data.", "",
         table(["Behavior", "Holds", "95% interval", "Grade"], [[b["text"], f"{b['yes']} of {b['known']}", f"{pct(b['lo'])} to {pct(b['hi'])}", b["grade"].lower()] for b in x["behaviors"]]), "",
         f"Of {sum(sum(e[s]['test'].values()) for s in e)} locked tests (four strategies per session), {n('test', 'above')} show a profit that can be told apart from zero, {n('test', 'below')} a loss, {n('test', 'zero')} neither, and {n('test', 'few')} traded too little to say.", ""]
    if x.get("subsets"):
        L += ["How firmly the answer stands. The same rule on fewer sessions; this check was added after the answer was known and does not change it:", "",
              table(["Sessions", "Answer", "General behaviors", "Differences that are more than noise"], [["all", a["headline"].lower(), f"{a['general']} of {a['tested']}", pct(a["median_i2"])]] + [[q["name"], q["headline"].lower(), f"{q['general']} of {q['tested']}", pct(q["median_i2"]) if q["median_i2"] is not None else "n/a"] for q in x["subsets"]]), "",
              "The rule needs two thirds of the behaviors to be general, and calls the results alike when less than half of their differences is more than noise.", ""]
    keep = [r for s in x["drivers"] for r in x["drivers"][s] if r.get("survives") and s == "fixed"]
    if keep:
        L += ["What goes with the differences between markets, for the fixed quoter, after correction for multiple testing:", "", table(["Market property", "Outcome", "Rank correlation", "Sessions"], [[x["labels"]["drivers"][r["driver"]], x["labels"]["outcomes"][r["outcome"]], f(r["rho"], 2, True), r["n"]] for r in keep]), ""]
    return L


def write_summary(out: Path | None = None) -> str:
    docs = {n: load_study(ROOT / "results" / f"{n}.json") for n in dataset_names() if n != "demo_SYNTH"}
    old, new = [d for d in docs.values() if d["name"].startswith("lobster")], [d for d in docs.values() if d.get("days")]
    ticker = lambda d: d["dataset"]["instrument"]["symbol"].upper()  # noqa: E731
    sym = lambda d: ticker(d) + (" 2012" if d["name"].startswith("lobster") and any(ticker(x) == ticker(d) for x in new) else "")  # noqa: E731
    P = lambda d: d["test"]["families"][d["primary"]]["metrics"]  # noqa: E731
    ds = [d | {"dataset_name": n} for n, d in docs.items()]
    few = lambda d: P(d)["maker_fills"] < MIN_FILLS  # noqa: E731
    tick = "Ticks per share."
    if any(not d["day_clock"] for d in ds):
        tick = "Ticks per share or coin. A stock tick is $0.01 per share. A coin tick is $0.01 per coin, so 1,000 ticks are $10 per bitcoin."
    proven = [sym(d) for d in ds if grade(d)["edge"]]
    L = ["# Results", "", "Generated by `python -m quantlob report`. Every number is read from stored experiments; only the account of the bug below was written by hand.", "", *generality(), "## Is there an edge?", "",
         (f"A genuine edge was demonstrated on: {', '.join(proven)}." if proven else
          "**No strategy showed a genuine edge** once queue position, latency, adverse selection and fees were modelled. Every test window was opened only after the configuration was frozen."), "",
         table(["Market", "Chosen strategy", "Net P&L, USD", "Session Sharpe (95% interval)", "p-value", "Maker fills", "Checks passed"],
               [[sym(d), LABEL[d["primary"]], f(P(d)["pnl_net"], 2, True), f"{f(P(d)['sharpe_session'])} ({f(P(d)['sharpe_lo'])} to {f(P(d)['sharpe_hi'])})", p_value(P(d)), P(d)["maker_fills"], f"{grade(d)['passed']} of {grade(d)['total']}"] for d in ds]), ""]
    for d in ds:
        if P(d)["maker_fills"] < MIN_FILLS:
            k = max(LABEL, key=lambda k: d["test"]["families"][k]["metrics"]["maker_fills"])
            m = d["test"]["families"][k]["metrics"]
            L += [f"{sym(d)}: the chosen strategy filled only {P(d)['maker_fills']} times, so its numbers describe single trades. The {LABEL[k].lower()} strategy says more. It filled {m['maker_fills']} times and lost {f(-m['pnl_net'])} USD, of which {f(-m['pnl_fees'])} USD were fees."
                  if m["pnl_net"] < 0 and m["pnl_fees"] < 0 else f"{sym(d)}: the chosen strategy filled only {P(d)['maker_fills']} times, so its numbers describe single trades.", ""]
    for group, when in ((new, "12 December 2025"), (old, "21 June 2012")):
        if len(group) > 1:
            q = pooled(group)
            L += [f"The {len(group)} stocks of {when} as one portfolio with equal risk: Sharpe {f(q['sharpe_session'])} ({f(q['sharpe_lo'])} to {f(q['sharpe_hi'])}), {'p = ' + f(q['p_value'], 3) if q['sharpe_session'] > 0 else 'a loss'}.", ""]
    if new:
        L += ["### Unseen days", "", "Train on one day, choose on the next, trade the day after, then move on. Net P&L in USD; the last day is the locked test.", "", rolled(new, sym), ""]
    L += ["Session Sharpe is mean over standard deviation of one-minute P&L, times the square root of the number of minutes. It describes one session and is not annualized.", "",
          "### All four strategies on the test windows", "", "Net P&L in USD, session Sharpe in brackets.", "",
          table(["Market", *LABEL.values()], [[sym(d)] + [f"{f(m['pnl_net'], 2, True)} ({f(m['sharpe_session'])})" if m["fills"] else "no fills" for m in (d["test"]["families"][k]["metrics"] for k in LABEL)] for d in ds]), ""]
    lucky = [(sym(d), LABEL[k], x["metrics"]) for d in ds for k, x in d["test"]["families"].items() if x["metrics"]["p_value"] < 0.05]
    n = 4 * len(ds)
    if lucky:
        L += ["Results with p below 0.05 and how to read them: " + "; ".join(f"{a} {b} (p = {f(m['p_value'], 3)}, but {f(100 * m['pnl_inventory'] / m['pnl_net'], 0)}% of its net P&L is inventory drift)" for a, b, m in lucky) +
              f". With {n} strategy-market pairs, about {f(n * 0.05, 0)} would fall below 0.05 by chance alone.", ""]
    void = [(d, o) for d in ds for o in d.get("test_openings", []) if o["void"]]
    if void:
        L += ["## A bug that looked like a discovery", "",
              f"The first test run showed session Sharpe ratios of up to {f(max(o['sharpe'] for _, o in void))}. They were wrong, and those results are withdrawn.", "",
              "Profit disappeared under every queue model except strict FIFO, although the depletion model is calibrated to agree with it. Checking single fills on the validation window showed why. NASDAQ sometimes executes an order that is not first in line, probably price-sliding orders that rank better than they display. "
              "The simulator saw someone behind us trade and gave us the fill, although real orders were still ahead of us. That was only 2% of market executions but 36% of our own queue fills on MSFT, and those fills earned about +1.1 ticks each while the genuine ones lost 0.4.", "",
              "The rule is now: never claim a trade that real orders ahead of us did not get.", "",
              table(["Market", "Sharpe before the fix", "Sharpe after"], [[sym(d), f(o["sharpe"]), f(P(d)["sharpe_session"])] for d, o in void]), "",
              "The withdrawn runs stay in `experiments/` and in the test ledger. Reopening a test window makes the evidence weaker, and every report says so.", ""]
    L += ["## Twelve questions", ""]
    A = lambda i, q: L.extend([f"### {i}. {q}", ""])  # noqa: E731
    A(1, "How often would my quotes fill?")
    L += [table(["Market", "Quotes", "Fill rate", "Partly filled", "Rejected, would have crossed", "Median time to fill", "P(fill in 10 s) at the back of the queue"], [[sym(d), f(P(d)["quotes"], 0), pct(P(d)["fill_rate"]), pct(P(d)["partial_fill_rate"]), pct(P(d)["reject_rate"]), f"{f(P(d)['time_to_fill_median_s'], 2)} s", pct(d["shadow"]["fill"]["mean_actual"])] for d in ds]), "",
          "Most quotes are cancelled because the target price moves first. The last column holds an order for the full ten seconds.", ""]
    A(2, "How much queue position do I need?")
    L += ["Virtual orders were placed at the same moments and prices but at different places in line, and held for up to 60 seconds. Net edge per filled share after 10 s, rebate included, in ticks:", "",
          table(["Market", *[f"{r['place']:.0%} ahead" for r in ds[0]["queue_value"]["rows"]], "Reading"], [[sym(d)] + [f(r["net_ticks"], 2, True) + ("*" if r["net_lo"] > 0 else "") for r in d["queue_value"]["rows"]] + [d["queue_value"]["note"]] for d in ds]), "", "An asterisk means the 95% interval is above zero. " + tick, ""]
    A(3, "How much spread do I really capture?")
    A3 = [[sym(d), f(P(d)["half_spread_captured_ticks"]), f(P(d)["adverse_selection_ticks"]), f(P(d)["realized_half_spread_ticks"]), f(d["rebate_ticks"]), f(P(d)["net_per_unit_ticks"])] for d in ds]
    L += [table(["Market", "Half-spread earned at the fill", "Moved against us within 1 s", "Left after 1 s", "Rebate (negative: fee)", "Net per share traded, all costs"], A3), "", tick, ""]
    A(4, "How much money do I lose to adverse selection?")
    L += [table(["Market", "Spread capture", "Adverse selection, first second", "Share of the spread given back"], [[sym(d), f(P(d)["pnl_spread_capture"], 2, True), f(P(d)["pnl_adverse_selection"], 2, True), pct(-P(d)["pnl_adverse_selection"] / P(d)["pnl_spread_capture"]) if P(d)["pnl_spread_capture"] and not few(d) else "too few fills"] for d in ds]), "",
          "Checked against reality: ticks per share one second after a fill, spread included, for real orders in the data and for virtual orders placed directly behind them.", "",
          table(["Market", "Real orders", "Virtual orders"], [[sym(d)] + [f"{f(d['real_orders']['edge']['1s'][k][0])} ({f(d['real_orders']['edge']['1s'][k][1])} to {f(d['real_orders']['edge']['1s'][k][2])})" for k in ("real", "virtual")] for d in ds if d["real_orders"].get("edge")]), ""]
    A(5, "How sensitive is the strategy to latency?")
    pick = (0, 0.25, 1, 5, 25, 100, 250)
    L += [table(["Market", *[f"{x:g} ms" for x in pick], "Reading"], [[sym(d)] + [f(next(r["pnl_net"] for r in d["test"]["latency"]["rows"] if r["latency_ms"] == x), 2, True) for x in pick] + [latency_note(d["test"]["latency"]["rows"])[1]] for d in ds]), "", "Net P&L in USD on the test window. Latency is the full path from market event to our order being live.", ""]
    A(6, "How sensitive is it to the queue model?")
    L += [table(["Market", *[r["model"] for r in ds[0]["test"]["queue"]["rows"]], "Flag"], [[sym(d)] + [f(r["pnl_net"], 2, True) for r in d["test"]["queue"]["rows"]] + [" ".join(queue_flags(d["test"]["queue"]["rows"]))] for d in ds]), ""]
    A(7, "How much capital can the strategy handle?")
    L += [table(["Market", *[f"${r['capital']:,.0f}" for r in ds[0]["test"]["capacity"]["rows"]], "Reading"], [[sym(d)] + [f(r["sharpe_session"]) for r in d["test"]["capacity"]["rows"]] + [capacity_note(d["test"]["capacity"]["rows"])[1]] for d in ds]), "", "Session Sharpe by capital. Capacity is only meaningful for a strategy that has an edge.", ""]
    A(8, "Where does P&L come from?")
    k = ("pnl_spread_capture", "pnl_adverse_selection", "pnl_inventory", "pnl_slippage", "pnl_impact", "pnl_fees", "pnl_net")
    L += [table(["Market", "Spread", "Adverse selection", "Inventory", "Slippage", "Impact", "Fees or rebates", "Net"], [[sym(d)] + [f(P(d)[x], 2, True) for x in k] for d in ds]), ""]
    A(9, "Does the edge survive realistic fees?")
    for group in ([d for d in ds if d["day_clock"]], [d for d in ds if not d["day_clock"]]):
        if group:
            L += [table(["Market", *[r["schedule"] for r in group[0]["test"]["fees"]]], [[sym(d)] + [f(r["net"], 2, True) for r in d["test"]["fees"]] for d in group]), ""]
    A(10, "Does it survive out-of-sample data?")
    L += [table(["Market", "Train Sharpe", "Validation Sharpe", "Test Sharpe", "Walk-forward Sharpe", "Walk-forward steps with profit", "Deflated Sharpe probability"], [[sym(d), f(d["train"]["metrics"]["sharpe_session"]), f(d["validation"]["metrics"]["sharpe_session"]), f(P(d)["sharpe_session"]), f(d["walk_forward"].get("sharpe_session")), pct(d["walk_forward"].get("positive_steps")), f(d["test"]["dsr"]["dsr"], 3)] for d in ds]), ""]
    A(11, "Does the strategy work across market regimes?")
    L += [table(["Market", *[r["regime"] for r in ds[0]["test"]["regimes"]]], [[sym(d)] + [(f(r["pnl_per_min"], 2, True) + ("*" if (r.get("lo") or 0) > 0 or (r.get("hi") or 0) < 0 else "")) if r.get("pnl_per_min") is not None else "too few" for r in readable_regimes(d["test"]["regimes"], P(d)["maker_fills"])] for d in ds]), "", "USD per minute. An asterisk means the 95% interval excludes zero.", ""]
    A(12, "Can simulator predictions be validated against live or paper execution?")
    L += ["Yes. `quantlob.research.live` defines the record a gateway has to write, and the same code already checks the models on unseen data:", "",
          table(["Market", "Predicted P(fill in 10 s)", "Actual", "Calibration error", "Skill", "Predicted 1 s markout", "Actual"], [[sym(d), pct(d["shadow"]["fill"]["mean_predicted"]), pct(d["shadow"]["fill"]["mean_actual"]), pct(d["shadow"]["fill"]["ece"]), f(d["shadow"]["fill"]["skill"], 3), f(d["shadow"]["markout"]["mean_predicted"]), f(d["shadow"]["markout"]["mean_actual"])] for d in ds]), "",
          "Skill compares the forecast with always predicting the average: 0 is no better, 1 is perfect. Averages are well calibrated; telling individual orders apart is much harder.", ""]
    L += ["## Data quality", "", table(["Market", "Events", "Check", "Result"], [[sym(d), f(d["dataset"]["events"], 0), *(("Failed quality checks over all sessions; warnings are for prices between ticks", f"0 of {sessions(d)}") if d.get("days") else ("Best quotes equal LOBSTER's own book; executions that hit the first order in our queue", f"{100 * d['dataset']['quality']['touch_match']:.3f}%; {pct(d['dataset']['quality']['exec_at_head_rate'])}") if d["day_clock"] else ("Every order equals an independent exchange snapshot", " and ".join(f"{round(c['match'] * c['orders_in_snapshot']):,} of {c['orders_in_snapshot']:,}" for c in snapshot_checks(d["dataset_name"]))))] for d in ds]), ""]
    L += [f"{sym(d)}: {gap_note(d['dataset']['quality']['repaired_gaps'], load_dataset(d['dataset_name']).t0, d['split']['test'])}\n" for d in ds if d["dataset"]["quality"].get("repaired_gaps")]
    p = Path(out or ROOT / "docs/results.md")
    p.write_text("\n".join(L))
    return str(p)
