"""LIVE MARKET SESSION REPORT: what a recorded session showed, as JSON, CSV and PDF. Every number is computed from the recorded files."""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path

import numpy as np

from .. import _core
from ..data.dataset import EXECUTE, SEC, TRADE
from ..metrics import attribution, compute_metrics, markouts
from .quality import MS
from .sessions import Session, compare

NAMES = list(_core.feature_names)
STATE = {0: "live", 1: "filled", 2: "cancelled", 3: "rejected", 4: "market order", 5: "in flight"}


def _stamp(ts: int | None) -> str:
    return "n/a" if not ts else time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(ts / SEC)) + f".{ts // MS % 1000:03d} UTC"


def series(s: Session) -> dict[str, np.ndarray]:
    """One row per second of the recorded part, from the tape."""
    ds, ins = s.dataset, s.dataset.instrument
    ev, tick, q = ds.events, ins.tick, ins.qty_scale
    r = _core.LiveMarket(dict(windows=[10, 50, 100, 500]), tick).feed(ev)
    k = r["at"] >= s.info["cut"]
    at, px, sz, x = r["at"][k], r["px"][k], r["sz"][k] / q, r["x"][k]
    f = lambda n: x[:, NAMES.index(n)]  # noqa: E731
    n = len(at)
    real = (ev["flags"] & 3) == 0
    cell = (ev["ts"] - (at[0] if n else 0)) // SEC
    keep = real & (cell >= 0) & (cell < n)
    hit = keep & np.isin(ev["type"], (EXECUTE, TRADE))
    add = lambda m, w=None: np.bincount(cell[m].astype(int), None if w is None else w[m], n)[:n] if n else np.zeros(0)  # noqa: E731
    size = r["qty"] / q
    b, st = r["ts"], r["state"] == 0
    c2 = (b - (at[0] if n else 0)) // SEC
    m2 = st & (c2 >= 0) & (c2 < n)
    return dict(ts=at, mid=(px[:, 0] + px[:, 10]) / 2 / ins.price_scale, spread_ticks=(px[:, 10] - px[:, 0]) / tick, bid=px[:, 0] / ins.price_scale, ask=px[:, 10] / ins.price_scale, bid_size=sz[:, 0], ask_size=sz[:, 10],
                bid_depth5=sz[:, :5].sum(1), ask_depth5=sz[:, 10:15].sum(1), depth10=sz.sum(1), imbalance=f("imb1"), imbalance5=f("imb5"), micro_dev=f("micro_dev"), vol_ticks=f("vol"),
                bought=add(hit & (ev["side"] < 0), size), sold=add(hit & (ev["side"] > 0), size), added=add(keep & (ev["type"] == 1), size), cancelled=add(keep & (ev["type"] == 2), size), events=add(keep),
                ofi=np.bincount(c2[m2].astype(int), r["ofi"][m2] / q, n)[:n] if n else np.zeros(0))


def trades(s: Session) -> dict[str, np.ndarray]:
    ev, ins = s.dataset.events, s.dataset.instrument
    m = np.isin(ev["type"], (EXECUTE, TRADE)) & ((ev["flags"] & 3) == 0) & (ev["ts"] >= s.info["cut"])
    e = ev[m]
    # an execution names an order, not a price: the price is that of the order
    r = _core.LiveMarket({}, ins.tick).feed(ev)
    return dict(ts=e["ts"], price=r["price"][m] / ins.price_scale, size=e["qty"] / ins.qty_scale, aggressor=np.where(e["side"] < 0, 1, -1), shown=(e["type"] == EXECUTE).astype(int), recv=s.meta["recv"][m])


def build(s: Session) -> dict:
    ds, ins, i = s.dataset, s.dataset.instrument, s.info
    x, tr = series(s), trades(s)
    n = len(x["ts"])
    minutes = n / 60
    d = x["mid"]
    cmp_ = json.loads((s.folder / "compare.json").read_text()) if (s.folder / "compare.json").exists() else compare(s)
    vol = float(tr["size"].sum())
    count = int(np.unique(tr["ts"]).size)
    market = dict(seconds=n, first_mid=float(d[0]) if n else None, last_mid=float(d[-1]) if n else None, low=float(d.min()) if n else None, high=float(d.max()) if n else None,
                  spread_mean_ticks=float(x["spread_ticks"].mean()) if n else None, spread_median_ticks=float(np.median(x["spread_ticks"])) if n else None, spread_mean_bps=float((x["spread_ticks"] * ins.tick_value / d).mean() * 1e4) if n else None,
                  volatility_ticks_per_sqrt_s=float(np.std(np.diff(d / ins.tick_value))) if n > 2 else None, volatility_1m_bps=float(np.std(np.diff(np.log(d[::60]))) * 1e4) if n > 300 else None,
                  depth_touch=float((x["bid_size"] + x["ask_size"]).mean() / 2) if n else None, depth5=float((x["bid_depth5"] + x["ask_depth5"]).mean() / 2) if n else None, depth5_value=float(((x["bid_depth5"] + x["ask_depth5"]) / 2 * d).mean()) if n else None,
                  imbalance_mean=float(x["imbalance"].mean()) if n else None, imbalance_abs=float(np.abs(x["imbalance"]).mean()) if n else None, ofi_sum=float(x["ofi"].sum()), ofi_std_1s=float(x["ofi"].std()) if n else None,
                  ofi_move_correlation=_corr(x["ofi"][:-1], np.diff(d)) if n > 30 else None, trades=count, trades_per_min=count / minutes if minutes else None, volume=vol, bought=float(tr["size"][tr["aggressor"] > 0].sum()), sold=float(tr["size"][tr["aggressor"] < 0].sum()),
                  largest_trade=float(tr["size"].max()) if len(tr["size"]) else None, added=float(x["added"].sum()), cancelled=float(x["cancelled"].sum()), events_per_s=float(x["events"].mean()) if n else None,
                  liquidity=float(np.median((x["bid_depth5"] + x["ask_depth5"]) / np.maximum(x["spread_ticks"], 1e-9))) if n else None)
    papers = []
    for k, p in enumerate(s.papers):
        r = s.paper_run(k)
        row = dict(label=p["label"], settings=p["about"].get("settings"), latency=p["about"].get("latency"), fees=p["about"].get("fees"), queue=p["about"].get("queue"), queue_kind=p["about"].get("queue_kind"), start=p["start"], end=p["end"], status=p["status"], reason=p["reason"], commands=p["controls"], orders=len(r.orders))
        f, o = r.fills, r.orders
        parts = attribution(r)
        passive = o[(o["aggressive"] == 0) & (o["ts_arrive"] > 0)]
        row |= dict(pnl=parts, fills=len(f), maker_fills=int((f["maker"] == 1).sum()), position=float(r.equity[-1]["pos"]) / ins.qty_scale, largest_position=float(np.abs(f["pos_after"]).max() / ins.qty_scale) if len(f) else 0.0,
                    fill_rate=float((passive["filled"] > 0).mean()) if len(passive) else None, queue_ahead_median=float(np.median(passive["ahead0"])) / ins.qty_scale if len(passive) else None,
                    predicted_fill=float(np.nanmean(passive["p_fill"])) if len(passive) else None, modeled_latency_ms=sum(p["config"]["latency"][z] for z in ("feed_ns", "decision_ns", "network_ns", "exchange_ns")) / MS)
        if len(f) > 1 and r.t1 - r.t0 > 60 * SEC:
            m = compute_metrics(r)
            row |= dict(metrics={z: m.get(z) for z in ("sharpe_session", "sharpe_lo", "sharpe_hi", "max_drawdown", "adverse_selection_ticks", "half_spread_captured_ticks", "realized_half_spread_ticks", "inventory_std", "time_to_fill_median_s", "late_cancels", "reject_rate")}, markouts=markouts(r))
        papers.append(row)
    return dict(title="LIVE MARKET SESSION REPORT", execution="PAPER ONLY, NO REAL ORDERS", id=s.id, instrument=ins.symbol, venue=i["venue"], level=i.get("level"), start=_stamp(i["cut"]), end=_stamp(ds.t1), start_ns=i["cut"], end_ns=ds.t1, minutes=minutes, events=int((ds.events["ts"] >= i["cut"]).sum()), messages=i.get("lines"),
                market=market, quality=i.get("quality"), incidents=i.get("incidents"), audits=i.get("audits"), clock=i.get("clock"), latency=i.get("latency"), paper=papers, comparison=cmp_, files=dict(tape_sha=ds.sha, raw_sha=i.get("raw_sha"), bytes=i.get("size")),
                caveats=[f"{minutes:.0f} minutes of one market. Nothing here speaks for other times.", "Paper fills assume that nobody reacts to our orders. Fees are assumed schedules, not a bill.",
                         "Queue places follow from order-level data." if i.get("level") == "L3" else "This feed shows sizes per price only: every queue place is an ESTIMATE.", "Delays are measured on this computer and its connection."])


def _corr(a: np.ndarray, b: np.ndarray) -> float | None:
    return float(np.corrcoef(a, b)[0, 1]) if len(a) > 2 and a.std() > 0 and b.std() > 0 else None


def write(s: Session) -> dict:
    """All files of the report, next to the session."""
    from ..research.study import clean
    doc, out = clean(build(s)), s.folder
    (out / "report.json").write_text(json.dumps(doc, indent=1, default=float))
    ins = s.dataset.instrument

    def table(name: str, cols: dict[str, np.ndarray]) -> None:
        with (out / name).open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(cols)
            w.writerows(zip(*(v.tolist() for v in cols.values())))
    x, tr = series(s), trades(s)
    table("seconds.csv", dict(exchange_time_ns=x.pop("ts")) | {k: np.round(v, 10) for k, v in x.items()})
    table("trades.csv", dict(exchange_time_ns=tr["ts"], receive_time_ns=tr["recv"], price=tr["price"], size=tr["size"], aggressor=np.where(tr["aggressor"] > 0, "BUY", "SELL"), displayed=tr["shown"]))
    q, tk = ins.qty_scale, ins.tick_value
    for name in ("orders", "fills"):
        parts = []
        for k, p in enumerate(s.papers):
            a = s.paper(k)[name]
            n = np.full(len(a), p["label"], object)
            parts.append(dict(account=n, number=np.arange(len(a)), side=np.where(a["side"] > 0, "BUY", "SELL"), price=a["price"] / ins.price_scale, size=a["qty"] / q, filled=a["filled"] / q, state=np.array([STATE[z] for z in a["status"]], object), by=np.where(a["manual"], "operator", "strategy"), decided_ns=a["ts_decision"], sent_ns=a["ts_send"], arrived_ns=a["ts_arrive"], ended_ns=a["ts_end"],
                              queue_ahead_at_arrival=a["ahead0"] / q, traded_ahead=a["executed_ahead"] / q, cancelled_ahead=a["cancelled_ahead"] / q, estimated_fill_probability=a["p_fill"], reservation_ticks=a["reservation"], half_spread_ticks=a["half_spread"], signal_ticks=a["alpha"]) if name == "orders" else
                         dict(account=n, time_ns=a["ts"], order=a["order"], side=np.where(a["side"] > 0, "BUY", "SELL"), price=a["price"] * tk, size=a["qty"] / q, maker=a["maker"], fee=a["fee"], impact=a["impact"], mid_before_ticks=a["mid_pre"], position_after=a["pos_after"] / q, queue_ahead_at_arrival=a["ahead0"] / q, waited_ms=a["age_ns"] / MS))
        if parts:
            table(f"paper_{name}.csv", {c: np.concatenate([z[c] for z in parts]) for c in parts[0]})
    pdf(s, doc, out / "report.part")
    (out / "report.part").replace(out / "report.pdf")  # the last file: whoever sees it can use all of them
    return doc


def pdf(s: Session, d: dict, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages
    INK, MUTE, BID, ASK = "#14181d", "#5b6570", "#1f6fc4", "#c9501c"
    plt.rcParams.update({"font.size": 7.5, "axes.spines.top": False, "axes.spines.right": False, "axes.edgecolor": "#b9c0c7", "axes.linewidth": 0.6, "xtick.color": MUTE, "ytick.color": MUTE, "axes.titlesize": 8, "axes.titlelocation": "left", "axes.titleweight": "bold", "lines.linewidth": 0.9, "pdf.fonttype": 42})
    m, x, ccy = d["market"], series(s), s.dataset.instrument.currency
    f = lambda v, n=2: "n/a" if v is None else f"{v:,.{n}f}"  # noqa: E731
    t = (x["ts"] - x["ts"][0]) / SEC / 60 if len(x["ts"]) else np.zeros(0)

    def page(pdfs, title: str):
        fig = plt.figure(figsize=(8.27, 11.69))
        fig.text(0.07, 0.965, title, size=14, weight="bold", color=INK)
        fig.text(0.07, 0.95, f"{d['instrument']}, {d['venue']}   {d['start']} to {d['end']}   PAPER EXECUTION, NO REAL ORDERS", size=7.5, color=MUTE)
        fig.text(0.07, 0.025, f"QUANTLOB   session {d['id']}", size=6.5, color=MUTE)
        return fig

    def rows(fig, x0, y, width, title, items, step=0.0145):
        fig.text(x0, y, title, size=8.5, weight="bold", color=INK)
        y -= 0.008
        for a, b in items:
            y -= step
            fig.text(x0, y, a, size=7.5, color=MUTE)
            fig.text(x0 + width, y, b, size=7.5, color=INK, ha="right", family="monospace")
        return y

    def chart(fig, box, title, draw, unit=""):
        ax = fig.add_axes(box)
        ax.set_title(title, color=INK)
        draw(ax)
        ax.grid(axis="y", color="#e6e9ec", linewidth=0.5)
        ax.set_axisbelow(True)
        ax.set_ylabel(unit, color=MUTE, size=6.5)
        return ax
    with PdfPages(path, metadata={"Title": f"QUANTLOB live session {d['id']}"}) as out:
        fig = page(out, "Live market session report")
        rows(fig, 0.07, 0.915, 0.40, "Session", [("Instrument", d["instrument"]), ("Venue", d["venue"]), ("Data", "order by order" if d["level"] == "L3" else "sizes per price"), ("Length", f"{d['minutes']:.1f} min"), ("Messages received", f(d["messages"], 0)), ("Market events", f(d["events"], 0)), ("Events per second", f(m["events_per_s"], 1)), ("Trades", f"{m['trades']}, {f(m['trades_per_min'], 1)} per min"),
                                                           ("Volume", f(m["volume"], 4)), ("Bought / sold by aggressors", f"{f(m['bought'], 4)} / {f(m['sold'], 4)}")])
        rows(fig, 0.53, 0.915, 0.40, "Market", [("Mid, first / last", f"{f(m['first_mid'])} / {f(m['last_mid'])}"), ("Average spread", f"{f(m['spread_mean_ticks'], 1)} ticks, {f(m['spread_mean_bps'], 2)} bps"), ("Volatility", f"{f(m['volatility_ticks_per_sqrt_s'], 1)} ticks per root second"), ("Depth at the best price", f(m["depth_touch"], 4)), ("Depth, five levels", f"{f(m['depth5'], 3)}, {f(m['depth5_value'], 0)} {ccy}"),
                                                          ("Imbalance, mean / size", f"{f(m['imbalance_mean'])} / {f(m['imbalance_abs'])}"), ("OFI, sum", f(m["ofi_sum"], 2)), ("OFI against next move", f(m["ofi_move_correlation"], 2)), ("Added / cancelled", f"{f(m['added'], 0)} / {f(m['cancelled'], 0)}"), ("Liquidity, size per tick", f(m["liquidity"], 3))])
        if len(t) > 1:
            chart(fig, [0.10, 0.60, 0.83, 0.13], "Mid price", lambda a: a.plot(t, x["mid"], color=INK), ccy)
            chart(fig, [0.10, 0.435, 0.38, 0.12], "Spread", lambda a: a.plot(t, x["spread_ticks"], color=INK), "ticks")
            chart(fig, [0.55, 0.435, 0.38, 0.12], "Depth, five levels", lambda a: (a.plot(t, x["bid_depth5"], color=BID, label="bids"), a.plot(t, x["ask_depth5"], color=ASK, label="asks"), a.legend(frameon=False, fontsize=6.5)), "units")
            chart(fig, [0.10, 0.27, 0.38, 0.12], "Aggressive volume per second", lambda a: (a.bar(t, x["bought"], width=1 / 60, color=BID), a.bar(t, -x["sold"], width=1 / 60, color=ASK), a.axhline(0, color=MUTE, lw=0.5)), "bought up, sold down")
            chart(fig, [0.55, 0.27, 0.38, 0.12], "Order flow imbalance, cumulative", lambda a: (a.plot(t, np.cumsum(x["ofi"]), color=INK), a.axhline(0, color=MUTE, lw=0.5)), "units")
            chart(fig, [0.10, 0.105, 0.38, 0.12], "Order book imbalance", lambda a: (a.plot(t, x["imbalance5"], color=INK), a.set_ylim(-1, 1), a.axhline(0, color=MUTE, lw=0.5), a.set_xlabel("minutes", color=MUTE)), "five levels")
            chart(fig, [0.55, 0.105, 0.38, 0.12], "Messages per second", lambda a: (a.plot(t, x["events"], color=INK), a.set_xlabel("minutes", color=MUTE)))
        out.savefig(fig)
        plt.close(fig)

        fig = page(out, "Data quality, delays and replay")
        q, c = d["quality"] or {}, d["clock"] or {}
        y1 = rows(fig, 0.07, 0.915, 0.40, "Data quality", [(a, f(q.get(k), 0)) for a, k in (("Sequence gaps", "gaps"), ("Trade gaps", "trade_gaps"), ("Duplicates", "duplicates"), ("Malformed messages", "malformed"), ("Impossible values", "invalid"), ("Stale messages", "stale"), ("Unknown orders", "unknown"), ("Resynchronizations", "resyncs"), ("Crossed books", "crossed"), ("Locked books", "locked"), ("Trades confirmed twice", "confirmed"))])
        lat = d["latency"] or {}
        lab = dict(feed="Exchange stamp to receipt *", decode="Decoding", queue="Waiting for the thread", group="Waiting for the rest of a batch", normalize="Normalizing", book="Book update", analytics="Analytics", strategy="Strategies and paper orders", record="Recording", total="Receipt to all done")
        rows(fig, 0.53, 0.915, 0.40, "Delays, MEASURED, median / 99%, ms", [(lab[k], "n/a" if not lat.get(k) else f"{lat[k]['p50'] / MS:,.3f} / {lat[k]['p99'] / MS:,.3f}") for k in lab])
        fig.text(0.53, 0.745, f"* includes the difference of the two clocks, estimated at {f(c.get('offset_ms'), 1)} ms (exchange minus local)", size=6.5, color=MUTE)
        y = min(y1, 0.74) - 0.035
        cmp_ = d["comparison"]
        fig.text(0.07, y, "Live against replay", size=8.5, weight="bold", color=INK)
        fig.text(0.07, y - 0.016, cmp_["verdict"], size=8, weight="bold", color="#1b7f3b" if cmp_["verdict"].startswith("REPLAY REPRODUCES") else "#b3261e")
        y -= 0.034
        for k, h in ((0.07, "Metric"), (0.46, "Live"), (0.62, "Replay"), (0.76, "Largest difference"), (0.93, "Different")):
            fig.text(k, y, h, size=7, color=MUTE, ha="left" if k == 0.07 else "right")
        for r in cmp_["rows"]:
            y -= 0.0145
            v = lambda z: z if isinstance(z, str) else f(z, 0 if isinstance(z, int) or (z is not None and float(z).is_integer()) else 4)  # noqa: E731
            for k, h in ((0.07, r["metric"]), (0.46, v(r["live"])), (0.62, v(r["replay"])), (0.76, f"{r['worst']:.3g}"), (0.93, f"{r['different']:,} of {r['compared']:,}")):
                fig.text(k, y, h, size=7, color=INK if r["status"] == "ok" else "#b3261e", ha="left" if k == 0.07 else "right", family=None if k == 0.07 else "monospace")
        if d["incidents"]:
            y -= 0.035
            fig.text(0.07, y, "What happened", size=8.5, weight="bold", color=INK)
            for z in d["incidents"][-14:]:
                y -= 0.0145
                fig.text(0.07, y, _stamp(z["at"])[11:23], size=7, color=MUTE, family="monospace")
                fig.text(0.19, y, f"{z['what']}   {z['detail']}"[:110], size=7, color=INK)
        out.savefig(fig)
        plt.close(fig)

        for k, p in enumerate(d["paper"]):
            r = s.paper_run(k)
            fig = page(out, f"Paper account: {p['label'].replace('_', ' ')}")
            a, g = p["pnl"], p.get("metrics") or {}
            rows(fig, 0.07, 0.915, 0.40, "Account", [("Status", p["status"].lower()), ("Orders", f(p["orders"], 0)), ("Fills, passive", f"{p['fills']}, {p['maker_fills']}"), ("Fill rate", "n/a" if p["fill_rate"] is None else f"{100 * p['fill_rate']:.2f}%"), ("If left alone for 10 s, ESTIMATED", "n/a" if p["predicted_fill"] is None else f"{100 * p['predicted_fill']:.1f}% filled"), ("Position at the end", f(p["position"], 5)), ("Largest position", f(p["largest_position"], 5)), ("Order delay, MODELED", f"{p['modeled_latency_ms']:.1f} ms"), ("Queue model", f"{p['queue']}, {p['queue_kind']}"), ("Fees, ASSUMED", str(p["fees"]))])
            rows(fig, 0.53, 0.915, 0.40, f"P&L, {ccy}", [("Spread capture", f(a["spread_capture"], 4)), ("Adverse selection, 1 s", f(a["adverse_selection"], 4)), ("Inventory", f(a["inventory"], 4)), ("Slippage", f(a["slippage"], 4)), ("Impact", f(a["impact"], 4)), ("Fees", f(a["fees"], 4)), ("Net", f(a["net"], 4)), ("Largest drawdown", f(g.get("max_drawdown"), 4)), ("Adverse selection per unit, ticks", f(g.get("adverse_selection_ticks"), 1)), ("Median wait for a fill, s", f(g.get("time_to_fill_median_s"), 2))])
            e, ins = r.equity, r.instrument
            tt = (e["ts"] - r.t0) / SEC / 60
            net = e["cash"] + e["pos"] / ins.qty_scale * e["mid"] * ins.tick_value - e["fees"] - e["impact"]
            chart(fig, [0.10, 0.58, 0.83, 0.13], "Net P&L", lambda b: (b.plot(tt, net, color=INK), b.axhline(0, color=MUTE, lw=0.5)), ccy)
            chart(fig, [0.10, 0.415, 0.83, 0.12], "Position", lambda b: (b.step(tt, e["pos"] / ins.qty_scale, color=INK, where="post"), b.axhline(0, color=MUTE, lw=0.5)), "units")
            keys = ("spread_capture", "adverse_selection", "inventory", "slippage", "impact", "fees", "net")
            chart(fig, [0.10, 0.235, 0.38, 0.13], "Where it came from", lambda b: (b.bar(range(7), [a[z] for z in keys], color=["#1b7f3b" if a[z] > 0 else "#b3261e" for z in keys], width=0.6), b.set_xticks(range(7), ["spread", "adverse", "invent.", "slip.", "impact", "fees", "net"], size=6.5), b.axhline(0, color=MUTE, lw=0.5)), ccy)
            mk = p.get("markouts")
            if mk and mk.get("n"):
                h = [z / 1000 for z in mk["horizons_ms"]]
                chart(fig, [0.55, 0.235, 0.38, 0.13], f"Value of a fill after a while, {mk['n']} fills", lambda b: (b.semilogx(h, [np.nan if z is None else z for z in mk["vs_price"]["ticks"]], color=INK, marker="o", ms=2.5), b.axhline(0, color=MUTE, lw=0.5), b.set_xlabel("seconds", color=MUTE)), "ticks")
            fig.text(0.07, 0.17, "Settings", size=8.5, weight="bold", color=INK)
            fig.text(0.07, 0.163, f"{p['settings']}. Delay: {p['latency']}", size=7, color=INK, wrap=True, va="top")
            for j, z in enumerate(p["commands"][-6:]):
                fig.text(0.07, 0.128 - 0.0135 * j, f"{_stamp(z['at'])[11:23]}   {z['op']}", size=7, color=MUTE, family="monospace")
            out.savefig(fig)
            plt.close(fig)
        fig = page(out, "What this report does not show")
        for j, z in enumerate(d["caveats"] + cmp_["not_compared"]):
            fig.text(0.07, 0.905 - 0.03 * j, z, size=8, color=INK, wrap=True)
        out.savefig(fig)
        plt.close(fig)


__all__ = ["build", "write", "series", "trades"]
