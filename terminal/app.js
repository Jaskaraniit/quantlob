// @ts-check
"use strict";
// The machine room of the terminal: tables, tiles, loading, the replay clock, the inspector, files.
// What the screens contain is in views.js, the frame around them in shell.js.

(() => {
  const { S, D, C, num, short, pct, usd, clock, esc, span, set, touch, on, $, $$, range, upper, sum, sign, q, kv } = QL;
  const P = QL.panels, SEC = 1e9;
  QL.perf = { boot: 0, decode: 0, seek: null, frame: null, rate: 0, window: null };
  QL.health = null; QL.lost = false;

  // ---------------------------------------------------------------- tables
  /** Plain table. cols: [title, row => text, class]. "s" colors by sign; a function as third entry returns the class. */
  QL.htable = (cols, rows, o = {}) => `<table class="t">${`<thead><tr>${cols.map(c => `<th class="${typeof c[2] === "string" ? c[2].replace("s", "") : typeof c[2] === "function" && rows.length && / ?\bl\b/.test(c[2](rows[0]) || "") ? "l" : ""}">${esc(c[0]).replace(/\n/g, "<br>")}</th>`).join("")}</tr></thead>`}<tbody>${rows.map((r, i) => `<tr${o.pick ? ` data-i="${i}" tabindex="0"` : ""} class="${o.on?.(r) ? "on" : ""}">${cols.map(c => { const v = c[1](r) ?? "n/a", k = typeof c[2] === "function" ? c[2](r) : c[2] === "s" ? (String(v).startsWith(QL.MINUS) ? "dn" : String(v).startsWith("+") ? "up" : "") : c[2] || ""; return `<td class="${k}">${esc(v)}</td>`; }).join("")}</tr>`).join("")}</tbody></table>`;
  const RH = 18;
  /** Virtual table: only the visible rows exist in the page, whatever the length of the data. */
  QL.table = (el, o) => {
    el.classList.add("vt");
    el.innerHTML = `<div class="vh"><table class="t"><thead><tr>${o.cols.map(c => `<th class="${c[2] || ""}">${esc(c[0])}</th>`).join("")}</tr></thead></table></div><div class="vb" tabindex="0"><div class="vs"><table class="t"><tbody></tbody></table></div></div>`;
    const box = $(".vb", el), pad = $(".vs", el), body = $("tbody", el), head = $(".vh", el), T = $$("table", el);
    let rows = [], n = 0, seen = "";
    const pen = /** @type {any} */ (document.createElement("canvas").getContext("2d")); pen.font = "500 11px 'IBM Plex Sans Condensed', system-ui, sans-serif";
    const w = o.cols.map(c => Math.ceil(pen.measureText(c[0]).width) + 18), grid = `<colgroup>${w.map(() => `<col>`).join("")}</colgroup>`;
    T.forEach(t => t.insertAdjacentHTML("afterbegin", grid));
    const at = i => o.newest ? rows[n - 1 - i] : rows[i];
    let sizes = [...w];
    const paint = () => {
      const a = Math.max(0, Math.floor(box.scrollTop / RH) - 4), b = Math.min(n, a + Math.ceil(box.clientHeight / RH) + 9);
      const html = range(b - a, j => { const r = at(a + j); return `<tr data-i="${a + j}" class="${o.cls?.(r) || ""}">${o.cols.map(c => `<td class="${c[2] || ""}">${esc(c[1](r) ?? "")}</td>`).join("")}</tr>`; }).join("");
      if (html === seen) return;
      seen = html; body.innerHTML = html;
      $(".vs table", el).style.transform = `translateY(${a * RH}px)`;
      // widen columns to their content, never shrink while scrolling
      let grown = false;
      for (const tr of body.children) [...tr.children].forEach((td, i) => { const x = Math.ceil(td.textContent.length * 6.95) + 15; if (x > sizes[i]) { sizes[i] = x; grown = true; } });
      if (grown || !el.dataset.sized) { el.dataset.sized = "1"; const tot = sum(sizes); T.forEach(t => { t.style.width = Math.max(tot, box.clientWidth) + "px"; [...t.querySelectorAll("col")].forEach((c, i) => c.style.width = sizes[i] / tot * 100 + "%"); }); }
    };
    box.addEventListener("scroll", () => { head.scrollLeft = box.scrollLeft; paint(); }, { passive: true });
    body.addEventListener("click", e => { const t = e.target.closest("tr"); if (t && o.pick) o.pick(at(+t.dataset.i), e); });
    const api = { show(r, count) { const m = Math.min(count, r.length); if (r !== rows) box.scrollTop = 0; rows = r; n = m; pad.style.height = n * RH + "px"; paint(); }, paint, csv: () => o.cols.map(c => `"${c[0]}"`).join(",") + "\n" + rows.slice(0, n).map(r => o.cols.map(c => `"${String(c[1](r) ?? "").replaceAll(QL.MINUS, "-").replaceAll('"', '""')}"`).join(",")).join("\n") + "\n" };
    new ResizeObserver(() => { seen = ""; paint(); }).observe(box);
    return api;
  };

  // ---------------------------------------------------------------- panels
  /** Every time chart shades the minutes of the chosen regime. */
  const banded = c => { if (c?.x?.kind === "time" && D.session) { const b = QL.regimeBands?.(); if (b) c.marks.unshift(b); } return c; };
  const NEED = { events: () => q.hasEvents(S.t), exp: () => !!D.exp || !!S.meta?.statistics };  // a study without its market data still answers what its results can answer
  /** A live screen draws nothing of another market while the feed is opening. */
  const waiting = p => { if (p.free) return false; if (S.route === "center") return !D.session; const g = QL.views[S.route]?.[1]; return g === "LIVE" ? !S.meta?.live || !D.session : S.meta ? S.meta.live && !D.session : QL.replayGroups.has(g); };
  /** Build one panel. A failing panel shows its error instead of taking the screen down. */
  function panel(id, h) {
    const p = P[id], el = document.createElement("section"), offs = [];
    el.className = "p" + (p.bare ? " bare" : ""); el.dataset.p = id; el.style.setProperty("--h", h);
    el.innerHTML = p.bare ? `<div class="pb"></div>` : `<header><h3${typeof p.note === "string" && p.note ? ` title="${esc(p.note)}"` : ""}>${esc(p.title)}</h3><span class="say1"></span><div class="tools">${p.tools || ""}</div><nav>${p.chart || p.canvas ? `<button data-x="png" title="Save picture (PNG)">PNG</button>` : ""}${p.chart ? `<button data-x="svg" title="Save drawing (SVG)">SVG</button>` : ""}<button data-x="src" title="Where do these numbers come from?">SRC</button><button data-x="csv" title="Save the numbers (CSV)">CSV</button><button data-x="max" title="Enlarge">\u2922</button></nav></header><div class="pb"></div><p class="need" hidden></p>`;
    const body = $(".pb", el), note = $(".say1", el), need = $(".need", el), api = { root: el, draw: () => draw(), chart: null, table: null };
    let mounted = false, lacking = false;
    const fail = e => { if (S.meta?.statistics) { body.innerHTML = `<p class="empty">${QL.untold()}</p>`; return; } if (S.meta && !D.doc && (S.meta.live || S.meta.live_session)) { body.innerHTML = `<p class="empty">This panel needs a historical study of the same market, and there is none for ${esc(S.meta.symbol)}</p>`; return; } console.error(`panel ${id}:`, e); body.innerHTML = `<p class="empty">This panel failed: ${esc(e.message)}</p>`; };
    const draw = () => {
      try {
        const live = S.meta?.live, wait = waiting(p), blind = p.l3 && S.meta?.level === "L2", ok = !wait && !blind && (!p.need || NEED[p.need]());
        if (!p.bare) { body.hidden = !ok; need.hidden = ok; }
        if (!ok) { if (!need) return; need.innerHTML = S.meta?.statistics && !(QL.views[S.route][1] === "LIVE" && p.liveOnly !== "recorded" && wait) ? QL.untold() : wait && !S.meta?.live && QL.views[S.route][1] !== "LIVE" ? "Loading" : wait ? QL.health?.live ? esc(QL.live.row?.reason || "Waiting for the live market") : "Live data needs the local server: <code>python -m quantlob serve</code>" : blind ? "This exchange publishes sizes per price only. Single orders and exact places in a queue are not visible here." : p.need === "exp" ? (live ? "No paper account on this market yet. Start one on the Paper Desk" : S.meta?.live_session ? "No paper strategy ran in this recording" : "Loading the experiment") : live ? "Waiting for the live market" : missing(); return; }
        if (!mounted) { mounted = true; p.mount?.(body, api); if (p.chart) api.chart = new QL.Chart(body, () => { if (waiting(p)) return null; lacking = false; try { return banded(p.chart(api)); } catch (e) { if (S.meta?.statistics) { lacking = true; return null; } console.error(`panel ${id}:`, e); return null; } }, () => lacking ? QL.untold() : p.why?.() || "No data"); if (p.canvas) body.innerHTML = `<canvas></canvas><p class="empty" hidden></p>`; }
        if (note) { const t = typeof p.note === "function" ? p.note() : ""; if (note.textContent !== t) { note.textContent = t; note.title = t; } }
        if (api.chart) api.chart.draw(); else if (p.canvas) paint(); else p.draw(body, api);
      } catch (e) { fail(e); }
    };
    const paint = () => { const c = $("canvas", body), w = body.clientWidth - 18, hh = body.clientHeight - 14, r = devicePixelRatio || 1; if (w < 10 || hh < 10) return; c.width = w * r; c.height = hh * r; c.style.width = w + "px"; c.style.height = hh + "px"; const g = c.getContext("2d"); g.setTransform(r, 0, 0, r, 0, 0); const ok = p.paint(g, w, hh) !== false, e = $(".empty", body); c.hidden = !ok; e.hidden = ok; if (!ok) e.textContent = p.why?.() || "Nothing to show"; };
    el.addEventListener("click", async e => {
      const x = /** @type {any} */ (e.target).dataset?.x, name = `quantlob_${S.meta?.symbol || ""}_${id}`;
      if (!x) return;
      if (x === "src") QL.source(id, p);
      if (x === "max") { el.classList.toggle("max"); document.body.classList.toggle("has-max", el.classList.contains("max")); requestAnimationFrame(draw); }
      if (x === "png") QL.save(name + ".png", api.chart ? await api.chart.png() : await new Promise(r => $("canvas", body).toBlob(r)), "image/png");
      if (x === "svg" && api.chart?.f) QL.save(name + ".svg", api.chart.svg(), "image/svg+xml");
      if (x === "csv") QL.save(name + ".csv", p.csv ? p.csv() : api.chart?.f ? api.chart.csv() : api.table ? api.table.csv() : domCsv(body), "text/csv");
    });
    offs.push(on(p.deps || [], draw));
    if (p.canvas) { const o = new ResizeObserver(() => draw()); o.observe(body); offs.push(() => o.disconnect()); }
    return { id, el, draw, api, off() { offs.forEach(f => f()); api.chart?.destroy(); } };
  }
  const domCsv = b => [...$$("tr", b).map(r => [...r.children].map(c => `"${c.textContent.replaceAll(QL.MINUS, "-").replaceAll('"', '""')}"`).join(",")), ...$$("dl.kv div", b).map(d => `"${d.children[0].textContent}","${d.children[1].textContent.replaceAll(QL.MINUS, "-")}"`)].join("\n") + "\n";
  /** Why there are no messages at the clock, and what helps. */
  const missing = () => {
    if (!QL.lost) return "Loading the messages of this window";
    const w = S.meta.on_disk?.windows[0], at = w == null ? 0 : (w + 0.3) * S.meta.window_s * SEC;
    return `${S.meta.free ? "This static build holds the messages of a part of the session." : "This static build holds one short window of licensed order data."} ${w == null ? "" : `<button onclick="QL.seek(${at})">Go to ${clock(at, 0)}</button>`} The local server loads any window: <code>python -m quantlob serve</code>`;
  };

  /** What a panel says when it would need market data that may not be published. */
  QL.untold = () => `Needs the order-level data of ${esc(S.meta.symbol)}, which may not be passed on`;
  /** A line above the screen when the data here are not what the screen is made for. */
  function strip(main, v) {
    const m = S.meta, now = v[1] === "LIVE" && S.route !== "recordings" && !QL.health, box = document.createElement("div"); box.className = "strip";
    if (now && D.index?.about?.static) box.innerHTML = `<b>LIVE DATA: AVAILABLE LOCALLY</b><span>This copy consists of files, without the server that keeps the lines to the exchanges open. It shows no live market and imitates none. On your computer: <code>python -m quantlob serve</code></span>`;
    else if (m?.statistics && QL.replayGroups.has(v[1]) || m?.statistics && S.route === "center") box.innerHTML = `<b>${esc(m.symbol)}: STATISTICS ONLY</b><span>The results of this study are complete. Its messages, books and prices belong to ${esc(D.index.universe.venues[m.venue]?.name || m.venue)} and are not published.</span><button data-a="demo">Show this screen with the synthetic market</button><button data-a="get">How to get the data</button>`;
    else return;
    box.onclick = e => { const a = /** @type {any} */ (e.target).dataset.a; if (a === "demo") QL.open(D.index.datasets.find(d => d.demo).name); if (a === "get") QL.go("datacenter"); }; main.append(box);
  }

  // -------------------------------------------------------------- screens
  let live = [];
  const zoom = { whole: false, other: /** @type {null|number[]} */ (null) };
  /** Build screen `route` from QL.views: [title, group, rows, whole]. A row is a list of columns [twelfths, [panel, height in %], ...]. */
  QL.show = route => {
    live.forEach(p => p.off()); live = [];
    document.body.classList.remove("has-max");
    const main = $("#main"), page = QL.pages?.[route], stay = document.body.dataset.route === route ? main.scrollTop : 0;  // the same screen with new data stays where the reader is
    S.route = route; document.body.dataset.route = route; touch("route");
    main.scrollTop = 0; main.innerHTML = "";
    document.body.classList.toggle("page", !!page);
    if (page) { page(main); document.title = "QUANTLOB"; return; }
    const v = QL.views[route], whole = !!v[3]; QL.seen?.(route);
    if (whole !== zoom.whole) { zoom.other = [S.view, S.view = zoom.other][0]; zoom.whole = whole; }
    document.title = `${QL.place(route)?.title || v[0]} - QUANTLOB`;
    if (v[1] === "LIVE" && !S.meta?.live && route !== "recordings") { if (QL.health?.live) QL.live.enter(QL.live.mode); } else if (S.meta?.live && !QL.liveScreens.has(route)) QL.live.exit();
    set({ mode: S.meta?.live || (v[1] === "LIVE" && route !== "recordings" && QL.health?.live) ? QL.live.mode : v[1] === "LIVE" ? "REPLAY" : QL.replayGroups.has(v[1]) || route === "center" ? "REPLAY" : "RESEARCH" }); touch("t");
    if (!D.doc && !QL.freeGroups.has(v[1]) && v[1] !== "LIVE" && !S.meta?.live && !S.meta?.live_session) return;
    if (route === "fills" && D.exp?.nF && S.fill < 0 && S.order < 0) { const f = QL.focusFill(); if (f >= 0) { const t = D.exp.f_t[f]; Object.assign(S, { fill: f, order: D.exp.f_order[f] }); if (D.market?.covers(t)) QL.seek(t); } }  // the whole screen is about one order: the selected one, or else a filled one
    const seen = items => items.filter(x => (QL.health || !P[x[0]].server) && !(S.meta?.live && P[x[0]].recorded) && !(P[x[0]].liveOnly && !S.meta?.live && !(P[x[0]].liveOnly === "recorded" && S.meta?.live_session)));
    strip(main, v);
    for (const row of v[2]) { const r = document.createElement("div"), wide = sum(row.map(([w, ...items]) => seen(items).length ? w : 0)) || 12; r.className = row.every(c => c[0] <= 2) ? "r six" : "r"; for (const [w, ...items] of row) { const c = document.createElement("div"), show = seen(items); c.className = "c"; c.style.gridColumn = `span ${Math.round(w * 12 / wide)}`; const part = sum(items.map(x => x[1])) / (sum(show.map(x => x[1])) || 1); for (const [id, h0] of show) { const h = h0 * part; const p = panel(id, h); c.append(p.el); live.push(p); } if (show.length) r.append(c); } if (r.children.length) main.append(r); }
    live.forEach(p => p.draw()); if (stay) main.scrollTop = stay;
    if (D.index?.about?.static && v[1] === "LIVE" && !S.meta?.live && route !== "recordings") {  // files cannot follow a market: say what the screen is for, and where it runs
      live.forEach(p => p.off()); live = []; $$(".r", main).forEach(r => r.remove()); const pic = { live: "live-desk", paper: "paper-desk" }[route], box = document.createElement("div"); box.className = "instead";
      box.innerHTML = `<p>This screen answers: ${esc(QL.ABOUT[route]?.[0] || "")} It needs a running market.</p><pre>git clone ${esc(D.index.about.links.github)}.git</pre><p>Then follow the steps in the documentation. No account and no key are needed, and no real order can be sent.</p><p><a href="../docs/getting-started.html">Getting started</a><a href="../docs/live.html">Live data</a><a href="../docs/paper.html">Paper trading</a>${pic ? `<a href="../screenshots/${pic}.webp">Picture of this screen</a>` : ""}</p>`; main.append(box);
    }
    if (S.meta?.statistics && live.length && live.every(p => p.el.innerText.includes(QL.untold()))) {  // nothing here can be shown: say it once, and where the results are
      live.forEach(p => p.off()); live = []; $$(".r", main).forEach(r => r.remove());
      const box = document.createElement("div"); box.className = "instead"; box.innerHTML = `<p>Every panel of this screen is drawn from the order-level data of ${esc(S.meta.symbol)}. What its study found is on these screens:</p><p>${["verdict", "validation", "latency", "robustness", "montecarlo", "capacity", "models", "signals", "compare", "question"].map(r => `<a href="#${r}">${esc(QL.place(r)?.title || QL.views[r][0])}</a>`).join("")}</p>`; main.append(box);
    }
  };
  QL.go = route => { if (location.hash !== "#" + route) location.hash = route; else QL.show(route); };
  QL.redraw = () => live.forEach(p => p.draw());
  on(["regime"], () => QL.redraw());

  // --------------------------------------------------------------- loading
  const status = QL.status = t => { $("#status").textContent = t; };
  const metaOf = key => D.views[key] || D.index.datasets.find(d => d.name === key);
  /** Fills and P&L of one run, with the orders of the loaded window if there is one. */
  QL.loadRun = async id => {
    if (D.runs[id]) return D.runs[id];
    const m = Object.values(D.views).concat(D.index.datasets).find(d => Object.values(d.experiments).includes(id));
    if (!m || m.statistics) return null;
    const r = new QL.Run(await QL.need("exp/" + id), QL.card(id), m.instrument);
    D.runs[id] = r; touch("runs"); return r;
  };
  let ticket = 0, wanted = -1;
  const orders = (id, k) => !id ? Promise.resolve(null) : QL.need(`orders/${id}/${k}`).catch(() => null);
  /** Load event window `k` and make it the current one. */
  async function openWindow(k) {
    const my = ticket, key = S.meta.name, id = S.exp;
    wanted = k;
    const t0 = performance.now();
    try {
      const mine = orders(id, k), pack = await QL.need(`market/${key}/${k}`), own = await Promise.race([mine, new Promise(r => setTimeout(r, 400))]);
      if (my !== ticket || wanted !== k) return;
      place(pack, own || null, id); QL.lost = false; QL.perf.window = performance.now() - t0;
      if (own === undefined) {  // the book does not wait for our orders: on a large day the engine needs seconds to work them out
        status("Working out our orders of this window");
        mine.then(o => { if (my !== ticket || D.market?.info.k !== k || S.exp !== id) return; ours(o, id); status(o ? "Ready" : "Our orders of this window are not on disk"); touch("exp", "k"); });
      }
      if (D.market.covers(S.t)) { S.k = D.market.at(S.t); D.market.main.go(S.k); }
      touch("market", "k", "exp"); QL.forget(`market/${key}/${k}`);
      D.market.prepare();
    } catch { if (my === ticket && wanted === k) { QL.lost = true; wanted = -1; touch("k", "market"); } }
  }
  /** Install a window. The selected order keeps its identity although its position in the arrays changes. */
  function place(pack, own, id) { D.market = new QL.Market(pack); QL.perf.decode = pack.ms || 0; ours(own, id); }
  function ours(own, id) {
    const run = D.exp, oid = run && S.order >= 0 ? run.o_id[S.order] : -1;
    D.orders = own;
    if (run && S.exp === id) { run.attach(own); if (S.order >= 0) S.order = run.index(oid); QL.pathKey = null; }
  }
  /** Make sure that the messages around time t are loaded or on their way; while playing, fetch the next window early. */
  QL.around = t => {
    if (!S.meta?.windows) return;
    const L = S.meta.window_s * SEC, k = Math.max(0, Math.min(S.meta.windows - 1, Math.floor(t / L))), have = D.market?.info.k;
    if (k !== have && k !== wanted) openWindow(k);
    else if (k === have) { wanted = k; if (S.playing && t % L > L - Math.min(L * 0.4, 6 * SEC * Math.max(1, S.speed)) && k + 1 < S.meta.windows) { QL.need(`market/${S.meta.name}/${k + 1}`).catch(() => 0); orders(S.exp, k + 1); } }
  };
  /** Open a study day: "itch_MSFT" is its locked test day, "itch_MSFT@2025-12-10" another session (local server only). Everything
   *  is requested at once; when it arrives quickly the screen is drawn once, complete. @param {string} key @param {string} [exp] @param {number} [t] */
  QL.open = async (key, exp, t) => {
    const my = ++ticket;
    pause(); wanted = -1; QL.lost = false;
    status("Loading " + key.replace("_", " "));
    try {
      if ((key.includes("@") || key.startsWith("live_")) && !D.views[key]) {
        const r = await QL.api("view", { key });
        if (r.error) throw new Error(QL.health ? r.error : "other sessions need the local server: python -m quantlob serve");
        const study = D.index.datasets.find(d => d.name === r.meta.study);
        D.views[key] = { ...(r.meta.live_session ? null : study), ...r.meta, on_disk: null };
        r.cards.forEach(c => { D.cards[c.id] = c; });
      }
      if (my !== ticket) return;
      const m = metaOf(key) || D.index.datasets[0], id = exp || m.experiments[m.primary];
      if (m.statistics) {  // results without the market data
        const doc = await QL.need("doc/" + m.study); if (my !== ticket) return;
        doc.cards.forEach(c => { D.cards[c.id] = c; });
        Object.assign(D, { doc, session: null, market: null, exp: null, orders: null }); QL.level = null; QL.detail = null; QL.mc.path = null; QL.lat.i = null; QL.rob = null; QL.pathKey = null;
        Object.assign(S, { meta: m, market: m.market, exp: id, t: 0, k: 0, view: null, region: null, order: -1, fill: -1, event: -1, playing: false });
        const c = $("#mini"); c.getContext("2d").clearRect(0, 0, c.width, c.height); miniBase = null; status("Published statistics"); touch("meta", "exp", "market", "t"); if (!QL.pages[S.route]) QL.show(S.route); return;
      }
      const L = m.window_s * SEC, guess = t != null ? Math.floor(t / L) : m.on_disk?.windows.length && !(QL.health && !m.free) ? m.on_disk.windows[Math.floor(m.on_disk.windows.length / 2)] : m.on_disk?.windows[0] ?? 0;
      const all = Promise.all([id && QL.need("exp/" + id), QL.need(`market/${key}/${guess}`), id && QL.need(`orders/${id}/${guess}`)]).then(() => true, () => true);
      const [doc, ses] = await Promise.all([m.study ? QL.need("doc/" + m.study) : null, QL.need("session/" + key)]);
      if (my !== ticket) return;
      doc?.cards.forEach(c => { D.cards[c.id] = c; });
      Object.assign(D, { doc, session: ses, market: null, exp: null }); QL.level = null; QL.detail = null; QL.mc.path = null; QL.lat.i = null; QL.rob = null; QL.pathKey = null;
      Object.assign(S, { meta: m, market: m.market, exp: id, t: 0, k: 0, view: null, region: null, order: -1, fill: -1, event: -1, playing: false });
      const draw = () => { touch("meta"); if (!QL.pages[S.route]) QL.show(S.route); };
      const quick = await Promise.race([all, new Promise(r => setTimeout(r, 500, false))]);
      if (my !== ticket) return;
      if (!quick) draw();
      const run = id ? await QL.loadRun(id) : null;
      if (my !== ticket) return;
      D.exp = run; if (!quick) { touch("exp"); minimap(); }
      const [pack, own] = await Promise.all([QL.need(`market/${key}/${guess}`).catch(() => null), id ? orders(id, guess) : null]), t0 = performance.now();
      if (my !== ticket) return;
      if (pack) { place(pack, own, id); QL.forget(`market/${key}/${guess}`); QL.perf.decode += performance.now() - t0; } else QL.lost = true;
      const w = D.market?.info, f = run && w ? range(run.nF).find(i => run.f_maker[i] && run.f_t[i] > w.a + 20 * SEC && run.f_t[i] < w.b - 60 * SEC) : null;
      S.t = t ?? (f != null ? run.f_t[f] - 5 * SEC : w ? Math.min(w.a + 90 * SEC, (w.a + w.b) / 2) : guess * L);
      QL.seek(S.t); const from = Math.max(0, w ? Math.min(Math.max(S.t - 45 * SEC, w.a), w.b - 90 * SEC) : S.t - 45 * SEC), near = [from, from + 90 * SEC]; zoom.other = zoom.whole ? near : null; if (!zoom.whole) set({ view: near });
      touch("market", "exp", "t", "view", "meta"); if (quick) { if (!QL.pages[S.route]) { live.forEach(p => p.off()); live = []; } QL.flush(); draw(); }  // the panels of the last screen are gone before the flush, so everything is drawn once, by draw()
      status(m.demo ? "Synthetic data" : "Ready"); minimap();
      setTimeout(() => { if (my !== ticket) return; D.market?.prepare(); }, 50);
    } catch (e) { console.error(e); status("Could not load " + key + ": " + e.message); QL.toast(e.message); }
  };
  /** Runs of the four strategies on this day, for the comparisons. Loaded when a screen asks for them. */
  QL.loadFamilies = () => { for (const f of QL.FAM) if (S.meta.experiments[f]) QL.loadRun(S.meta.experiments[f]).catch(() => 0); };
  QL.openExp = async id => {
    const e = QL.card(id); if (!e || e.void) return;
    const here = Object.values(S.meta?.experiments || {}).includes(id);
    if (!here) { const m = D.index.datasets.find(d => Object.values(d.experiments).includes(id)); if (m) return QL.open(m.name, id); const d = D.index.datasets.find(d => d.name === e.dataset), day = new Date(e.window[0] / 1e6).toISOString().slice(0, 10); if (d?.days?.includes(day)) return QL.open(`${d.name}@${day}`); return QL.toast("This run is not on a day that can be replayed"); }
    if (S.meta.statistics) { set({ exp: id }); touch("exp", "meta"); return; }
    try { const r = await QL.loadRun(id); if (!r) return; D.exp = r; set({ exp: id, order: -1, fill: -1 }); QL.pathKey = null; const k = D.market?.info.k; if (k != null) { const own = await orders(id, k); if (D.exp !== r || D.market?.info.k !== k) return; ours(own, id); }  // another run or window was chosen meanwhile and has its own orders
      minimap(); touch("exp", "t", "meta"); } catch { QL.toast("This run needs the local server"); $("#exp").value = S.exp; }
  };

  // ---------------------------------------------------------------- replay
  /** Move the one clock of the terminal. */
  QL.seek = t => { t = Math.max(0, Math.min(q.len() + 10 * SEC, t)); S.t = t; QL.around(t); if (D.market?.covers(t)) { const a = performance.now(); S.k = D.market.at(t); D.market.main.go(S.k); QL.perf.seek = performance.now() - a; } follow(); touch("t", "k"); };
  /** Stand right after event number k (counted from the start of the stream). */
  QL.seekEvent = k => { if (!D.market) return; k = Math.max(D.market.ev.lead, Math.min(D.market.n, k)); S.k = k; const a = performance.now(); D.market.main.go(k); QL.perf.seek = performance.now() - a; S.t = k ? D.market.ev.t[k - 1] : 0; QL.around(S.t); follow(); touch("t", "k"); };
  const follow = () => { const v = S.view; if (v && (S.t < v[0] || S.t > v[1])) { const w = v[1] - v[0], a = Math.max(0, S.t - w * 0.25); S.view = [a, a + w]; touch("view"); } };
  let raf = 0, last = 0;
  function frame(now) {
    if (!S.playing || S.meta?.live) return;
    const dt = Math.min(100, now - last) * 1e6 * S.speed, k0 = S.k; last = now;
    const a = performance.now();
    QL.seek(S.t + dt); QL.flush();
    QL.perf.frame = performance.now() - a;
    QL.perf.rate = QL.perf.rate * 0.95 + 0.05 * (S.k - k0) / Math.max(1e-3, dt / S.speed / 1e9);
    if (S.t >= q.len()) return pause();
    raf = requestAnimationFrame(frame);
  }
  const play = () => { if (S.playing || !D.session) return; last = performance.now(); set({ playing: true }); raf = requestAnimationFrame(frame); };
  const pause = () => { cancelAnimationFrame(raf); set({ playing: false }); };
  QL.play = play; QL.pause = pause;
  const step = n => { QL.pause(); QL.seekEvent(S.k + n); };
  const jumpFill = d => { const r = D.exp; if (!r?.nF) return; QL.pause(); let i = d > 0 ? r.fills(S.t) : r.fills(S.t - 1) - 1; if (i >= 0 && i < r.nF) QL.pickFill(i); };

  // Session strip: price, fills, the visible window and the clock. It is also the scrubber.
  let miniBase = null;
  function minimap() {
    const c = $("#mini"), w = c.clientWidth, h = c.clientHeight, r = devicePixelRatio || 1; if (!w || !D.session) return;
    miniBase = document.createElement("canvas"); miniBase.width = w * r; miniBase.height = h * r;
    const g = miniBase.getContext("2d"), m = D.session.mid, n = m.length; g.scale(r, r);
    let lo = Infinity, hi = -Infinity; for (const v of m) { if (v < lo) lo = v; if (v > hi) hi = v; }
    const X = t => t / q.len() * w, Y = v => h - 4 - (v - lo) / (hi - lo || 1) * (h - 8);
    if (D.market) { g.fillStyle = C.panel2; g.fillRect(X(D.market.info.a), 0, X(D.market.info.b) - X(D.market.info.a), h); }
    g.strokeStyle = C.ink3; g.lineWidth = 1; g.beginPath(); for (let i = 0; i < n; i++) { const x = X(i * SEC), y = Y(m[i]); i ? g.lineTo(x, y) : g.moveTo(x, y); } g.stroke();
    if (D.exp) for (let i = 0; i < D.exp.nF; i++) { g.fillStyle = D.exp.f_side[i] > 0 ? C.bid : C.ask; g.fillRect(X(D.exp.f_t[i]) - 0.5, D.exp.f_side[i] > 0 ? h - 6 : 0, 1.5, 6); }
    drawMini();
  }
  function drawMini() {
    const c = $("#mini"); if (!miniBase || !S.meta) return;
    if (c.width !== miniBase.width || c.height !== miniBase.height) { c.width = miniBase.width; c.height = miniBase.height; }
    const g = c.getContext("2d"), r = devicePixelRatio || 1, w = c.clientWidth, h = c.clientHeight, X = t => t / q.len() * w;
    g.setTransform(1, 0, 0, 1, 0, 0); g.clearRect(0, 0, c.width, c.height); g.drawImage(miniBase, 0, 0); g.setTransform(r, 0, 0, r, 0, 0);
    if (S.view) { g.fillStyle = C.ink; g.globalAlpha = 0.1; g.fillRect(X(S.view[0]), 0, Math.max(2, X(S.view[1] - S.view[0])), h); g.globalAlpha = 1; }
    if (S.region) { g.fillStyle = C.model; g.globalAlpha = 0.25; g.fillRect(X(S.region[0]), 0, Math.max(2, X(S.region[1] - S.region[0])), h); g.globalAlpha = 1; }
    g.fillStyle = C.cursor; g.fillRect(X(S.t) - 0.75, 0, 1.5, h);
  }

  // ------------------------------------------------------- event inspector
  /** Our own messages as events on the same time line. @returns {any[]} */
  const ownEvents = (a, b) => { const r = D.exp; if (!r) return []; const out = /** @type {any[]} */ ([]); for (let i = 0; i < r.nO; i++) { if (r.o_arrive[i] >= a && r.o_arrive[i] <= b) out.push({ t: r.o_arrive[i], own: r.o_aggr[i] ? "AGGRESSIVE" : r.o_status[i] === 3 ? "REJECTED" : "NEW", o: i }); if (r.o_status[i] === 2 && r.o_end[i] >= a && r.o_end[i] <= b) out.push({ t: r.o_end[i], own: "CANCELLED", o: i }); } r.r_t.forEach((t, s) => { if (t >= a && t <= b) out.push({ t, own: "SHRUNK", o: r.r_order[s], size: r.r_qty[s] }); }); for (let f = 0; f < r.nF; f++) if (r.f_t[f] >= a && r.f_t[f] <= b) out.push({ t: r.f_t[f], own: "FILL", o: r.f_order[f], f }); return out; };
  P.eventLog = {
    title: "Event log", deps: ["k", "exp", "event"], need: "events", note: "Every message on the feed, newest first, with our own orders in between. Select one to inspect it.",
    mount(b, api) { b.classList.add("scroll"); b.onclick = e => { const t = e.target.closest("tr[data-i]"); if (!t) return; const x = api.rows[+t.dataset.i]; if (x.own) { if (x.f != null) QL.pickFill(x.f); else QL.pickOrder(x.o); } else { set({ event: x.i }); QL.seekEvent(x.i + 1); } inspector(true); }; },
    draw(b, api) {
      const m = D.market, e = m.ev, k = S.k, n = Math.max(12, Math.ceil(b.clientHeight / RH) + 2), a = Math.max(e.lead, k - n), c = m.cursor.go(a), rows = /** @type {any[]} */ ([]);
      for (let i = a; i < k; i++) { const y = e.type[i], own = e.ok[i] && y >= 2 && y <= 4, px = own ? c.opx[e.ref[i]] : e.px[i], s = own ? c.os[e.ref[i]] : e.side[i] > 0 ? 0 : 1; c.step(); rows.push({ i, t: e.t[i], y, px, s, qty: e.qty[i], ref: own || y === 1 ? e.ref[i] : null, ok: e.ok[i], lvl: c.size(s, y === 3 ? e.px[i] : px) }); }
      if (rows.length) rows.push(...ownEvents(rows[0].t, S.t));
      rows.sort((x, z) => z.t - x.t || (z.i ?? 1e12) - (x.i ?? 1e12)); api.rows = rows.slice(0, n);
      const N = QL.Market.NAMES, r = D.exp;
      b.innerHTML = QL.htable([["Event", x => x.own ? "OURS" : num(x.i - e.lead + 1, 0)], ["Time", x => clock(x.t, 6), "l"], ["Type", x => x.own ? x.own : N[x.y] + (x.ok ? "" : " (unknown order)"), "l"], ["Order", x => x.own ? "#" + x.o : x.ref == null ? "" : String(x.ref)], ["Side", x => x.own ? (r.o_side[x.o] > 0 ? "BID" : "ASK") : x.s ? "ASK" : "BID", "c"], ["Price", x => q.px(x.own ? r.o_px[x.o] : x.px)], ["Size", x => q.raw(x.own ? (x.f != null ? r.f_qty[x.f] : x.size ?? r.o_qty[x.o]) : x.qty)], ["Level after", x => x.own ? "" : q.raw(x.lvl)]], api.rows, { pick: 1 });
      [...b.querySelectorAll("tbody tr")].forEach((t, i) => { const x = api.rows[i]; t.className = x.own ? "ours" : (x.i === S.event ? "on " : "") + (x.y >= 4 ? "hit" : x.y === 2 ? "cxl" : ""); });
    },
  };
  function inspector(open) {
    const box = $("#inspect");
    if (open != null) { box.hidden = !open; document.body.classList.toggle("inspecting", open); if (open) requestAnimationFrame(QL.redraw); }
    if (box.hidden || !D.market || !q.hasEvents(S.t)) { if (!box.hidden) $("#inspect .in").innerHTML = `<p class="empty">No event data here</p>`; return; }
    const m = D.market, e = m.ev, i = Math.max(0, S.k - 1), y = e.type[i], c = m.cursor.go(i), own = e.ok[i] && y >= 2 && y <= 4, r = D.exp, t = e.t[i], px = own ? c.opx[e.ref[i]] : e.px[i], s = own ? c.os[e.ref[i]] : e.side[i] > 0 ? 0 : 1, U = q.raw;
    const snap = () => ({ bid: c.best(0), ask: c.best(1), mid: c.mid, lvl: c.size(s, px), first: own ? c.queue(s, px).findIndex(o => o.ref === e.ref[i]) : -1 }), live = r ? r.live(t + 1) : [], place = () => live.map(o => { const w = m.place(c, r.o_side[o] > 0 ? 0 : 1, r.o_px[o], m.joined(r, o)); return w.ahead; });
    const a = snap(), pa = place(); c.step(); const z = snap(), pz = place(), fills = r ? range(r.nF).filter(f => r.f_t[f] === t) : [], j = r ? r.decision(t) : -1, net0 = r ? r.net(t - 1, a.mid) : 0, net1 = r ? r.net(t, z.mid) : 0, n0 = r ? r.contrib.length : 0, W = QL.Market.NAMES;
    $("#inspect .in").innerHTML = `<h4>Event ${num(i - e.lead + 1, 0)}</h4>` + kv([["Time", clock(t, 6)], ["Type", W[y] + (e.kind[i] & 16 ? ", snapshot" : "") + (e.kind[i] & 32 ? ", place inferred" : "")], ["Order number", own || y === 1 ? String(e.ref[i]) : y === 5 ? "hidden order" : "n/a"], ["Price", q.px(px) + (y === 3 && e.px[i] !== px ? ` \u2192 ${q.px(e.px[i])}` : "")], ["Size", U(e.qty[i])], ["Side of the resting order", s ? "ask" : "bid"], own && ["Place in its queue", a.first < 0 ? "n/a" : a.first === 0 ? "first in line" : `${a.first + 1} of ${"line"}`]]) +
      `<h4>Book</h4>` + kv([["Best bid", `${q.px(a.bid)}${a.bid !== z.bid ? " \u2192 " + q.px(z.bid) : ""}`], ["Best ask", `${q.px(a.ask)}${a.ask !== z.ask ? " \u2192 " + q.px(z.ask) : ""}`], ["Mid move, ticks", num(z.mid - a.mid, 1, true), sign(z.mid - a.mid)], ["Size at this price", `${U(a.lvl)} \u2192 ${U(z.lvl)}`]]) +
      `<h4>Our orders</h4>` + (live.length ? kv(live.flatMap((o, x) => [[`${r.o_side[o] > 0 ? "Bid" : "Ask"} ${q.px(r.o_px[o])} \u00d7 ${U(r.left(o, t))}`, `${U(pa[x])}${pa[x] !== pz[x] ? " \u2192 " + U(pz[x]) : ""} ahead`]])) : `<p class="fine">None resting</p>`) + (fills.length ? kv(fills.map(f => ["Filled", `${U(r.f_qty[f])} at ${q.px(r.f_px[f])}, ${QL.Run.REASON[r.f_reason[f]]}`, "up"])) : "") +
      (r && j >= 0 ? `<h4>Strategy, last decision</h4>` + kv([["Decided", `${span(t - r.o_decide[j])} earlier`], ["Reservation price", q.px(r.o_res[j], 2)], ["Half spread, ticks", num(r.o_half[j], 2)], ["Signal, ticks", num(r.w_signal[j], 3, true)], ...range(Math.min(4, n0), x => [QL.FEAT[r.contrib[x]] || r.contrib[x], num(r.w_contrib[j * n0 + x], 3, true)]), ["Volatility, ticks/\u221as", num(r.o_sigma[j], 2)], ["Latency, decision to exchange", span(r.o_arrive[j] - r.o_decide[j])]]) + `<h4>Position and P&L</h4>` + kv([["Inventory", `${q.size(r.position(t - 1))}${r.position(t - 1) !== r.position(t) ? " \u2192 " + q.size(r.position(t)) : ""}`], ["Net P&L", usd(net1)], ["Change at this time stamp", usd(net1 - net0, 4), sign(net1 - net0)]]) : "");
  }
  QL.inspector = inspector;

  // ------------------------------------------------------ files and server
  QL.toast = t => { const e = $("#toast"); e.textContent = t; e.hidden = false; clearTimeout(e.t); e.t = setTimeout(() => { e.hidden = true; }, 3200); };
  /** Offer a file: a normal download, the page host's file dialog when published, or the clipboard as a last resort. */
  QL.save = async (name, data, type) => {
    const blob = data instanceof Blob ? data : new Blob([data], { type }), host = /** @type {any} */ (window).QL_HOST;  // a page that embeds the terminal can save files its own way
    if (host?.use) {
      const d = await host.use("downloads").catch(() => null);
      if (d) { try { await d.save({ filename: name, data: blob }); QL.toast(`Offered ${name}`); } catch (e) { console.warn(e); QL.toast(`${name} was not saved`); } return; }
      if (/^(text|application\/json)/.test(blob.type)) try { await navigator.clipboard.writeText(await blob.text()); return QL.toast(`${name}: copied, downloads are not available here`); } catch { /* said below */ }
      return QL.toast("Files cannot be saved in this view");
    }
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000); QL.toast(`Saved ${name}`);
  };
  QL.api = async (path, body) => { try { const r = await fetch("api/" + path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}); const t = await r.text(); try { return JSON.parse(t); } catch { return { error: `The server answered ${r.status} ${r.statusText}` }; } } catch (e) { return { error: String(e.message || e) }; } };
  // ------------------------------------------------------------- export menu
  const fillsCsv = r => ["time_ns,order,side,price,quantity,maker,reason,mid_before,position_after,wait_ns," + r.horizons_ms.map(h => `markout_${h}ms_ticks`).join(",") + ",spread,slippage,adverse,inventory,fee,impact", ...range(r.nF, f => [S.meta.t0 + r.f_t[f], r.o_id[r.f_order[f]], r.f_side[f], r.f_px[f] * q.tick, r.f_qty[f] / S.meta.instrument.qty_scale, r.f_maker[f], QL.Run.REASON[r.f_reason[f]], r.f_mid0[f] * q.tick, r.f_pos[f] / S.meta.instrument.qty_scale, r.f_age[f], ...r.horizons_ms.map(h => QL.after(f, h)), r.p_spread[f], r.p_slip[f], r.p_adverse[f], r.p_inventory[f], r.p_fee[f], r.p_impact[f]].join(","))].join("\n");
  const queueCsv = r => ["order,side,price,quantity,filled,status,decided_ns,arrived_ns,ended_ns,queue_at_entry,traded_ahead,cancelled_ahead,queue_at_end,behind_at_end,forecast_fill_10s,reservation,half_spread,signal", ...range(r.nO, i => [r.o_id[i], r.o_side[i], r.o_px[i] * q.tick, ...[r.o_qty[i], r.o_done[i]].map(v => v / S.meta.instrument.qty_scale), QL.Run.STATUS[r.o_status[i]], S.meta.t0 + r.o_decide[i], S.meta.t0 + r.o_arrive[i], S.meta.t0 + r.o_end[i], ...[r.o_ahead0[i], r.o_exec[i], r.o_cancel[i], r.o_ahead1[i], r.o_behind1[i]].map(v => v / S.meta.instrument.qty_scale), r.o_pfill[i], r.o_res[i] * q.tick, r.o_half[i], r.w_signal[i]].join(","))].join("\n");
  QL.exports = [
    ["Research report, PDF", () => QL.report("pdf")], ["Research report, HTML", () => QL.report("html")], ["Research report, Markdown", () => QL.report("md")], ["Multi-market report, PDF", () => QL.report("pdf", "all")], ["Multi-market report, HTML", () => QL.report("html", "all")],
    ["Experiment configuration, JSON", () => QL.save(`${S.exp}_config.json`, JSON.stringify(QL.card(S.exp).config, null, 1), "application/json")], ["Experiment results, JSON", () => QL.save(`${S.exp}_results.json`, JSON.stringify({ ...QL.card(S.exp), config: undefined }, null, 1), "application/json")],
    ["Study with all diagnostics, JSON", () => QL.save(`${S.meta.study}_study.json`, JSON.stringify(D.doc), "application/json")], ["P&L attribution, CSV", () => QL.save(`${S.exp}_attribution.csv`, "part,usd\n" + Object.entries(QL.card(S.exp).results).filter(([k]) => k.startsWith("pnl_")).map(([k, v]) => `${k.slice(4)},${v}`).join("\n"), "text/csv")],
    ["Fills with markouts, CSV", () => QL.save(`${S.exp}_fills.csv`, fillsCsv(D.exp), "text/csv")], ["Orders and queue statistics, CSV", () => QL.save(`${S.exp}_orders.csv`, queueCsv(D.exp), "text/csv")], ["P&L path, CSV", () => QL.save(`${S.exp}_pnl.csv`, "time_ns,net,position,mid\n" + range(D.exp.e_t.length, i => [S.meta.t0 + D.exp.e_t[i], D.exp.e_net[i], D.exp.e_pos[i], D.exp.e_mid[i] * q.tick].join(",")).join("\n"), "text/csv")],
  ];

  Object.assign(QL, { step, jumpFill, minimap, drawMini, zoomState: zoom });
})();
