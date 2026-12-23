"""Report figures. One validated palette, fixed color per strategy, one axis per chart."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

INK, INK2, GRID, SURF = "#191919", "#666666", "#e4e4e4", "#ffffff"
BLUE, ORANGE, AQUA, YELLOW, RED = "#257de0", "#f47230", "#00b894", "#f2a600", "#dc3c3d"
STRAT = {"fixed": YELLOW, "avellaneda_stoikov": AQUA, "inventory_aware": ORANGE, "signal": BLUE}
LABEL = {"fixed": "Fixed spread", "avellaneda_stoikov": "Avellaneda-Stoikov", "inventory_aware": "Inventory-aware (GLFT)", "signal": "Signal-enhanced"}
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
                     "text.color": INK, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
                     "axes.axisbelow": True, "axes.titlesize": 11.5, "axes.titleweight": "bold", "axes.titlelocation": "left", "figure.facecolor": SURF,
                     "legend.frameon": False, "lines.linewidth": 2, "lines.solid_capstyle": "round"})


def _save(fig, path: Path) -> str:
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)
    return path.name


def _zero(ax, axis="y"):
    (ax.axhline if axis == "y" else ax.axvline)(0, color=INK2, lw=1)


def markout(mk: dict, path: Path) -> str:
    fig, ax = plt.subplots(figsize=(7, 3.6))
    x = np.arange(len(mk["all"]["horizons_ms"]))
    for k, c, n in (("buy", BLUE, "Passive buys"), ("sell", ORANGE, "Passive sells"), ("aggressive", AQUA, "Aggressive")):
        m = mk.get(k, {})
        if m.get("n", 0) < 5:
            continue
        y = np.array([np.nan if v is None else v for v in m["vs_price"]["ticks"]])
        lo, hi = (np.array([np.nan if v is None else v for v in m["vs_price"][q]], float) for q in ("lo_ticks", "hi_ticks"))
        ax.fill_between(x, lo, hi, color=c, alpha=0.1, lw=0)
        ax.plot(x, y, color=c, marker="o", ms=5, mec=SURF, label=f"{n} (n={m['n']})")
    _zero(ax)
    ax.set_xticks(x, [f"{h} ms" if h < 1000 else f"{h // 1000} s" for h in mk["all"]["horizons_ms"]])
    ax.set_ylabel("ticks per share")
    ax.set_title("Markout after a fill, spread included (95% band)")
    ax.legend()
    return _save(fig, path)


def waterfall(at: dict, path: Path, currency: str = "USD") -> str:
    parts = [("Spread\ncapture", at["pnl_spread_capture"]), ("Adverse\nselection", at["pnl_adverse_selection"]), ("Inventory", at["pnl_inventory"]),
             ("Slippage", at["pnl_slippage"]), ("Impact", at["pnl_impact"]), ("Fees and\nrebates", at["pnl_fees"])]
    fig, ax = plt.subplots(figsize=(7, 3.6))
    c = 0.0
    for i, (n, v) in enumerate(parts):
        ax.bar(i, v, bottom=c, width=0.55, color=BLUE if v >= 0 else RED)
        ax.annotate(f"{v:+,.2f}", (i, max(c, c + v)), textcoords="offset points", xytext=(0, 4), ha="center", fontsize=9)
        ax.plot([i - 0.28, i + 1.28], [c + v] * 2, color=INK2, lw=0.8)
        c += v
    ax.bar(len(parts), c, width=0.55, color=INK2)
    ax.annotate(f"{c:+,.2f}", (len(parts), max(c, 0)), textcoords="offset points", xytext=(0, 4), ha="center", fontsize=9, fontweight="bold")
    ax.set_xticks(range(len(parts) + 1), [n for n, _ in parts] + ["Net"])
    _zero(ax)
    ax.margins(y=0.15)
    ax.set_ylabel(currency)
    ax.set_title("Where the money came from")
    return _save(fig, path)


def curves(series: dict[str, tuple[np.ndarray, np.ndarray]], path: Path, title: str, currency: str = "USD") -> str:
    fig, ax = plt.subplots(figsize=(7, 3.6))
    for k, (t, y) in series.items():
        ax.plot(t, y, color=STRAT.get(k, INK2), label=LABEL.get(k, k), lw=2.4 if k == "signal" else 1.6)
    _zero(ax)
    ax.set_xlabel("minutes"), ax.set_ylabel(f"net P&L, {currency}"), ax.set_title(title), ax.legend(fontsize=9)
    return _save(fig, path)


def latency(rows: list[dict], path: Path) -> str:
    fig, ax = plt.subplots(1, 2, figsize=(9, 3.4))
    x = np.arange(len(rows))
    lab = [f"{r['latency_ms']:g}" for r in rows]
    y = [r["sharpe_session"] for r in rows]
    ax[0].fill_between(x, [r["sharpe_lo"] for r in rows], [r["sharpe_hi"] for r in rows], color=BLUE, alpha=0.1, lw=0)
    ax[0].plot(x, y, color=BLUE, marker="o", ms=6, mec=SURF)
    ax[1].plot(x, [r["adverse_selection_ticks"] if r["adverse_selection_ticks"] is not None else np.nan for r in rows], color=RED, marker="o", ms=6, mec=SURF)
    for a, t, u in ((ax[0], "Session Sharpe (95% band)", ""), (ax[1], "Adverse selection after 1 s", "ticks per share")):
        a.set_xticks(x, lab, fontsize=8), a.set_xlabel("tick-to-exchange latency, ms"), a.set_title(t), a.set_ylabel(u), _zero(a)
    return _save(fig, path)


def bars(names: list[str], vals: list[float], path: Path, title: str, unit: str) -> str:
    fig, ax = plt.subplots(figsize=(7, 0.55 * len(names) + 1.2))
    y = np.arange(len(names))[::-1]
    ax.barh(y, vals, height=0.5, color=[BLUE if v >= 0 else RED for v in vals])
    span = max(map(abs, vals)) or 1
    for i, v in zip(y, vals):
        ax.annotate(f"{v:,.2f}", (v, i), textcoords="offset points", xytext=(5 if v >= 0 else -5, 0), va="center", ha="left" if v >= 0 else "right", fontsize=9)
    ax.set_xlim(min(0, min(vals)) - 0.18 * span, max(0, max(vals)) + 0.18 * span)
    ax.set_yticks(y, names), ax.set_title(title), ax.set_xlabel(unit), _zero(ax, "x"), ax.grid(axis="y", visible=False)
    return _save(fig, path)


def capacity(rows: list[dict], path: Path) -> str:
    fig, ax = plt.subplots(1, 2, figsize=(9, 3.4))
    x = np.arange(len(rows))
    lab = [f"${r['capital'] / 1e6:g}M" if r["capital"] >= 1e6 else f"${r['capital'] / 1e3:g}k" for r in rows]
    ax[0].plot(x, [r["sharpe_session"] for r in rows], color=BLUE, marker="o", ms=6, mec=SURF)
    ax[1].plot(x, [r["return_on_capital_bps"] for r in rows], color=ORANGE, marker="o", ms=6, mec=SURF)
    for a, t, u in ((ax[0], "Session Sharpe", ""), (ax[1], "Return on capital", "bps for the session")):
        a.set_xticks(x, lab, fontsize=8), a.set_xlabel("capital"), a.set_title(t), a.set_ylabel(u), _zero(a)
    return _save(fig, path)


def queue_value(q: dict, path: Path) -> str:
    fig, ax = plt.subplots(figsize=(7, 3.4))
    r = q["rows"]
    x = [100 * a["place"] for a in r]
    ax.fill_between(x, [a["net_lo"] for a in r], [a["net_hi"] for a in r], color=BLUE, alpha=0.1, lw=0)
    ax.plot(x, [a["net_ticks"] for a in r], color=BLUE, marker="o", ms=6, mec=SURF)
    _zero(ax)
    ax.set_xlabel("share of the queue ahead of us when we join, % (0 = first in line, 100 = back)")
    ax.set_ylabel("ticks per filled share"), ax.set_title(f"Edge per fill after {q['mark_s']:g} s, rebate included, by place in the queue")
    return _save(fig, path)


def histogram(mc: dict, path: Path, currency: str = "USD") -> str:
    fig, ax = plt.subplots(figsize=(7, 3.2))
    e = np.array(mc["edges"])
    c = [BLUE if a >= 0 else RED for a in (e[:-1] + e[1:]) / 2]
    ax.bar(e[:-1], mc["hist"], width=np.diff(e) * 0.9, align="edge", color=c)
    ax.set_xlabel(f"net P&L, {currency}"), ax.set_ylabel("simulated sessions")
    ax.set_title(f"Resampled session P&L: loses in {mc['prob_loss']:.0%} of paths"), _zero(ax, "x")
    return _save(fig, path)


def reliability(rel: dict, path: Path) -> str:
    fig, ax = plt.subplots(figsize=(4.4, 4))
    x, y = [r["predicted"] for r in rel["rows"]], [r["actual"] for r in rel["rows"]]
    m = max(max(x), max(y)) * 1.1
    ax.plot([0, m], [0, m], color=INK2, lw=1.5, ls=(0, (6, 4)))
    ax.vlines(x, [r["lo"] for r in rel["rows"]], [r["hi"] for r in rel["rows"]], color=BLUE, lw=1.5)
    ax.plot(x, y, color=BLUE, marker="o", ms=7, mec=SURF, ls="none")
    ax.set_xlabel("predicted fill probability (10 s)"), ax.set_ylabel("actual fill rate"), ax.set_title("Fill model on unseen data")
    return _save(fig, path)
