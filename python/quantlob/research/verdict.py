"""The verdict: a fixed list of questions, answered by fixed rules from stored results.

Nothing is typed in by hand and no threshold depends on the dataset. Every answer carries the numbers it rests on. `confidence` is
confidence in an EDGE: HIGH needs every check, MEDIUM three quarters of them with at most one failure.
"""
from __future__ import annotations

from .analysis import MIN_FILLS, capacity_note

PASS, WEAK, FAIL, NONE = "PASS", "WEAK", "FAIL", "N/A"


def _q(key: str, title: str, grade: str, rule: str, evidence: str) -> dict:
    return dict(key=key, title=title, grade=grade, rule=rule, evidence=evidence)


def grade(doc: dict) -> dict:
    """`doc` is a study result (results/<dataset>.json)."""
    t, p = doc["test"], doc["primary"]
    m, mk = t["families"][p]["metrics"], t["markouts"]["all"]
    out = []

    # --- is the simulator itself believable on this market?
    r = doc["real_orders"]
    e = (r.get("edge") or {}).get("1s")
    if e:
        overlap = e["real"][1] <= e["virtual"][2] and e["virtual"][1] <= e["real"][2]
        g = FAIL if r["filled_before_order_ahead_by_queue"] else PASS if overlap else WEAK
        out.append(_q("queue_realism", "Queue realism", g, "Virtual orders never fill before the real order in front of them, and earn the same after one second (95% intervals overlap).",
                      f"{r['filled_before_order_ahead_by_queue']} of {r['n']:,} jumped the queue; {e['real'][0]:.2f} ticks real, {e['virtual'][0]:.2f} virtual"))
    # --- does the profit survive each cost of reality?
    q = {x["model"]: x["pnl_net"] for x in t["queue"]["rows"]}
    real = [q[k] for k in ("fifo", "depletion", "probabilistic", "conservative")]
    out.append(_q("queue_robustness", "Queue robustness", PASS if min(real) > 0 else FAIL if max(real) <= 0 else WEAK, "Net P&L is positive under all four queue models.",
                  f"{sum(v > 0 for v in real)} of 4 positive; naive model {q['naive']:+,.2f}, strict queue {q['fifo']:+,.2f}"))
    lat = [(x["latency_ms"], x["pnl_net"]) for x in t["latency"]["rows"]]
    near = [v for ms, v in lat if ms <= 5]
    here = next(v for ms, v in lat if ms == doc["latency_ms"])
    out.append(_q("latency_robustness", "Latency robustness", PASS if min(near) > 0 else WEAK if here > 0 else FAIL, "Net P&L is positive at every latency up to 5 ms.",
                  f"{sum(v > 0 for v in near)} of {len(near)} settings positive; {here:+,.2f} at {doc['latency_ms']:g} ms"))
    j = mk["horizons_ms"].index(1000) if mk["n"] else None
    if j is not None and m["maker_fills"] >= MIN_FILLS and mk["vs_price"]["ticks"][j] is not None:
        v, lo, hi = (mk["vs_price"][k][j] for k in ("ticks", "lo_ticks", "hi_ticks"))
        g = WEAK if lo is None else PASS if lo > 0 else FAIL if v <= 0 else WEAK
        out.append(_q("adverse_selection", "Adverse selection", g, "What a fill is worth after one second is above zero (95% interval).",
                      f"{v:+.2f} ticks per unit" + ("" if lo is None else f", {lo:.2f} to {hi:.2f}")))
    else:
        out.append(_q("adverse_selection", "Adverse selection", NONE, "What a fill is worth after one second is above zero (95% interval).", f"{m['maker_fills']} fills are too few to measure"))
    fees = {x["schedule"]: x["net"] for x in t["fees"]}
    base = fees.get(doc["fee_schedule"], m["pnl_net"])
    dear = min(fees.values())
    out.append(_q("cost_robustness", "Cost robustness", PASS if dear > 0 else WEAK if base > 0 else FAIL, "Net P&L is positive under every fee schedule tested.",
                  f"worst schedule {dear:+,.2f}, assumed schedule {base:+,.2f}"))
    net, inv = m["pnl_net"], m["pnl_inventory"]
    out.append(_q("profit_source", "Profit source", PASS if net > 0 and inv < 0.5 * net else WEAK if net > 0 and inv < net else FAIL, "There is a profit and less than half of it comes from holding inventory while the price moved.",
                  f"net {net:+,.2f}, of which inventory {inv:+,.2f}"))
    # --- is it more than luck?
    wf = doc["walk_forward"]
    w = wf.get("sharpe_session")
    good = m["sharpe_lo"] > 0 and w is not None and w > 0
    some = m["sharpe_session"] > 0 or (w or 0) > 0
    out.append(_q("out_of_sample", "Out-of-sample stability", PASS if good else WEAK if some else FAIL, "The test Sharpe is above zero (95% interval) and the walk-forward is positive.",
                  f"test {m['sharpe_session']:.2f} ({m['sharpe_lo']:.2f} to {m['sharpe_hi']:.2f}), walk-forward {'n/a' if w is None else format(w, '.2f')}"))
    d = t["dsr"]
    out.append(_q("multiple_testing", "Multiple testing", PASS if d["dsr"] > 0.95 else WEAK if d["dsr"] > 0.5 else FAIL, "The deflated Sharpe probability is above 0.95.",
                  f"{d['dsr']:.3f} after {d['trials']} configurations"))
    out.append(_q("sample_size", "Sample size", PASS if m["maker_fills"] >= 100 else WEAK if m["maker_fills"] >= 20 else FAIL, "At least 100 passive fills in the test window.", f"{m['maker_fills']} fills"))
    rows = t["capacity"]["rows"]
    limit, note = capacity_note(rows)
    label = "NONE" if all(x["pnl_net"] <= 0 for x in rows) else "UNSTABLE" if limit is None and "breakdown" not in note else "LIMITED" if limit else "OPEN"
    out.append(_q("capacity", "Capacity", label, "Where scaling up destroys the result. Only meaningful if there is an edge.", note))

    core = [x for x in out if x["key"] not in ("queue_realism", "capacity")]
    fails, passes = sum(x["grade"] == FAIL for x in core), sum(x["grade"] == PASS for x in core)
    edge = fails == 0 and passes == len(core)
    conf = "HIGH" if edge else "MEDIUM" if fails <= 1 and passes >= 0.75 * len(core) else "LOW"
    return dict(headline="ROBUST EDGE DETECTED" if edge else "NO ROBUST EDGE DETECTED", edge=edge, confidence=conf, questions=out, passed=passes, failed=fails, total=len(core),
                strategy=p, net=m["pnl_net"], sharpe=m["sharpe_session"], fills=m["maker_fills"])
