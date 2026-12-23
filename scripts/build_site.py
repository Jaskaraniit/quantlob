"""The public website: landing page, documentation, research report and the terminal. python scripts/build_site.py [--static] [--out FOLDER]

Everything is made from what is in the repository: pages from docs/*.md, numbers from results/, charts from the published studies, the
terminal and the picture on the first page from the synthetic market. Nothing is typed in twice.

--static   for a host without the server behind it (GitHub Pages): the terminal then says that live data and paper trading run locally.
"""
from __future__ import annotations

import argparse
import base64
import html
import json
import re
import shutil
import sys
import time
from pathlib import Path

import markdown
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from quantlob import _core, about, published  # noqa: E402
from quantlob.data.dataset import SEC  # noqa: E402

SITE = ROOT / "site"
PAGES = [  # (file in docs/ or in the root, title in the menu, group)
    ("getting-started", "Getting started", "Start"), ("architecture", "Architecture", "Start"), ("data", "Data", "Start"),
    ("order-book", "Order book", "Models"), ("queue-model", "Queue model", "Models"), ("latency-model", "Latency model", "Models"), ("execution", "Execution", "Models"), ("strategies", "Strategies", "Models"),
    ("research", "Research report", "Research"), ("results", "All results", "Research"), ("audit", "Screens and model check", "Research"), ("verification", "Verification", "Research"), ("REPRODUCIBILITY", "Reproducibility", "Research"), ("BENCHMARKS", "Benchmarks", "Research"),
    ("live", "Live data", "Operation"), ("paper", "Paper trading", "Operation"), ("deployment", "Deployment", "Operation"), ("limitations", "Limitations", "Operation"),
]
SHOTS = [("command-center", "Command Center", "What is going on in this market, and is anything wrong?"), ("market-view", "Market View", "Price, book and trades with our orders in them"), ("order-book", "Order Book", "Every order in its queue, and our place among them"),
         ("heatmap", "Depth heatmap", "Where size rests, and how it moves"), ("event-timeline", "Event Timeline", "From the market event to the P&L, on one axis"), ("order-inspector", "Order Inspector", "One order from decision to P&L"),
         ("why-this-quote", "Why This Quote", "The terms that add up to a price"), ("attribution", "P&L attribution", "Which part of trading made or lost it"), ("model-validation", "Model Validation", "Forecasts against what happened, on 22 sessions"),
         ("live-desk", "Live Desk", "Bitstamp BTC/USD, order by order"), ("paper-desk", "Paper Desk", "Paper strategies with their limits"), ("observatory", "Observatory", "Is every part of the system working?")]
e = html.escape


# ---------------------------------------------------------------- charts
def locked_tests() -> str:
    """Session Sharpe of the chosen strategy on every locked test, with its interval."""
    rows, names = published.index()["datasets"], {}
    for m in rows:
        names[m["name"]] = m["market"] + (" 2012" if m["source_key"] == "lobster" else "")
    L, W, H, top, lim = 104, 860, 21, 40, 7.0
    x = lambda v: L + (min(lim, max(-lim, v)) + lim) / (2 * lim) * 560  # noqa: E731
    out = [f'<svg viewBox="0 0 {W} {top + H * len(rows) + 30}" role="img" aria-label="Session Sharpe ratio of the chosen strategy on 22 locked tests with 95 percent intervals. No interval lies above zero." font-family="\'IBM Plex Sans Condensed\', \'Arial Narrow\', sans-serif" font-size="13">',
           f'<rect width="100%" height="100%" fill="#0e0f0f"/><text x="{L}" y="18" fill="#a8a69e">Session Sharpe ratio, 95% interval</text><text x="{W - 12}" y="18" fill="#a8a69e" text-anchor="end">Net P&amp;L, USD</text>']
    for v in (-6, -4, -2, 0, 2, 4, 6):
        out.append(f'<line x1="{x(v):.1f}" x2="{x(v):.1f}" y1="{top - 10}" y2="{top + H * len(rows)}" stroke="{"#7f7e77" if v == 0 else "#262927"}"/><text x="{x(v):.1f}" y="{top + H * len(rows) + 18}" fill="#7f7e77" text-anchor="middle">{str(v).replace("-", "−")}</text>')
    for i, m in enumerate(rows):
        y, few = top + H * i + 8, m["fills"] < 20
        c = "#7f7e77" if few else "#338ced"
        out.append(f'<g><title>{e(names[m["name"]])}: Sharpe {m["sharpe"]:.2f} ({m["sharpe_lo"]:.2f} to {m["sharpe_hi"]:.2f}), {m["fills"]} fills, net {m["net"]:.2f} USD</title><rect x="0" y="{y - H / 2:.1f}" width="{W}" height="{H}" fill="transparent"/><text x="12" y="{y + 4}" fill="#e9e6de">{e(names[m["name"]])}</text>'
                   f'<line x1="{x(m["sharpe_lo"]):.1f}" x2="{x(m["sharpe_hi"]):.1f}" y1="{y}" y2="{y}" stroke="{c}" stroke-width="2"/><circle cx="{x(m["sharpe"]):.1f}" cy="{y}" r="4" fill="{c}" stroke="#0e0f0f" stroke-width="1.5"/>'
                   f'<text x="{W - 12}" y="{y + 4}" fill="#e9e6de" text-anchor="end" style="font-variant-numeric:tabular-nums">{m["net"]:+,.2f}{" *" if few else ""}</text></g>'.replace("+-", "-"))
    return "".join(out).replace('">-', '">−') + f'<text x="12" y="{top + H * len(rows) + 18}" fill="#7f7e77">* under 20 fills</text></svg>'


def behaviors() -> str:
    """Share of the sessions on which each tested behavior holds, with its interval and the limits of the rule."""
    rows = sorted(published.document("cross")["behaviors"], key=lambda b: -b["share"])
    L, W, H, top = 470, 860, 27, 40
    x = lambda v: L + v * 300  # noqa: E731
    out = [f'<svg viewBox="0 0 {W} {top + H * len(rows) + 28}" role="img" aria-label="Share of the sessions on which each of nine behaviors holds" font-family="\'IBM Plex Sans Condensed\', \'Arial Narrow\', sans-serif" font-size="13">',
           f'<rect width="100%" height="100%" fill="#0e0f0f"/><rect x="{x(0.8):.1f}" y="{top - 12}" width="{x(1) - x(0.8):.1f}" height="{H * len(rows) + 6}" fill="#161817"/><text x="{x(0.8) + 4:.1f}" y="18" fill="#a8a69e">general, 80% or more</text><text x="12" y="18" fill="#a8a69e">Behavior</text>']
    for v in (0, 0.25, 0.5, 0.75, 1):
        out.append(f'<line x1="{x(v):.1f}" x2="{x(v):.1f}" y1="{top - 12}" y2="{top + H * len(rows) - 6}" stroke="#262927"/><text x="{x(v):.1f}" y="{top + H * len(rows) + 12}" fill="#7f7e77" text-anchor="middle">{v:.0%}</text>')
    for i, b in enumerate(rows):
        y = top + H * i + 6
        out.append(f'<g><title>{e(b["text"])}: {b["yes"]} of {b["known"]} sessions, 95% interval {b["lo"]:.0%} to {b["hi"]:.0%}</title><rect x="0" y="{y - H / 2:.1f}" width="{W}" height="{H}" fill="transparent"/><text x="12" y="{y + 4}" fill="#e9e6de">{e(short(b["text"]))}</text>'
                   f'<line x1="{x(b["lo"]):.1f}" x2="{x(b["hi"]):.1f}" y1="{y}" y2="{y}" stroke="#338ced" stroke-width="2"/><circle cx="{x(b["share"]):.1f}" cy="{y}" r="4" fill="#338ced" stroke="#0e0f0f" stroke-width="1.5"/><text x="{W - 12}" y="{y + 4}" fill="#e9e6de" text-anchor="end">{b["yes"]} of {b["known"]}</text></g>')
    return "".join(out) + "</svg>"


def short(t: str) -> str:
    return {"After a passive fill the price moves against the market maker within one second": "After a passive fill the price moves against the maker within 1 s", "Real resting orders lose to the aggressor as well: the realized spread after one second is negative": "Resting orders of others lose to the aggressor as well",
            "Reading order flow reduces adverse selection against fixed quoting": "Reading order flow reduces adverse selection"}.get(t, t)


CHARTS = dict(locked_tests=locked_tests, behaviors=behaviors)


# ------------------------------------------------ the picture on the first page
def hero() -> str:
    """Twenty minutes of the synthetic book: size at every price through time, the mid, and where our quotes filled."""
    from quantlob.terminal.frames import View
    v = View("demo_SYNTH")
    _, r, _ = v.result(v.ids()[v.doc["primary"]])
    ins, cols, rows = v.ds.instrument, 900, 96
    t0, t1 = v.t0 + 60 * SEC, v.t0 + 1260 * SEC
    ts, px, _ = _core.book_series(v.events, 1, SEC)
    keep = (ts >= t0) & (ts < t1)
    mid = (px[keep, 0] + px[keep, 1]) / 2 / ins.tick
    p0 = int(round((mid.min() + mid.max()) / 2)) - rows // 2
    g = _core.depth_grid(v.events, t0, t1, cols, p0 * ins.tick, ins.tick, rows) / ins.qty_scale
    peak = float(np.quantile(g[g > 0], 0.98))
    f = r.fills[(r.fills["maker"] == 1) & (r.fills["ts"] >= t0) & (r.fills["ts"] < t1)]
    step = max(1, len(mid) // 900)
    doc = dict(cols=cols, rows=rows, peak=peak, tick=ins.tick / ins.price_scale, p0=p0, t0=int(t0 // SEC % 86400), seconds=int((t1 - t0) // SEC), grid=base64.b64encode((np.sqrt(np.minimum(g / peak, 1)) * 255).round().astype(np.uint8).tobytes()).decode(),
               mid=[round(float(x), 1) for x in mid[::step]], fills=[[round((int(a) - t0) / (t1 - t0), 4), int(b // ins.tick), int(s)] for a, b, s in zip(f["ts"], f["price"], f["side"])][::4])
    return "const HERO=" + json.dumps(doc, separators=(",", ":")) + ";\n"


# ---------------------------------------------------------------- pages
def facts() -> dict:
    """Every number on the landing page, from the stored records."""
    load = lambda n: json.loads((ROOT / f"results/{n}.json").read_text())  # noqa: E731
    i, b, t, x = published.index(), load("benchmark"), load("tests"), published.document("cross")
    ses = [s for m in i["markets"] for s in m["sessions"]]
    a = about.about()
    return dict(studies=len(i["datasets"]), markets=len(i["markets"]), sessions=len(ses), messages=f"{sum(s['events'] for s in ses) / 1e6:.0f}", edges=sum(m["headline"].startswith("ROBUST") for m in i["datasets"]), passed=sum(s["passed"] for s in t["suites"]), failed=sum(s["failed"] for s in t["suites"]), tested=t["when"],
                sim=f"{b['real']['sim_events_per_s'] / 1e6:.1f}", tape=f"{b['sweep_events_per_s'] / 1e6:.1f}", cpu=b["cpu"], general=x["answer"]["general"], behaviors=x["answer"]["tested"], noise=f"{x['answer']['median_i2']:.0%}", tests=x["answer"]["tests"], profitable=x["answer"]["profitable_tests"],
                losses=sum(s["test"]["below"] for s in x["edges"].values()), version=a["version"], commit=a["commit"], built=a["built"], engine=a["engine"], data=a["data"], github=a["links"]["github"] or "", year=time.strftime("%Y"))


def shell(title: str, body: str, up: str, f: dict, cls: str = "", desc: str = "") -> str:
    nav = "".join(f'<a href="{up}{h}">{t}</a>' for h, t in (("terminal/index.html", "Terminal"), ("docs/index.html", "Documentation"), ("research.html", "Research"), ("docs/architecture.html", "Architecture"))) + f'<a href="{f["github"]}">GitHub</a>'
    mark = '<svg viewBox="0 0 17 17" width="20" height="20" aria-hidden="true"><path d="M1 3h9M1 6h6M1 9h4" stroke="#338ced" stroke-width="2"/><path d="M16 14H7M16 11h-6M16 8h-4" stroke="#e76624" stroke-width="2"/></svg>'
    icon = "data:image/svg+xml," + "%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 17 17'%3E%3Crect width='17' height='17' fill='%23090a0a'/%3E%3Cpath d='M1 3h9M1 6h6M1 9h4' stroke='%23338ced' stroke-width='2'/%3E%3Cpath d='M16 14H7M16 11h-6M16 8h-4' stroke='%23e76624' stroke-width='2'/%3E%3C/svg%3E"
    foot = f'''<footer><div><p><b>Research and simulation.</b> Paper execution is not real execution, model assumptions are not exchange reality, and past results do not promise future ones. No real order can be sent with this software.</p>
<p>Data on this site: a synthetic market, marked DEMO DATA, and statistics of studies on exchange data. No market data of an exchange are published here. <a href="{up}docs/data.html">Data policy</a></p></div>
<dl><div><dt>Version</dt><dd>{f["version"]}</dd></div><div><dt>Commit</dt><dd><a href="{f["github"]}/commit/{f["commit"].rstrip("+")}">{f["commit"]}</a></dd></div><div><dt>Built</dt><dd>{f["built"]}</dd></div><div><dt>Engine</dt><dd>{f["engine"]}</dd></div><div><dt>Data</dt><dd>{f["data"]}</dd></div></dl></footer>'''
    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{e(title)}</title>
<meta name="description" content="{e(desc or "Market microstructure research: order book replay, queue position, latency, fills, model validation and paper trading. No real orders.")}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="{icon}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=IBM+Plex+Sans+Condensed:wght@400;500;600&family=IBM+Plex+Sans:wght@400;500;600&display=swap" rel="stylesheet">
<link rel="stylesheet" href="{up}site.css">
</head>
<body class="{cls}">
<a class="skip" href="#content">Skip to the content</a>
<header class="bar"><a class="brand" href="{up}index.html">{mark}QUANTLOB</a><nav aria-label="Main">{nav}</nav></header>
{body}
{foot}
</body>
</html>
'''


def source(name: str) -> Path:
    return ROOT / f"{name}.md" if name.isupper() else ROOT / f"docs/{name}.md"


def link(href: str, github: str) -> str:
    """Links between Markdown files become links between pages; other files are shown on GitHub."""
    if re.match(r"https?:|#|mailto:", href):
        return href
    path, _, at = href.partition("#")
    name = Path(path).stem
    if path.endswith(".md") and any(name == p[0] for p in PAGES):
        return f"{name.lower()}.html" + (f"#{at}" if at else "")
    if path.endswith((".pdf", ".svg", ".webp", ".png")):
        return Path(path).name if path.endswith(".pdf") else "../" + re.sub(r"^(\.\./|docs/)*", "", path)
    return f"{github}/blob/main/" + (path if not path.startswith("..") else re.sub(r"^(\.\./)+", "", path))


def page(name: str, f: dict) -> tuple[str, str]:
    """(title, HTML) of a Markdown file."""
    text = source(name).read_text()
    names = {n: t for n, t, _ in PAGES}
    text = re.sub(r"\[`?(?:docs/)?([\w-]+)\.md`?\](?=\()", lambda m: f"[{names.get(m[1], m[1])}]", text)  # on the website a page has a title, not a file name
    text = re.sub(r"```mermaid.*?```", "\n@@pipeline@@\n", text, count=1, flags=re.S)
    md = markdown.Markdown(extensions=["tables", "fenced_code", "toc", "sane_lists"], extension_configs=dict(toc=dict(toc_depth="2-3")))
    out = md.convert(text)
    out = re.sub(r'(href|src)="([^"]+)"', lambda m: f'{m[1]}="{link(m[2], f["github"])}"', out)
    out = re.sub(r"<table>", '<div class="wide"><table>', out).replace("</table>", "</table></div>")
    out = re.sub(r"<p>@@pipeline@@</p>", (SITE / "pipeline.html").read_text(), out)
    out = re.sub(r"<!-- chart: (\w+) -->", lambda m: f'<figure class="chart">{CHARTS[m[1]]()}</figure>', out)
    title = re.search(r"<h1[^>]*>(.*?)</h1>", out)
    return re.sub("<.*?>", "", title[1]) if title else name, out


def docs(out: Path, f: dict) -> None:
    (out / "docs").mkdir(parents=True)
    groups = list(dict.fromkeys(g for *_, g in PAGES))

    def menu(now: str) -> str:
        return '<nav class="menu" aria-label="Documentation">' + "".join(f"<h2>{g}</h2><ul>" + "".join(f'<li><a href="{n.lower()}.html"{" aria-current=page" if n == now else ""}>{t}</a></li>' for n, t, x in PAGES if x == g) + "</ul>" for g in groups) + "</nav>"
    for name, t, _ in PAGES:
        title, body = page(name, f)
        where = f"{f['github']}/blob/main/{source(name).relative_to(ROOT)}"
        (out / f"docs/{name.lower()}.html").write_text(shell(f"{title}, QUANTLOB", f'<div class="doc">{menu(name)}<main id="content" class="text">{body}<p class="src"><a href="{where}">This page on GitHub</a></p></main></div>', "../", f, "docs"))
    first = {n: re.search(r"^(?!#|\||```|>|-|\*\*|<)(\S.{30,}?[.:])(?:\s|$)", source(n).read_text(), re.M) for n, *_ in PAGES}
    about_page = {n: markdown.markdown(re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", m[1])) if m else "" for n, m in first.items()}
    index = "<h1>Documentation</h1><p>Written from the source code and the stored results. Every page is also in the repository.</p>" + "".join(f"<h2>{g}</h2><dl class='list'>" + "".join(f'<div><dt><a href="{n.lower()}.html">{t}</a></dt><dd>{about_page[n]}</dd></div>' for n, t, x in PAGES if x == g) + "</dl>" for g in groups)
    (out / "docs/index.html").write_text(shell("Documentation, QUANTLOB", f'<div class="doc">{menu("")}<main id="content" class="text">{index}</main></div>', "../", f, "docs"))
    title, body = page("research", f)
    body = re.sub(r'href="(?!https?:|#)([^"]+)"', r'href="docs/\1"', body).replace('src="../', 'src="')
    (out / "research.html").write_text(shell("Research report, QUANTLOB", f'<main id="content" class="text report">{body}</main>', "", f, "docs"))
    shutil.copy(ROOT / "docs/multi_market_report.pdf", out / "docs/multi_market_report.pdf")


def landing(f: dict) -> str:
    t = (SITE / "landing.html").read_text()
    shots = "".join(f'<figure><a href="screenshots/{n}.webp"><img src="screenshots/{n}.webp" width="1600" height="900" loading="lazy" alt="{e(t)}: {e(d)}"></a><figcaption><b>{e(t)}</b> {e(d)}</figcaption></figure>' for n, t, d in SHOTS if (ROOT / f"docs/screenshots/{n}.webp").exists())
    for k, v in (f | dict(pipeline=(SITE / "pipeline.html").read_text(), locked_tests=locked_tests(), behaviors_chart=behaviors(), shots=shots)).items():
        t = t.replace("{{" + k + "}}", str(v))
    if left := re.findall(r"\{\{\w+\}\}", t):
        raise SystemExit(f"site/landing.html: nothing to put in for {left}")
    return shell("QUANTLOB, Quantitative Market Microstructure Laboratory", t, "", f, "home")


def build(out: Path, static: bool) -> None:
    from quantlob.research.demo import HOME, build_demo
    from quantlob.terminal.export import build as terminal
    if not (HOME / "results/demo_SYNTH.json").exists():
        build_demo(log=lambda *a, **k: None)
    if out.exists():
        if not (out / "BUILT").exists():
            raise SystemExit(f"{out} was not made by this script; choose another folder")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / "BUILT").write_text("Made by scripts/build_site.py. Deleted and made again every time.\n")
    f = facts()
    print(terminal(out / "terminal", public=True, static=static))
    docs(out, f)
    shutil.copytree(ROOT / "docs/screenshots", out / "screenshots")
    for n in ("site.css", "hero.js"):
        shutil.copy(SITE / n, out / n)
    (out / "hero-data.js").write_text(hero())
    (out / "index.html").write_text(landing(f))
    (out / "404.html").write_text(shell("Not found, QUANTLOB", '<main id="content" class="text report"><h1>This page does not exist</h1><p>It may have moved. The <a href="/quantlob/index.html">first page</a> leads to the terminal, the documentation and the research report.</p></main>', "/quantlob/" if static else "/", f, "docs"))
    (out / ".nojekyll").touch()
    (out / "health.json").write_text(json.dumps(dict(status="ok", mode="static files, no server", live="available locally", paper="available locally", version=f["version"], commit=f["commit"], engine=f["engine"], data=f["data"], built=f["built"])))
    size = sum(x.stat().st_size for x in out.rglob("*") if x.is_file())
    print(f"{out}: {size / 1e6:.0f} MB")


def figures() -> None:
    """The charts of the README."""
    for n, fn in CHARTS.items():
        (ROOT / f"docs/figures/{n}.svg").write_text(fn().replace("<svg ", '<svg xmlns="http://www.w3.org/2000/svg" ', 1) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default="build/site")
    ap.add_argument("--static", action="store_true", help="the files will be served without the server")
    ap.add_argument("--figures", action="store_true", help="only write docs/figures")
    a = ap.parse_args()
    figures() if a.figures else build(Path(a.out).resolve(), a.static)
