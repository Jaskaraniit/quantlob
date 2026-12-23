// @ts-check
"use strict";
// Live markets and paper trading. The stream of the local server feeds the same order book, the same one-second series and the same
// run object that a replay uses, so all market and execution screens work on them unchanged. What only exists live is below.
// There is no real order anywhere: the server has no function that could send one.

(() => {
  const { S, D, C, num, short, pct, usd, clock, esc, span, set, touch, on, $, $$, range, sum, sign, kv, MINUS } = QL;
  const P = QL.panels, q = QL.q, SEC = 1e9, MS = 1e6, KEEP = 3600;

  const FAM = ["fixed", "avellaneda_stoikov", "inventory_aware", "signal"];
  /** Everything the page knows about the live side. */
  const L = QL.live = /** @type {Record<string, any>} */ ({
    mode: "LIVE", key: "", account: "", source: null, link: "off", heard: 0, back: "",
    row: null, quality: null, windows: [], why: null, accounts: {}, about: {},
    watch: [], feed: {}, recorder: null, run: null, status: null, choices: null,
    sessions: [], session: "", compare: null, health: null, alerts: [], model: null, system: null,
    width: 6e10, shown: null, hist: [], mids: {}, ui: { wire: 0, apply: 0, draw: 0 }, clear: 0, side: "bid", term: "Signal", spans: "1 5 10 30 60", form: {}, watching: "",
  });
  const server = () => !!QL.health?.live;
  const ACTIVE = new Set(["RUNNING", "FLATTENING"]), acc = () => L.accounts[L.account];
  const trading = () => L.watch.some(m => Object.values(m.accounts || {}).some(s => ACTIVE.has(s))) || Object.values(L.accounts).some(a => ACTIVE.has(a.status));
  const paper = () => { const a = acc(); return a && a.status !== "WATCHING" ? a : null; };

  // ------------------------------------------------------------ growing data
  /** The one-second series of a session that is still running. */
  class Seconds {
    constructor(first) { this.n = 0; this.mid_base = 0; this.trades = { n: 0, q95: 0, edges: [], count: [] }; this.min_vol = []; this.min_trend = []; this.min_depth = []; this.min_spread = []; this.regime_thresholds = {}; this.buf = {}; this.first = first; }
    /** @param {Record<string, ArrayLike<number>>} rows */
    push(rows) {
      const names = Object.keys(rows), m = rows[names[0]].length, pad = this.n ? 0 : this.first, n = this.n + pad + m;
      if (!m) return;
      for (const k of names) {
        let b = this.buf[k];
        if (!b || b.length < n) { const c = new Float64Array(Math.max(1024, 2 * n)); if (b) c.set(b); b = this.buf[k] = c; }
        for (let i = 0; i < pad; i++) b[i] = /^(n_|q_a|q_c|buy|sell)/.test(k) ? 0 : rows[k][0] ?? NaN;
        for (let i = 0; i < m; i++) { const v = rows[k][i]; b[this.n + pad + i] = v == null || (k === "mid" && v <= 0) ? NaN : v; }
        this[k] = b.subarray(0, n);
      }
      this.n = n; /** @type {any} */ (this).x = null; /** @type {any} */ (this).memo = null;
    }
  }
  /** Sizes of the trades seen so far, in steps of a tenth of a decade. */
  function sizes() {
    const T = D.market.tape, z = D.session.trades, qs = S.meta.instrument.qty_scale;
    if (T.length < 5) return;
    const v = T.map(x => Math.log10(x.qty / qs)).sort((a, b) => a - b), lo = Math.floor(v[0] * 5), hi = Math.floor(v[v.length - 1] * 5) + 1, c = new Array(hi - lo).fill(0);
    for (const x of v) c[Math.min(hi - lo - 1, Math.floor(x * 5) - lo)]++;
    z.n = v.length; z.edges = range(hi - lo + 1, i => 10 ** ((lo + i) / 5)); z.count = c; z.q95 = 10 ** v[Math.floor(0.95 * (v.length - 1))];
  }

  // -------------------------------------------------------------- connection
  /** Nothing of the last market may stay on the screen under a live header. */
  function blank(key) {
    const [venue, symbol] = key.split(":");
    Object.assign(D, { doc: null, session: null, market: null, exp: null, orders: null });
    Object.assign(L, { key, row: null, quality: null, windows: [], why: null, accounts: {}, about: {}, recorder: null, run: null, hist: [], clear: 0, health: null, alerts: [], model: null });
    Object.assign(S, { meta: { live: true, name: "live:" + key, key, market: symbol, symbol, venue, asset: "", label: "", title: venue, instrument: { symbol, tick: 0.01, qty_scale: 1e8, unit: "coins", currency: "USD" }, t0: 0, t1: 0, experiments: {}, stats: { spread_ticks: 10 }, day_clock: true, free: true }, market: symbol, exp: "", t: 0, k: 0, view: null, region: null, order: -1, fill: -1, event: -1, playing: true }); L.shown = null;
    QL.level = null; QL.regime = {}; QL.pathKey = null;
  }
  let line = Promise.resolve(), ticket = 0;
  /** Follow a live market. @param {string} key for example bitstamp:BTCUSD */
  L.open = async key => {
    if (!server()) return;
    L.close(false); blank(key);
    const my = ++ticket; L.link = "opening"; touch("meta", "live", "t"); QL.redraw();
    const r = await QL.api("live/open", { key });
    if (my !== ticket) return;
    if (r.error) { L.link = "refused"; L.row = { reason: r.error }; QL.toast(r.error); touch("live"); return; }
    L.status = r; listen();
  };
  function listen() {
    L.source?.close();
    const my = ++ticket, src = L.source = new EventSource(`api/live/stream?key=${encodeURIComponent(L.key)}&account=${encodeURIComponent(L.account)}&windows=${encodeURIComponent(L.spans)}`);
    L.link = "opening"; line = Promise.resolve();
    src.onmessage = e => { const at = Date.now(); L.heard = performance.now(); L.link = "open"; line = line.then(() => my === ticket ? take(JSON.parse(e.data), at) : undefined).catch(x => { console.error("live:", x); }); };
    src.onerror = () => { L.link = "lost"; touch("live"); };
  }
  /** @param {boolean} [forget] */
  L.close = (forget = true) => { ticket++; L.source?.close(); L.source = null; L.link = "off"; L.width = 6e10; if (forget) { L.key = ""; L.row = null; } };
  /** Account whose decisions, orders and P&L the screens show. */
  L.show = name => { if (name === L.account && L.source) return; L.account = name; D.exp = null; L.run = null; L.why = null; S.exp = ""; S.order = S.fill = -1; if (L.source) listen(); touch("exp", "live", "meta"); };

  async function take(x, at) {
    if (x.type === "gone") { L.link = "closed"; L.row = { reason: "this market was disconnected" }; touch("live"); return; }
    if (x.type === "wait") { const v = x.status.venues.find(v => L.key.startsWith(v.venue + ":")); L.status = x.status; L.watch = []; L.row = { connected: v?.health?.status === "CONNECTED", book: "WAITING FOR SNAPSHOT", reason: v?.health?.error || "" }; touch("live"); return; }
    if (x.type === "hello") return hello(x);
    if (x.type !== "tick" || !D.market) return;
    const t0 = performance.now();
    L.row = x; L.accounts = x.accounts;
    const now = Math.max(x.now, D.market.info.b); D.market.info.b = now; S.meta.t1 = S.meta.t0 + now;
    if (x.ev) {
      const n = QL.numbers, e = x.ev;
      if (!D.market.append({ n: e.n, t: n(e.t, "f64"), kind: n(e.kind, "u8"), ref: n(e.ref, "u32"), px: n(e.px, "f64"), qty: n(e.qty, "f64") })) return listen();  // full: start again from a fresh picture
    }
    const second = !!x.seconds; if (second) { D.session.push(x.seconds); sizes(); }
    if (x.windows) { L.windows = x.windows; L.why = x.why || null; }
    if (x.quality) { L.quality = x.quality; L.recorder = x.recorder; L.about = x.about; L.watch = x.watch; L.feed = x.feed; L.system = x.system; L.alerts = x.alerts || []; if (x.health?.length && L.health) { L.health.rows.push(...x.health); if (L.health.rows.length > KEEP) L.health.rows.splice(0, L.health.rows.length - KEEP); } if (x.model) { L.model = x.model; touch("model"); } history(x); }
    if (x.run) await run(x.run);
    L.ui.wire = mix(L.ui.wire, Math.max(0, at - x.wall / 1e6));
    if (S.playing) {
      S.t = now; S.k = D.market.n; D.market.main.go(S.k); frame(now);
      touch("t", "k"); if (!(beat++ % 3) || x.run) touch("view", "market");
      if (x.run) touch("exp");
    }
    if (second && !(D.session.n % 5)) QL.minimap(); else if (!S.playing) QL.drawMini();
    touch("live"); if (x.quality) touch("live1");
    L.ui.apply = mix(L.ui.apply, performance.now() - t0);
    const t1 = performance.now(); QL.flush(); L.ui.draw = mix(L.ui.draw, performance.now() - t1);
  }
  let beat = 0;
  /** The window ends at the present. Its length is what the reader chose with the wheel. */
  function frame(now) { if (S.view !== L.shown) L.width = S.view ? Math.max(SEC, Math.min(S.view[1] - S.view[0], 15 * 6e10)) : 6e10; S.view = L.shown = [Math.max(0, now - L.width), now]; }
  const mix = (a, b) => a ? a * 0.95 + b * 0.05 : b;

  async function hello(x) {
    const [pack, ses] = await Promise.all([QL.unpacked(x.market), QL.unpacked(x.session)]), first = !D.market;
    const book = new QL.LiveBook(pack), s = new Seconds(x.first), rows = /** @type {Record<string, any>} */ ({});
    for (const [k] of ses.arrays) rows[k] = ses[k];
    s.push(rows);
    if (!s.n) s.push(Object.fromEntries(Object.keys(rows).map(k => [k, [NaN]])));
    const m = S.meta = { ...S.meta, ...x.meta, asset: x.meta.title, label: x.meta.level === "L3" ? "live, order by order" : "live, sizes per price", t1: x.meta.t0 + x.now, study: x.study };
    D.market = book; D.session = s; book.info.b = Math.max(x.now, book.info.b); L.choices = x.choices; L.health = x.health; L.row ||= x.row; L.mids = L.mids || {};
    if (!S.playing && S.t < book.info.a) { set({ playing: true }); QL.toast("The paused moment is no longer in memory, showing the market now"); }
    sizes();
    if (S.playing) { S.t = x.now; frame(x.now); }
    S.k = book.at(S.t); book.main.go(S.k);
    D.doc = x.study ? await QL.need("doc/" + x.study).catch(() => null) : null;
    if (D.doc) D.doc.cards.forEach(c => { D.cards[c.id] = c; });
    if (S.meta !== m) return;
    touch("meta", "market", "exp", "view", "t", "k", "live", "playing"); QL.minimap(); QL.status(`${m.title}: ${m.note || ""}`);
    if (first) QL.redraw();
    watchAll(x.row);
  }
  /** On a market with frozen study settings all four strategies decide from the start. Without orders: that needs PAPER and a click. */
  async function watchAll(row) {
    if (L.watching === L.key || !S.meta.study || Object.keys(row.accounts).length || !row.healthy) return;
    L.watching = L.key;
    for (const f of FAM) await QL.api("live/start", { key: L.key, strategy: f, watch: true });
    if (!L.account) L.show("signal");
  }
  async function run(r) {
    const [e, o] = await Promise.all([QL.unpacked({ head: r.exp.head, b64: r.exp.b64 }), QL.unpacked(r.orders)]), n = QL.numbers(r.number, "u32");
    e.o_id = e.o_id.map(i => n[i]); o.o_id = o.o_id.map(i => n[i]); o.rest = o.rest || [];
    const id = `paper ${r.account}`, was = D.exp && S.order >= 0 ? D.exp.o_id[S.order] : -1, x = new QL.Run(e, r.card, S.meta.instrument);
    // the newest order can still be on its way: details are about the last one that has arrived
    x.decision = t => { let i = QL.Run.prototype.decision.call(x, t); while (i > 0 && (x.o_status[i] === 5 || isNaN(x.o_arrive[i]))) i--; return i; };
    D.cards[id] = r.card; x.attach(o); x.total = r.exp.head.orders_total;
    D.exp = x; L.run = r; QL.pathKey = null; S.exp = id;
    if (S.order >= 0) S.order = was >= 0 ? x.index(was) : -1;
    if (S.fill >= x.nF) S.fill = -1;
  }
  /** One row per second for the charts about the feed and the delays. */
  function history(x) {
    const u = x.quality, l = u.latency, med = k => l[k] ? l[k].p50 / MS : NaN, z = k => l[k] ? l[k].last / MS : NaN;
    L.hist.push({ t: x.now, messages: u.rates.messages, events: u.rates.events, trades: u.rates.trades, age: x.age_ms, feed: z("feed"), feed50: med("feed"), total: z("total"), total50: med("total"), total99: l.total ? l.total.p99 / MS : NaN, net: Object.fromEntries(Object.entries(x.accounts).map(([k, a]) => [k, a.net])) });
    if (L.hist.length > KEEP) L.hist.shift();
    for (const m of x.watch) { const a = L.mids[m.key] ||= []; a.push(m.mid ?? NaN); if (a.length > 300) a.shift(); }
  }

  // ------------------------------------------------------------------ modes
  /** The switch in the header. @param {string} mode */
  L.enter = mode => {
    if (!server() && D.index.about?.static) { QL.toast("Live data and paper trading run on your computer: python -m quantlob serve"); QL.go(mode === "PAPER" ? "paper" : "live"); return; }
    if (!server()) { QL.toast(QL.health ? "Live data needs the websockets package on the server" : "Live data needs the local server: python -m quantlob serve"); return; }
    L.mode = mode;
    if (!S.meta?.live) { L.back = S.meta?.name || ""; if (S.playing) QL.pause(); const like = S.meta?.market; L.open(L.key || (["BTCUSD", "ETHUSD"].includes(like) ? "bitstamp:" + like : "bitstamp:BTCUSD")); }
    QL.go(mode === "PAPER" ? "paper" : "live"); set({ mode }); touch("live");
  };
  /** Nothing live may stay on the screen either. */
  const leave = () => { L.close(); S.meta = null; S.playing = false; Object.assign(D, { doc: null, session: null, market: null, exp: null }); };
  /** Back to recorded data. Strategies and recordings on the server go on; the header keeps saying so. */
  L.exit = async () => { if (!S.meta?.live) return; const k = L.back || (D.index.datasets.find(d => !d.demo) || D.index.datasets[0]).name; leave(); await QL.open(k); };
  // the replay controls keep their meaning: play is "follow the market", pause and every jump hold the picture while the market goes on
  const { play, pause, seek, seekEvent, open } = QL;
  QL.play = () => { if (S.meta?.live) set({ playing: true }); else play(); };
  QL.pause = () => { if (S.meta?.live) { S.playing = false; touch("playing"); } else pause(); };
  QL.seek = t => { if (S.meta?.live) { if (!D.market) return; QL.pause(); t = Math.max(Math.max(D.market.info.a, L.clear), Math.min(D.market.info.b, t)); } seek(t); };
  QL.seekEvent = k => { if (S.meta?.live) { if (!D.market) return; QL.pause(); } seekEvent(k); };
  QL.open = (key, ...more) => { if (S.meta?.live) leave(); return open(key, ...more); };
  QL.liveView = () => { const m = D.market?.info, v = S.view || [S.t - 6e10, S.t], a = Math.max(v[0], m ? m.a : 0, L.clear); return [a, Math.max(v[1], a + SEC)]; };
  /** Forget what was drawn so far; the market data and the recording are not touched. */
  L.wipe = () => { L.clear = D.market?.info.b || 0; set({ playing: true }); touch("view", "market"); };
  L.stop = async () => { const r = await QL.api("live/kill", {}); QL.toast(r.error || (r.stopped ? "Paper strategy stopped. All simulated orders are cancelled" : "No paper strategy was running")); };
  L.record = async () => {
    const r = await QL.api("live/record", { key: L.key, on: !L.recorder });
    if (r.error) return QL.toast(r.error);
    L.recorder = r.recording; QL.toast(r.finished ? "Recording saved. It is now replayed and compared" : "Recording started"); touch("live1"); if (r.finished) for (const s of [2, 5, 9, 15]) setTimeout(L.list, s * 1000);
  };
  L.list = async () => { if (!server()) return; const r = await QL.api("live/sessions"); if (Array.isArray(r)) { L.sessions = r; touch("rec"); } };

  /** [tone, text]: LIVE is only said while data really arrive and the book is right. */
  L.state = () => {
    const r = L.row;
    if (L.link === "refused") return ["bad", "DATA SOURCE NOT AVAILABLE"];
    if (L.link === "closed" || (L.link === "off" && !L.source)) return ["bad", "DISCONNECTED"];
    if (L.link === "lost" || (L.link === "open" && performance.now() - L.heard > 3000)) return ["bad", "LOCAL SERVER LOST"];
    if (!r) return ["warn", "CONNECTING"];
    if (r.connected === false) return ["bad", "FEED DISCONNECTED"];
    if (r.stale) return ["bad", "STALE MARKET DATA"];
    if (r.book !== "SYNCED") return ["warn", r.book === "RESYNC REQUIRED" ? "BOOK RESYNC REQUIRED" : "BOOK NOT READY"];
    return ["ok", "LIVE DATA"];
  };
  L.good = () => L.state()[0] === "ok";
  const exchange = () => L.row?.exchange && L.link === "open" ? new Date(L.row.exchange / 1e6 + performance.now() - L.heard).toISOString().slice(11, 21) : "--:--:--";
  /** What every number on the screen depends on: session, clock, strategy, delay, queue model, account. The same line on all screens. */
  const context = () => {
    const m = S.meta, K = (k, v, t = "") => `<span${t ? ` title="${t}"` : ""}>${k} <i>${v}</i></span>`; if (!m) return "";
    if (m.live) { const e = L.about[L.account]; return K("Strategy", L.account ? esc(QL.name(L.account)) : "none") + (e ? K("Order delay", `${num(e.latency_ms, 1)} ms`, "MODELED") + K("Queue", `${esc(e.queue)}, ${e.queue_kind}`) + K("Paper account", esc(L.account)) : K("Paper account", "none")); }
    const e = QL.card(S.exp), day = m.day || (m.day_clock && m.t0 < 864e11 ? "2012-06-21" : new Date(m.t0 / 1e6).toISOString().slice(0, 10));
    return K("Session", m.demo ? "synthetic" : day) + (m.statistics ? "" : K("Time", clock(S.t, 1))) + (e ? K("Strategy", esc(QL.name(e.strategy)) + (e.baseline ? ", baseline" : "")) + K("Order delay", `${num(e.latency_ms, 1)} ms`, "MODELED") + K("Queue", esc(e.queue) + (e.queue === "fifo" ? ", ORDER-LEVEL" : ", ESTIMATED")) : "") + K("Paper account", m.live_session && e ? "recorded" : "none");
  };
  let strip = "";
  /** The line above everything: what kind of data this is, what happens to orders, and the way to stop. */
  function exec() {
    const el = $("#exec"), m = S.meta; if (!el) return;
    const recorded = m && !m.live, T = (t, k = "") => `<b class="${k}">${t}</b>`;
    let head = "", facts = "", cls = "is-" + S.mode.toLowerCase();
    if (S.meta?.live || S.mode === "LIVE" || S.mode === "PAPER") {
      const [tone, text] = L.state(), r = L.row || {}, u = L.quality, f = u?.latency?.feed, a = acc();
      const what = S.mode === "PAPER" ? "PAPER EXECUTION" : trading() ? "PAPER STRATEGY RUNNING" : "ANALYTICS ONLY";
      head = T(`${tone === "ok" ? "\u25cf" : tone === "warn" ? "\u25cb" : "\u25a0"} ${text}`, tone) + T(what, S.mode === "PAPER" || trading() ? "pap" : "") + T("NO REAL ORDERS");
      if (S.mode === "PAPER" && a && !ACTIVE.has(a.status)) head += T(a.status === "HALTED" ? "PAPER STRATEGY HALTED" : a.status === "WATCHING" ? "DECIDES ONLY, NO PAPER ORDERS" : "PAPER STRATEGY STOPPED", a.status === "HALTED" ? "bad" : "warn");
      const K = (k, v, c = "") => `<span>${k} <i class="${c}">${v}</i></span>`, bad = u ? u.gaps + u.trade_gaps : 0;
      if (m?.live && r.book) facts = K(esc(m.symbol), esc(m.title || m.venue)) + K("Market data", r.connected ? "CONNECTED" : "DISCONNECTED", r.connected ? "ok" : "bad") + K("Book", esc(r.book), r.book === "SYNCED" ? "ok" : "warn") + (u ? K("Sequence", bad ? `${bad} GAPS` : "OK", bad ? "warn" : "ok") : "") + (r.age_ms != null ? K("Data age", r.age_ms < 1e3 ? `${num(r.age_ms, 0)} ms` : `${num(r.age_ms / 1e3, 1)} s`, r.stale ? "bad" : "") : "") + context() + (f ? K("Feed delay", `${num(f.p50 / MS, 0)} ms`) : "") + (r.per_s != null ? K("Events/s", num(r.per_s, 0)) : "") + K("Exchange clock", exchange());
      else if (r.reason) facts = K("", esc(r.reason), "warn");
    } else {
      head = (m?.demo ? T("\u25c7 DEMO DATA", "warn") + T("SYNTHETIC", "warn") : "") + (S.mode === "RESEARCH" ? T("\u25a0 RESEARCH", "res") + T("RECORDED DATA") : T("\u25cf REPLAY") + T("SIMULATION") + (m && !m.demo ? m.statistics ? T("PUBLISHED STATISTICS", "warn") : T("REAL DATA", "ok") : "")) + (trading() ? T("PAPER STRATEGY RUNNING IN THE BACKGROUND", "pap") : "");
      if (recorded) facts = `<span>${esc(m.market)} <i>${m.demo ? "synthetic order flow, not a market" : m.live_session ? "recorded live session" : `recorded at ${esc(m.venue)}`}</i></span>` + context();
    }
    const run = trading(), rec = L.recorder, html = `<div class="st">${head}</div><div class="fx1">${facts}</div><div class="ct">${m?.live ? `<button id="x-rec" class="${rec ? "on" : ""}">${rec ? `\u25cf Recording ${num(rec.lines ?? rec.messages ?? 0, 0)}` : "Record session"}</button>` : ""}${run || S.mode === "PAPER" ? `<button id="x-stop" ${run ? "" : "disabled"} title="Cancels every simulated order and ends all decisions. Market data, analytics and recording go on. Key: K">\u25a0 STOP STRATEGY</button>` : ""}</div>`;
    if (html !== strip) { strip = html; el.innerHTML = html; }
    if (el.className !== cls) el.className = cls;
  }
  L.exec = exec;
  L.start = () => {
    $("#exec").addEventListener("pointerdown", e => { const b = e.target.closest("button"); if (!b || b.disabled) return; if (b.id === "x-stop") L.stop(); if (b.id === "x-rec") L.record(); });  // on press: the line is redrawn ten times a second and a click could fall between two drawings
    $("#exec").addEventListener("keydown", e => { if (e.key !== "Enter" && e.key !== " ") return; const b = e.target.closest("button"); if (b?.id === "x-stop") L.stop(); if (b?.id === "x-rec") L.record(); });
    on(["live", "mode", "meta", "playing", "health"], exec); setInterval(exec, 500); exec();
    setInterval(async () => { if (!server() || S.meta?.live) return; const r = await QL.api("live/status"); if (r.watch) L.watch = r.watch; }, 5000);  // a strategy may still run after leaving the live screens
  };
  /** Live markets for the list on the left. */
  L.tree = filter => (L.status?.venues || []).map(v => {
    const ms = v.markets.filter(m => !filter || (m.symbol + v.title).toLowerCase().includes(filter)); if (!ms.length) return "";
    return `<h2 data-v="live ${v.venue}" aria-expanded="true">${esc(v.title)}<span>${v.configured ? v.level === "L3" ? "order by order" : "sizes per price" : ""}</span></h2>` + (v.configured ? ms.map(m => { const w = L.watch.find(x => x.key === m.key); return `<a class="m ${m.key === L.key ? "on" : ""}" href="#${S.route}" data-live="${m.key}"><i class="mk ${w?.healthy ? "real" : w ? "demo" : "missing"}">${w?.healthy ? "\u25cf" : w ? "\u25cb" : "\u00b7"}</i><b>${m.symbol}</b><canvas data-key="${m.key}"></canvas><em>${w?.mid ? num(w.mid, 2) : ""}</em></a>`; }).join("") : `<p class="nc">${v.venue.toUpperCase()} LIVE<br>${esc(v.reason)}</p>`);
  }).join("");

  // ------------------------------------------------------------------ panels
  const free = { free: true };
  const tag = (t, k) => `<i class="tag ${k}">${t}</i>`, MEAS = tag("MEASURED", "actual"), MOD = tag("MODELED", "scenario"), EST = tag("ESTIMATED", "assumed");
  const est = () => (L.about[L.account]?.queue_kind || (S.meta?.level === "L2" ? "ESTIMATED" : "ORDER-LEVEL")) === "ESTIMATED";
  const off = b => { b.innerHTML = `<p class="empty">${!server() ? "Live data needs the local server: <code>python -m quantlob serve</code>" : L.row?.reason ? esc(L.row.reason) : "Waiting for the first messages"}</p>`; };
  const none = "No paper account on this market yet. Start one on the Paper Desk.";

  P.livePrice = { ...P.price, title: "Price and microprice", deps: ["view", "exp", "fill", "market"], chart: () => { const c = P.price.chart(); if (q.fine()) { const p = D.market.path(...q.view()), m = Float64Array.from(p.bid, (b, i) => (p.aq[i] * b + p.bq[i] * p.ask[i]) / (p.aq[i] + p.bq[i])); c.marks.splice(2, 0, { type: "line", step: true, name: "Microprice", x: p.t, y: m, color: C.model, w: 1, alpha: 0.85 }); } return c; } };

  // order flow in rolling windows
  P.lvFlow = {
    title: "Order flow", deps: ["live"], note: "Counted from the messages of the last seconds. Signed: aggressive buying minus selling. Windows can be changed, up to 300 s.",
    tools: `<label>Windows, s <input data-r="spans" size="13" inputmode="numeric" aria-label="Rolling windows in seconds"></label>`,
    mount(b, api) { const i = $("[data-r=spans]", api.root); i.value = L.spans; i.onchange = () => { const v = [...new Set((i.value.match(/\d+/g) || []).map(Number).filter(x => x >= 1 && x <= 300))].sort((a, z) => a - z).slice(0, 6); L.spans = v.length ? v.join(" ") : "1 5 10 30 60"; i.value = L.spans; i.blur(); if (L.source) listen(); }; },
    draw(b) {
      if (!L.windows.length) return off(b);
      const W = L.windows, u = q.size, row = (n, f, c) => `<tr><td class="l">${n}</td>${W.map(w => { const v = f(w); return `<td class="${c ? c(w) : ""}">${w.complete ? v : `<span class="na">${v}</span>`}</td>`; }).join("")}</tr>`, tone = f => w => f(w) > 0 ? "bidtx" : f(w) < 0 ? "asktx" : "";
      b.innerHTML = `<table class="t flowt"><thead><tr><th class="l">Window</th>${W.map(w => `<th>${w.seconds < 60 || w.seconds % 60 ? w.seconds + " s" : w.seconds / 60 + " min"}</th>`).join("")}</tr></thead><tbody>` +
        row("Aggressive buys", w => u(w.buy)) + row("Aggressive sells", w => u(w.sell)) + row("Signed volume", w => (w.net > 0 ? "+" : "") + u(w.net), tone(w => w.net)) + row("Trade imbalance", w => num(w.imbalance, 2, true), tone(w => w.imbalance)) + row("Trades", w => num(w.trades, 0)) +
        row("Order flow imbalance", w => (w.ofi > 0 ? "+" : "") + num(w.ofi, 2), tone(w => w.ofi)) + row("Orders added", w => num(w.n_add, 0)) + row("Orders cancelled", w => num(w.n_cancel, 0)) + row("Cancelled per added", w => num(w.cancel_add, 2)) + row("Volatility, ticks/\u221as", w => num(w.vol_ticks, 1)) + row("Mid moves", w => num(w.mid_moves, 0)) + `</tbody></table>`;
    },
  };
  P.lvDelta = { title: "Cumulative delta", deps: ["view", "market"], need: "events", note: "Aggressive buying minus selling since the left edge.", chart: () => { const [a, z] = q.view(), T = D.market.tape.filter(x => x.t >= a && x.t <= z), qs = S.meta.instrument.qty_scale, x = [a], y = [0]; let c = 0; for (const t of T) { x.push(t.t); y.push(c += (t.buy ? 1 : -1) * t.qty / qs); } x.push(z); y.push(c); return { x: { kind: "time" }, y: { label: q.unit + "s", zero: true }, marks: [{ type: "area", step: true, x, y, color: c >= 0 ? C.bid : C.ask }, { type: "line", step: true, name: "Delta", x, y, color: C.ink }] }; } };

  // our simulated orders
  P.lvOrders = {
    title: "Paper orders", deps: ["live", "exp"], note: () => { const a = paper(); return a ? `${num(a.orders, 0)} sent, ${num(a.cancels, 0)} cancelled, ${num(a.fills, 0)} fills, ${num(a.rejects, 0)} rejected. Simulated, never sent anywhere.` : "Simulated, never sent anywhere."; },
    mount(b) { b.onclick = async e => { const i = e.target.dataset?.cancel; if (i == null) return; const r = await QL.api("live/command", { key: L.key, account: L.account, op: "cancel", order: +i }); if (r.error) QL.toast(r.error); }; },
    draw(b) {
      const a = paper(); if (!a) { b.innerHTML = `<p class="empty">${none}</p>`; return; }
      const e = est(), T = a.resting;
      b.innerHTML = (T.length ? `<table class="t"><thead><tr><th>Order</th><th class="c">Side</th><th>Price</th><th>Left</th><th>Ahead</th><th>Fill in 10 s</th><th>Wait</th><th>Age</th><th></th></tr></thead><tbody>${[...T].sort((x, y) => y.price - x.price).map(o => `<tr class="${o.side > 0 ? "buy" : "sell"}"><td>${o.id}${o.manual ? " by hand" : ""}</td><td class="c">${o.side > 0 ? "BID" : "ASK"}</td><td>${q.px(o.price)}</td><td>${q.size(o.left)}</td><td>${q.size(o.ahead)}</td><td>${pct(o.p_fill, 0)}</td><td>${o.eta_s == null ? "n/a" : o.eta_s > 600 ? "> 10 min" : num(o.eta_s, 1) + " s"}</td><td>${num(o.age_ms / 1e3, 1)} s</td><td><button data-cancel="${o.id}" title="Cancel this simulated order">\u00d7</button></td></tr>`).join("")}</tbody></table>` : `<p class="empty">No paper order rests in the book${a.in_flight ? `, ${a.in_flight} on their way` : ""}. ${ACTIVE.has(a.status) ? apart(L.account) : ""}</p>`) + `<p class="fine">Fill chance and wait: ${EST} from the queue ahead and the recent rate of trades and cancels. ${e ? `Queue: ${EST}` : `Queue: ${tag("ORDER-LEVEL", "actual")}`}</p>`;
    },
  };
  P.lvQueue = {
    title: "Paper queue position", deps: ["live", "exp"], note: () => est() ? "This feed shows sizes per price only, so every place in line is an estimate." : "Every order of the exchange is visible: we stand behind all that arrived before ours.",
    draw(b) {
      const a = paper(); if (!a) { b.innerHTML = `<p class="empty">${none}</p>`; return; }
      const T = [...a.resting].sort((x, y) => y.price - x.price); if (!T.length) { b.innerHTML = `<p class="empty">No paper order rests in the book</p>`; return; }
      b.innerHTML = T.slice(0, 4).map(o => { const all = Math.max(o.ahead0, o.ahead) + o.size + o.behind || 1, w = v => (100 * v / all).toFixed(2) + "%", col = o.side > 0 ? "var(--bid)" : "var(--ask)", gone = Math.max(0, o.ahead0 - o.ahead);
        return `<div class="lq"><p><b class="${o.side > 0 ? "bidtx" : "asktx"}">${o.side > 0 ? "BID" : "ASK"} ${q.px(o.price)}</b><span>${est() ? EST : ""}</span></p><div class="lqb"><i style="width:${w(gone)};background:repeating-linear-gradient(45deg,var(--line2) 0 2px,transparent 2px 5px)" title="gone"></i><i style="width:${w(o.ahead)};background:${col}"></i><i style="width:${w(o.left)};background:var(--ours);min-width:5px"></i><i style="width:${w(o.behind)};background:var(--line2)"></i></div>
          <p>${q.size(o.ahead0)} ahead when it joined \u2192 ${q.size(o.traded)} traded, ${q.size(o.gone)} cancelled \u2192 <b>${q.size(o.ahead)} ahead now</b></p></div>`; }).join("");
    },
  };
  const wide = "auto", book = a => kv([["Position", (a.position > 0 ? "+" : "") + q.size(a.position), sign(a.position)], ["Target", q.size((L.why?.target || 0) * (L.why ? cfg().quote_qty / S.meta.instrument.qty_scale : 0))], ["Limit", q.size(capOf())], ["Used", pct(a.use.inventory)], ["Average entry", a.avg_entry == null ? "n/a" : num(a.avg_entry, 2)], ["Mark, mid", num(a.mark, 2)], ["Value", usd(a.exposure, 2, false)], ["Unrealized", usd(a.unrealized, 4), sign(a.unrealized)], ["Realized", usd(a.realized, 4), sign(a.realized)]], wide);
  const cfg = () => L.run?.card.config.strategy || {}, capOf = () => (L.run?.card.config.risk?.max_pos || 0) / (S.meta.instrument.qty_scale || 1);
  P.lvInv = {
    title: "Paper inventory", deps: ["live", "exp"],
    draw(b) { const a = paper(); if (!a) { b.innerHTML = `<p class="empty">${none}</p>`; return; } const u = Math.max(-1, Math.min(1, capOf() ? a.position / capOf() : 0)); b.innerHTML = `<div class="gauge"><i style="left:${50 + 50 * u}%"></i><span>${MINUS}${q.size(capOf())}</span><span>0</span><span>${q.size(capOf())}</span></div>` + book(a); },
  };
  P.lvPnl = {
    title: "Paper P&L", deps: ["live1", "exp"], note: () => paper() ? "After assumed fees and modelled impact, marked at the mid." : "",
    draw(b) {
      const a = paper(); if (!a) { b.innerHTML = `<p class="empty">${none}</p>`; return; }
      if (!$("canvas", b)) b.innerHTML = `<canvas class="lvp"></canvas><div></div>`;
      const h = L.hist.filter(x => x.net[L.account] != null).map(x => x.net[L.account]);
      QL.spark($("canvas", b), h.length > 1 ? h : [0, 0], a.net >= 0 ? C.pos : C.neg);
      $("div", b).innerHTML = kv([["Net", usd(a.net, 4), sign(a.net)], ["Realized", usd(a.realized, 4), sign(a.realized)], ["Unrealized", usd(a.unrealized, 4), sign(a.unrealized)], ["Fees, MODELED", usd(a.fees, 4), sign(a.fees)], ["Impact, MODELED", usd(a.impact, 4), sign(a.impact)], ["Bought / sold", `${q.size(a.bought)} / ${q.size(a.sold)}`]], wide);
    },
  };

  // paper desk
  const opt = (list, v, name = x => x) => list.map(x => `<option value="${x}" ${x === v ? "selected" : ""}>${esc(name(x))}</option>`).join("");
  const FEES = { crypto_best: "best published tier", crypto_mid: "middle tier", crypto_retail: "retail tier", zero: "no fees" }, QM = { fifo: "FIFO, order-level", conservative: "conservative", depletion: "depletion", probabilistic: "probabilistic" };
  P.pdControl = {
    title: "Paper strategy", deps: ["live1", "meta"], note: "",
    mount(b) {
      b.addEventListener("input", e => { const n = e.target.name; if (n) L.form[n] = e.target.type === "checkbox" ? e.target.checked : e.target.value; });
      b.addEventListener("click", async e => {
        const d = e.target.dataset?.do; if (!d) return; e.preventDefault();
        const f = Object.fromEntries($$("[name]", b).map(x => [x.name, x.type === "checkbox" ? x.checked : x.value]));
        if (d === "start") {
          const lim = {}; for (const k of ["max_inventory", "max_order", "max_notional", "max_open", "max_loss", "max_quotes_s", "max_msgs_s"]) lim[k] = +f[k];
          const r = await QL.api("live/start", { key: L.key, strategy: f.strategy, source: f.source, latency_ms: f.latency === "measured" ? "measured" : +f.latency, fees: f.fees, queue: f.queue, quote_notional: +f.quote_notional, limits: lim, resume: f.resume, record: f.record || undefined });
          if (r.error) return QL.toast(r.error);
          L.mode = "PAPER"; set({ mode: "PAPER" }); L.account = ""; L.show(r.key); QL.toast("Paper strategy started. No real order is sent");
        }
      });
    },
    draw(b, api) {
      if (!L.choices) return off(b);
      const k = S.meta.name + S.meta.level; if (api.made === k) return; api.made = k;
      const c = L.choices, f = { strategy: L.account || "signal", source: S.meta.study ? "study" : "live", latency: "measured", fees: "crypto_mid", queue: c.queues[0], quote_notional: 1000, resume: false, record: true, ...c.limits, ...L.form }, n = (k, t, w = 6) => `<label>${t}<input name="${k}" value="${f[k]}" size="${w}" inputmode="decimal"></label>`;
      if (!c.queues.includes(f.queue)) f.queue = c.queues[0]; if (!S.meta.study) f.source = "live";
      b.innerHTML = `<p class="pban">PAPER TRADING \u2014 NO REAL ORDERS</p><form class="form pd" onsubmit="return false"><label>Strategy<select name="strategy">${opt(c.strategies, f.strategy, QL.name)}</select></label><label>Settings<select name="source">${opt(S.meta.study ? ["study", "live"] : ["live"], f.source, x => x === "study" ? "frozen in the study" : "measured on this session")}</select></label>
        <label>Order delay<select name="latency">${opt(["measured", "0", "1", "5", "20", "100"], String(f.latency), x => x === "measured" ? "from this connection" : x + " ms")}</select></label><label>Fees<select name="fees">${opt(c.fees, f.fees, x => FEES[x] || x)}</select></label><label>Queue model<select name="queue">${opt(c.queues, f.queue, x => QM[x] || x)}</select></label>${n("quote_notional", `Order value, ${S.meta.instrument.currency}`)}
        <h4>Limits</h4>${n("max_inventory", "Inventory, orders")}${n("max_order", "Order size, orders")}${n("max_notional", "Position value")}${n("max_open", "Open orders")}${n("max_loss", "Daily loss")}${n("max_quotes_s", "Quotes per s")}${n("max_msgs_s", "Messages per s")}
        <label class="ck"><input type="checkbox" name="record" ${f.record ? "checked" : ""}>Record the session</label><label class="ck"><input type="checkbox" name="resume" ${f.resume ? "checked" : ""}>Resume after a resync</label><div class="row"><button class="go" data-do="start">Start paper strategy</button></div></form>
        <p class="fine">Orders are filled by the simulator of the historical studies, against live market events. Stopping: \u25a0 STOP STRATEGY at the top, or key K.</p>`;
    },
  };
  /** A decided price. Without a size the strategy stays out, and the reason is said. */
  const side = (u, s, k) => { if (!u) return "<td>n/a</td>"; const on = u[s + "_qty"] > 0, far = L.about[k]?.max_depth; return `<td class="${on ? s + "tx" : "na"}" title="${on ? `${q.size(u[s + "_qty"])} at this price` : `No order: the price is more than ${num(far, 0)} ticks behind the best one`}">${q.px(u[s])}${on ? "" : " \u00d7"}</td>`; };
  const apart = k => { const u = L.accounts[k]?.quote; return u && !u.bid_qty && !u.ask_qty ? `At this volatility the strategy wants more than ${num(L.about[k]?.max_depth, 0)} ticks of distance on both sides, so it sends no orders.` : ""; };
  P.pdAccounts = {
    title: "Strategies on this market", deps: ["live", "exp"], note: () => apart(L.account) || "Signal, decision, simulated order. Select a line to see its orders and P&L on every screen. \u00d7: decided, but too far from the market for an order.",
    mount(b) { b.addEventListener("pointerdown", async e => { const x = e.target.closest("button[data-op]"), t = e.target.closest("tr[data-a]"); if (x) { const r = await QL.api("live/command", { key: L.key, account: x.dataset.a, op: x.dataset.op }); if (r.error) QL.toast(r.error); } else if (t) L.show(t.dataset.a); }); },
    draw(b) {
      const A = Object.entries(L.accounts); if (!A.length) { b.innerHTML = `<p class="empty">${L.good() ? none : esc(L.state()[1])}</p>`; return; }
      b.innerHTML = `<table class="t"><thead><tr><th class="l">Strategy</th><th class="l">State</th><th>Signal</th><th>Reservation</th><th>Decided bid</th><th>Decided ask</th><th>Orders</th><th>Fills</th><th>Position</th><th>Net P&amp;L</th><th></th></tr></thead><tbody>${A.map(([k, a]) => { const u = a.quote, run = ACTIVE.has(a.status), w = a.status === "WATCHING"; return `<tr data-a="${k}" data-n="1" class="${k === L.account ? "on" : ""}"><td class="l">${esc(QL.name(k))}</td><td class="l ${run ? "ok" : a.status === "HALTED" ? "bad" : w ? "" : "warn"}" title="${esc(a.reason)}">${w ? "DECIDES ONLY" : a.status}${!run && !w && a.reason ? `: ${esc(a.reason)}` : ""}</td><td>${u ? num(u.alpha, 2, true) : "n/a"}</td><td>${u ? q.px(u.reservation, 1) : "n/a"}</td>${side(u, "bid", k)}${side(u, "ask", k)}<td>${w ? "none" : num(a.orders, 0)}</td><td>${w ? "none" : num(a.fills, 0)}</td><td class="${sign(a.position)}">${q.size(a.position)}</td><td class="${sign(a.net)}">${w ? "n/a" : usd(a.net, 3)}</td><td>${run ? `<button data-op="stop" data-a="${k}">Stop</button> <button data-op="flatten" data-a="${k}" title="Close the simulated position and stop">Flatten</button>` : w || a.status === "HALTED" ? "" : `<button data-op="resume" data-a="${k}">Resume</button>`}</td></tr>`; }).join("")}</tbody></table>`;
    },
  };
  P.pdRisk = {
    title: "Paper risk limits", deps: ["live", "exp", "live1"], note: () => { const a = paper(); return a ? `${num(a.held_back, 0)} messages held back by a limit` : ""; },
    draw(b) {
      const a = paper(), l = L.about[L.account]?.limits; if (!a || !l) { b.innerHTML = `<p class="empty">${none}</p>`; return; }
      const row = (n, use, txt) => `<div class="rk"><span>${n}</span><i><u class="${use >= 1 ? "bad" : use > 0.8 ? "warn" : ""}" style="width:${Math.min(100, 100 * use).toFixed(1)}%"></u></i><b>${txt}</b></div>`;
      b.innerHTML = (a.status === "HALTED" ? `<p class="pban bad">PAPER STRATEGY HALTED: ${esc(a.reason)}</p>` : "") + row("Inventory", a.use.inventory, `${q.size(Math.abs(a.position))} of ${q.size(capOf())}`) + row("Position value", a.use.notional, `${usd(a.exposure, 0, false)} of ${usd(l.max_notional, 0, false)}`) + row("Open orders", a.use.open, `${a.open} of ${l.max_open}`) + row("Daily loss", a.use.loss, `${usd(Math.max(0, -a.net), 2, false)} of ${usd(l.max_loss, 0, false)}`) +
        kv([["Order size limit", `${num(l.max_order, 1)} orders of ${usd(L.about[L.account].quote_notional, 0, false)}`], ["Quote rate limit", `${l.max_quotes_s} per second`], ["Message rate limit", `${l.max_msgs_s} per second`], ["State of the engine", a.risk_state, a.risk_state === "normal" ? "ok" : "warn"], ["Kill switch", ACTIVE.has(a.status) ? "armed, key K" : "strategy is off"]]);
    },
  };
  P.pdOrder = {
    title: "Paper order by hand", deps: ["meta", "exp"], note: "Enters the same simulator as the orders of the strategy.",
    mount(b) {
      b.innerHTML = `<form class="form" onsubmit="return false"><label>Size<input name="size" size="8" inputmode="decimal"></label><label>Limit price<input name="price" size="10" inputmode="decimal"></label><div class="row"><button data-s="BUY" data-o="limit">Bid</button><button data-s="SELL" data-o="limit">Offer</button><button data-s="BUY" data-o="market">Buy at market</button><button data-s="SELL" data-o="market">Sell at market</button></div></form><p class="fine">SIMULATED. Limits apply to these orders too.</p>`;
      b.addEventListener("click", async e => { const d = e.target.dataset; if (!d.o) return; if (!paper()) return QL.toast(none); const r = await QL.api("live/command", { key: L.key, account: L.account, op: d.o, side: d.s, size: +$("[name=size]", b).value, price: +$("[name=price]", b).value }); QL.toast(r.error || `Paper ${d.o} order accepted`); });
    },
    draw(b) { const s = $("[name=size]", b), p = $("[name=price]", b); if (!s.value && D.market && L.row?.book === "SYNCED") { s.value = (1000 / (D.market.main.mid * q.tick)).toFixed(5); p.value = (D.market.main.best(0) * q.tick).toFixed(2); } },
  };

  // why this quote
  const TERMS = { Mid: "The middle of the best bid and the best ask.", Signal: "Weights times features give the expected move of the mid. The sum is capped.", Inventory: "Shifts both quotes so that the position is more likely to shrink towards its target.", "Base spread": "Half spread that balances fill rate and profit per fill, from the fill intensity.", Volatility: "Wider when the price moves more.", "Order flow": "Wider when trades run one way.", Hawkes: "Self-exciting arrival rates of trades, orders and cancels.", Rounded: "Prices are rounded away from the market and never cross it." };
  const steps = w => { const s = L.side === "bid" ? 1 : -1, px = (s > 0 ? w.bid : w.ask) - w.mid, v = [["Signal", w.signal], ["Inventory", w.skew], ["Base spread", -s * w.base], ["Volatility", -s * w.vol], ["Order flow", -s * w.flow]], t = sum(v.map(x => x[1])); return [...v, ["Rounded", px - t], [s > 0 ? "Paper bid" : "Paper ask", px]]; };
  P.lvWhy = {
    title: "Why this quote?", deps: ["live"], note: () => L.why ? `${QL.name(L.account)}. Ticks from the mid. Select a bar for its inputs.${L.why.exact ? "" : " A newer event arrived after the decision; the parts are being updated."}` : "",
    tools: `<span class="seg" data-r="side"><button data-s="bid" class="on">Bid</button><button data-s="ask">Ask</button></span>`,
    mount(b, api) { $("[data-r=side]", api.root).onclick = e => { const s = e.target.dataset.s; if (!s) return; L.side = s; $$("[data-r=side] button", api.root).forEach(x => x.classList.toggle("on", x === e.target)); touch("live"); }; },
    chart: () => {
      const w = L.why; if (!w || !w.bid) return null;
      const v = steps(w), n = v.length, y0 = [], y = []; let at = 0; v.forEach(([, d], i) => { if (i === n - 1) { y0.push(0); y.push(d); } else { y0.push(at); y.push(at += d); } });
      const col = k => k === n - 1 ? (L.side === "bid" ? C.bid : C.ask) : k === 0 ? C.model : k === 1 ? C.warn : k === n - 2 ? C.ink3 : C.s3;
      return { x: { kind: "cat", cats: v.map(x => x[0]) }, y: { label: "ticks from mid" }, marks: [{ type: "bars", y0, y, color: col, tag: k => num(v[k][1], 1, true), tip: k => `<b>${num(v[k][1], 4, true)} ticks</b> ${v[k][0]}`, pick: k => { L.term = v[k][0]; touch("live"); } }, { type: "hline", y: 0, color: C.axis }, { type: "hline", y: w.signal + w.skew, color: C.ink2, tag: "reservation price", dash: [2, 3], free: true }] };
    }, why: () => L.account ? "No quote yet" : "Choose a strategy first",
  };
  P.lvQuote = {
    title: "From the mid to the quote", deps: ["live"], note: () => L.account ? QL.name(L.account) : "",
    mount(b) { b.addEventListener("pointerdown", e => { const t = e.target.closest("tr[data-t]"); if (t) { L.term = t.dataset.t; touch("live"); } }); },
    draw(b) {
      const w = L.why; if (!w) { b.innerHTML = `<p class="empty">No strategy decides on this market yet</p>`; return; }
      const f = w.features, R = [["Mid", "Mid price", q.px(w.mid, 1)], ["Mid", "Microprice", q.px(w.micro, 2)], ["Signal", "Signal, ticks", num(w.signal, 2, true)], ["Signal", "Fair value", q.px(w.fair, 2)], ["Inventory", "Inventory shift, ticks", num(w.skew, 2, true)], ["Inventory", "Reservation price", q.px(w.reservation, 2)], ["Base spread", "Base half spread, ticks", num(w.base, 2)], ["Volatility", "Volatility part, ticks", num(w.vol, 2)], ["Order flow", "Order flow part, ticks", num(w.flow, 2)], ["Hawkes", "Hawkes imbalance", num(f.hawkes_imb, 2, true)], ["Rounded", "Bid", q.px(w.bid)], ["Rounded", "Ask", q.px(w.ask)]];
      b.innerHTML = `<table class="t"><tbody>${R.map(([t, n, v]) => `<tr data-t="${t}" data-n="1" class="${t === L.term ? "on" : ""}"><td class="l">${n}</td><td>${v}</td></tr>`).join("")}</tbody></table>`;
    },
  };
  P.lvTerm = {
    title: "Inputs of this part", deps: ["live"], note: () => L.term,
    draw(b) {
      const w = L.why; if (!w) { b.innerHTML = `<p class="empty">Nothing selected</p>`; return; }
      const f = w.features, F = QL.FEAT || {}, t = L.term, rows = t === "Signal" ? Object.entries(w.contrib).sort((a, z) => Math.abs(z[1]) - Math.abs(a[1])).map(([k, v]) => [F[k] || k, `${num(f[k], 3, true)} \u2192 ${num(v, 2, true)}`, sign(v)]) : t === "Inventory" ? [["Position, orders", num(w.inventory, 2, true)], ["Target, orders", num(w.target, 2, true)], ["Shift, ticks", num(w.skew, 2, true)]] : t === "Volatility" ? [["Volatility, ticks/\u221as", num(w.sigma, 2)], ["Part of the half spread", num(w.vol, 2)]] : t === "Order flow" ? [["Trade imbalance", num(f.trade_imb_w1, 2, true)], ["OFI, fast", num(f.ofi_w1, 3, true)], ["OFI, slow", num(f.ofi_w3, 3, true)], ["Part of the half spread", num(w.flow, 2)]] : t === "Hawkes" ? [["Buy intensity, 1/s", num(f.hawkes_buy, 3)], ["Sell intensity, 1/s", num(f.hawkes_sell, 3)], ["New orders, 1/s", num(f.hawkes_add, 1)], ["Cancels, 1/s", num(f.hawkes_cancel, 1)], ["Imbalance", num(f.hawkes_imb, 2, true)], ["Weight in the signal", w.contrib.hawkes_imb == null ? "0: no gain on unseen data" : num(w.contrib.hawkes_imb, 2, true)]] : t === "Base spread" ? [["Base half spread, ticks", num(w.base, 2)], ["Half spread, bid", num(w.half_bid, 2)], ["Half spread, ask", num(w.half_ask, 2)]] : t === "Mid" ? [["Imbalance at the touch", num(f.imb1, 2, true)], ["Microprice minus mid, ticks", num(f.micro_dev, 2, true)], ["Spread, ticks", num(f.spread, 1)]] : [["Bid", q.px(w.bid)], ["Bid size", q.size(w.bid_qty)], ["Ask", q.px(w.ask)], ["Ask size", q.size(w.ask_qty)]];
      b.innerHTML = `<p>${TERMS[t] || TERMS.Rounded}</p>` + (rows.length ? kv(rows) : `<p class="fine">This strategy uses no signal.</p>`);
    },
  };

  // data quality
  const G = { gaps: "Messages missing between two consecutive ones", trade_gaps: "Trade numbers missing", duplicates: "Delivered twice, ignored", malformed: "Could not be read, ignored", invalid: "Impossible values: the book is taken again", stale: "Older than the book, ignored", late: "Fragments that arrived after their batch", unknown: "Named an order that is not in the book", resyncs: "Book thrown away and taken again", snapshots: "Complete books taken from the exchange", snapshots_refused: "Did not fit to the stream", crossed: "Best bid above best ask", locked: "Best bid equal to best ask", confirmed: "Trades seen on both channels", unconfirmed: "Trades seen on one channel only" };
  const NEUTRAL = new Set(["snapshots", "confirmed", "locked"]);
  P.dqState = {
    title: "Feed", deps: ["live"], ...free,
    draw(b) {
      const r = L.row, u = L.quality, [tone, text] = L.state(); if (!r || !server()) return off(b);
      const X = (n, v, c = "", s = "") => `<div><span>${n}</span><b class="${c}">${v}</b><small>${s}</small></div>`, ago = r.age_ms == null ? null : r.age_ms / 1e3;
      b.innerHTML = `<div class="tiles">${X("State", text, tone)}${X("Connection", r.connected ? "CONNECTED" : "DISCONNECTED", r.connected ? "ok" : "bad", L.feed[S.meta.venue] ? `${L.feed[S.meta.venue].reconnects} reconnects` : "")}${X("Order book", esc(r.book || "n/a"), r.book === "SYNCED" ? "ok" : "warn", esc(r.reason || ""))}${X("Last message", ago == null ? "n/a" : ago < 1 ? num(r.age_ms, 0) + " ms ago" : num(ago, 1) + " s ago", r.stale ? "bad" : "", u ? `stale after ${num(u.stale_after_s, 0)} s` : "")}${u ? X("Messages/s", num(u.rates.messages, 0)) + X("Book updates/s", num(u.rates.book, 0)) + X("Trades/s", num(u.rates.trades, 1)) + X("Orders in the book", num(u.orders, 0)) : ""}</div>` + (u ? `<p class="fine">Last sequence number: <code>${esc(String(u.sequence))}</code></p>` : "");
    },
  };
  P.dqTable = {
    title: "What was wrong with the data", deps: ["live1"], ...free, note: "Since this market was opened.",
    draw(b) { const u = L.quality; if (!u) return off(b); b.innerHTML = QL.htable([["Check", r => r[0], "l"], ["Count", r => num(r[1], 0), r => r[1] && !NEUTRAL.has(r[2]) ? "warn" : ""], ["Meaning", r => r[3], "l"]], Object.entries(G).filter(([k]) => u[k] != null).map(([k, t]) => [k.replace("_", " "), u[k], k, t])); },
  };
  P.dqClock = {
    title: "Clocks", deps: ["live1"], ...free, note: "Exchange time and computer time are never mixed. Books, signals and paper orders run on exchange time.",
    draw(b) { const u = L.quality; if (!u) return off(b); const c = u.clock, t = x => x ? new Date(x / 1e6).toISOString().slice(11, 23) : "n/a"; b.innerHTML = kv([["Exchange, estimated", t(u.exchange_now)], ["This computer", t(u.local_now)], ["Last exchange stamp", t(u.last_exchange)], ["Exchange minus local", c.offset_ms == null ? "n/a" : num(c.offset_ms, 1, true) + " ms"], ["Certain bounds", `${c.lo_ms == null ? "n/a" : num(c.lo_ms, 0, true)} to ${c.hi_ms == null ? "unknown" : num(c.hi_ms, 0, true)} ms`], ["Round trip, ping", c.rtt_ms == null ? "n/a" : num(c.rtt_ms, 0) + " ms"]]) + `<p class="fine">${c.hi_ms == null ? "This exchange does not answer time requests, so the upper bound is unknown and the offset rests on half a round trip." : "The exchange answers time requests, which bounds the offset on both sides."}</p>`; },
  };
  const hist = k => ({ x: L.hist.map(h => h.t), y: L.hist.map(h => h[k]) });
  const range1 = () => { const h = L.hist; return { kind: "num", fmt: v => clock(v, 0), min: h[0].t, max: Math.max(h[h.length - 1].t, h[0].t + 3e10) }; };
  P.dqRates = { title: "Messages per second", deps: ["live1"], ...free, chart: () => L.hist.length > 2 ? { x: range1(), y: { zero: true }, marks: [{ type: "line", name: "Messages", ...hist("messages"), color: C.s1 }, { type: "line", name: "Trades x 10", x: L.hist.map(h => h.t), y: L.hist.map(h => h.trades * 10), color: C.ink }] } : null, why: () => "Collecting" };
  P.dqAge = { title: "Age of the newest message", deps: ["live1"], ...free, note: "Milliseconds since the last message arrived, once per second.", chart: () => L.hist.length > 2 ? { x: range1(), y: { label: "ms", zero: true }, marks: [{ type: "line", name: "Age", ...hist("age"), color: C.s3 }] } : null, why: () => "Collecting" };
  P.dqLog = {
    title: "What happened", deps: ["live1"], ...free, note: "Connections, resynchronizations, strategies, recordings. Local time, UTC.",
    draw(b) { const u = L.quality; if (!u) return off(b); b.innerHTML = QL.htable([["Time", r => new Date(r.at / 1e6).toISOString().slice(11, 23), "l"], ["Event", r => r.what, r => "l " + (/unhealthy|lost|resync|halt/i.test(r.what) ? "warn" : "")], ["Detail", r => r.detail, "l"]], [...u.incidents].reverse()); },
  };
  P.dqAudit = {
    title: "Audit against the exchange", deps: ["live1"], ...free, note: "Every few minutes a fresh complete book is requested and compared with ours.",
    draw(b) { const u = L.quality; if (!u) return off(b); b.innerHTML = u.audits.length ? QL.htable([["Time", r => new Date(r.at / 1e6).toISOString().slice(11, 19), "l"], ["Compared", r => `${num(r.total, 0)} ${r.what}`], ["Different", r => r.different == null ? "n/a" : num(r.different, 0), r => r.different ? "bad" : "ok"], ["Note", r => r.note, "l"]], [...u.audits].reverse()) : `<p class="empty">The first audit follows a minute after the connection</p>`; },
  };

  // delays
  const STAGE = [["feed", "Exchange stamp to receipt"], ["decode", "Decode"], ["queue", "Wait for the thread"], ["group", "Wait for the rest of a batch"], ["normalize", "Normalize"], ["book", "Order book"], ["analytics", "Analytics"], ["strategy", "Strategies and paper orders"], ["record", "Recording"], ["total", "Receipt to all done"]];
  P.llChain = {
    title: "From the exchange to this screen", deps: ["live1"], ...free, note: "Medians. The first step contains the difference of two clocks and is corrected with the estimated offset.",
    draw(b) {
      const u = L.quality; if (!u?.latency?.total) return off(b);
      const l = u.latency, m = k => l[k] ? l[k].p50 / MS : NaN, net = m("feed") + (u.clock.offset_ms || 0), proc = m("decode") + m("queue") + m("normalize"), D2 = (v, d = 2) => isFinite(v) ? `${num(v, d)} ms` : "n/a";
      const X = [["Exchange to us", D2(net, 0), EST, "network and the exchange's own delay"], ["Decode, check", D2(proc, 3), MEAS, "sequence check, normalizer"], ["Batch", D2(m("group"), 2), MEAS, "wait for messages of the same moment"], ["Order book", D2(m("book"), 3), MEAS, ""], ["Analytics", D2(m("analytics"), 3), MEAS, "features, flow windows"], ["Decision", D2(m("strategy"), 3), MEAS, "strategy and paper engine"], ["To this page", D2(L.ui.wire, 1), MEAS, "sent ten times a second"], ["Draw", D2(L.ui.apply + L.ui.draw, 1), MEAS, "book, series, visible charts"]];
      b.innerHTML = `<div class="chain path">${X.map(([n, v, t, s]) => `<div><span>${n}</span><b>${v}</b>${t}<small>${s}</small></div>`).join("")}</div>`;
    },
  };
  P.llTable = {
    title: "Delay of every stage, ms", deps: ["live1"], ...free, note: "MEASURED on this computer, last 4,096 messages or batches.",
    draw(b) { const u = L.quality; if (!u) return off(b); const f = v => num(v / MS, v < 1e5 ? 4 : v < 1e7 ? 3 : 1); b.innerHTML = QL.htable([["Stage", r => r[1], "l"], ["Median", r => f(r[2].p50)], ["90%", r => f(r[2].p90)], ["99%", r => f(r[2].p99)], ["Largest", r => f(r[2].max)], ["Last", r => f(r[2].last)], ["Count", r => num(r[2].n, 0)]], STAGE.filter(([k]) => u.latency[k]).map(([k, n]) => [k, n, u.latency[k]])) + `<p class="fine">This page: ${num(L.ui.wire, 1)} ms from the server, ${num(L.ui.apply, 1)} ms to update the book, ${num(L.ui.draw, 1)} ms to draw. ${MEAS}</p>`; },
  };
  P.llTime = { title: "Receipt to all done, over time", deps: ["live1"], ...free, chart: () => L.hist.length > 2 ? { x: range1(), y: { label: "ms, logarithmic", log: true }, marks: [{ type: "line", name: "Median", ...hist("total50"), color: C.ink }, { type: "line", name: "99%", ...hist("total99"), color: C.warn }] } : null, why: () => "Collecting" };
  P.llFeed = { title: "Exchange stamp to receipt, over time", deps: ["live1"], ...free, note: "Contains the difference of the two clocks.", chart: () => L.hist.length > 2 ? { x: range1(), y: { label: "ms", zero: true }, marks: [{ type: "line", name: "Last message", ...hist("feed"), color: C.s1, w: 1 }, { type: "line", name: "Median", ...hist("feed50"), color: C.ink }] } : null, why: () => "Collecting" };
  P.llBench = {
    title: "Stress test", deps: ["live1"], ...free, note: () => { const b = D.index?.live_bench; return b ? `MEASURED ${b.created} UTC, ${b.computer}` : ""; },
    chart: () => { const s = D.index?.live_bench?.stress; if (!s) return null; const x = s.map(r => r.messages_per_s); return { x: { kind: "log", label: "messages per second, recorded feed played faster and faster", fmt: short }, y: { label: "delay, ms", log: true }, marks: [{ type: "line", name: "99%", x, y: s.map(r => r.delay_ms.p99), color: C.warn, points: 2.5 }, { type: "line", name: "Median", x, y: s.map(r => r.delay_ms.p50), color: C.ink, points: 2.5 }, { type: "vline", x: s.filter(r => !r.keeps_up).slice(0, 1).map(r => r.messages_per_s), tag: "falls behind", color: C.neg, free: true }] }; },
    why: () => "Not measured yet: python -m quantlob live-bench",
  };
  P.llModel = {
    title: "What the paper orders assume", deps: ["live1"], ...free, note: "A paper order never travels, so its delay can only be modelled.",
    draw(b) { const l = L.run?.card.latency, a = L.about[L.account]; b.innerHTML = (l && a ? `<p>${esc(a.latency)}</p>` + kv([["Market data to strategy", num(l.feed_ns / MS, 2) + " ms"], ["Decision", num(l.decision_ns / MS, 2) + " ms"], ["Way to the exchange", num(l.network_ns / MS, 2) + " ms"], ["Matching engine", num(l.exchange_ns / MS, 2) + " ms"], ["Sum", num((l.feed_ns + l.decision_ns + l.network_ns + l.exchange_ns) / MS, 2) + " ms"]]) : `<p class="empty">${none}</p>`) + `<p class="fine">${MOD} The round trip of an order was never measured, because no order was ever sent.</p>`; },
  };

  // watchlist and recordings
  P.wlLive = {
    title: "Live watchlist", deps: ["live1", "health"], ...free, note: "One connection per exchange carries all its markets. Select a market to open it.",
    mount(b) { b.addEventListener("click", async e => { const t = e.target.closest("[data-key]"), x = e.target.dataset?.do; if (!t) return; const k = t.dataset.key; if (x === "close") { const r = await QL.api("live/close", { key: k }); L.status = r.venues ? r : L.status; L.watch = r.watch || L.watch; if (k === L.key) L.link = "closed"; touch("live1"); return; } if (x === "add") { const r = await QL.api("live/open", { key: k }); if (r.error) return QL.toast(r.error); L.status = r; touch("live1"); return; } if (k !== L.key) { L.account = ""; L.open(k); } }); QL.api("live/status").then(r => { if (r.venues) { L.status = r; touch("live1"); } }); },
    draw(b) {
      if (!L.status) return off(b);
      const rows = L.status.venues.flatMap(v => v.configured ? v.markets.map(m => ({ v, m, w: L.watch.find(x => x.key === m.key) })) : []), off1 = L.status.venues.filter(v => !v.configured);
      b.innerHTML = `<table class="t"><thead><tr><th class="l">Market</th><th class="l">Exchange</th><th>Price</th><th class="l">5 min</th><th>Spread</th><th>Depth, 5 levels</th><th>Imbalance</th><th>Volatility</th><th>Trades/min</th><th>Events/s</th><th class="l">State</th><th class="l">Paper</th><th></th></tr></thead><tbody>${rows.map(({ v, m, w }) => `<tr data-key="${m.key}" data-n="1" class="${m.key === L.key ? "on" : w ? "" : "off"}"><td class="l"><b>${m.symbol}</b></td><td class="l">${esc(v.title)}</td>${w ? `<td>${num(w.mid, 2)}</td><td class="l"><canvas data-m="${m.key}"></canvas></td><td>${num(w.spread, 0)}</td><td>${w.depth == null ? "n/a" : "$" + short(w.depth)}</td><td class="${w.imbalance > 0 ? "bidtx" : "asktx"}">${num(w.imbalance, 2, true)}</td><td>${num(w.vol, 1)}</td><td>${num(w.trades_per_min, 0)}</td><td>${num(w.per_s, 0)}</td><td class="l ${w.healthy ? "ok" : "bad"}">${w.healthy ? "\u25cf SYNCED" : w.stale ? "STALE MARKET DATA" : esc(w.book)}${w.recording ? ", recording" : ""}</td><td class="l">${Object.entries(w.accounts).filter(([, s]) => s !== "WATCHING").map(([k, s]) => `${QL.name(k)}: ${s}`).join(", ") || "none"}</td><td>${m.key === L.key ? "" : `<button data-do="close">Disconnect</button>`}</td>` : `<td colspan="10" class="l">not connected</td><td><button data-do="add">Connect</button></td>`}</tr>`).join("")}${off1.map(v => `<tr class="off"><td class="l"><b>${v.markets.length} stocks</b></td><td class="l">${esc(v.title)}</td><td colspan="11" class="l">${v.venue.toUpperCase()} LIVE: ${esc(v.reason)}. ${esc(v.note)}</td></tr>`).join("")}</tbody></table>`;
      for (const c of $$("canvas[data-m]", b)) QL.spark(c, L.mids[c.dataset.m] || [], C.ink2);
    },
  };
  const when = t => t ? new Date(t / 1e6).toISOString().slice(0, 19).replace("T", " ") : "n/a";
  P.rsTable = {
    title: "Sessions recorded from live feeds", deps: ["rec", "live1", "health"], ...free, note: "Raw messages, normalized events, commands and paper accounts. Each can be replayed like any historical day.",
    mount(b) {
      L.list();
      b.addEventListener("click", async e => {
        const t = e.target.closest("tr[data-id]"), d = e.target.dataset?.do; if (!t) return; const id = t.dataset.id;
        if (d === "replay") { QL.go("overview"); return QL.open("live_" + id); }
        if (L.session !== id || d === "compare") { L.session = id; L.compare = null; touch("rec"); const r = d === "compare" ? await QL.api("live/compare", { id }) : await QL.api(`live/file/${id}/compare.json`); if (L.session === id) { L.compare = r; if (d === "compare") L.list(); touch("rec"); } }
      });
    },
    draw(b) {
      if (!server()) return off(b);
      if (!L.sessions.length) { b.innerHTML = `<p class="empty">Nothing recorded yet. "Record session" at the top starts a recording.</p>`; return; }
      const file = (id, n, t) => `<a href="api/live/file/${id}/${n}" ${/json|csv|zip/.test(n) ? `download="${id}_${n}"` : `target="_blank"`}>${t}</a>`;
      const P0 = s => s.papers?.[0], total = (s, k) => s.papers?.length ? sum(s.papers.map(p => p[k])) : null, issues = s => Object.entries(s.issues || {});
      b.innerHTML = `<table class="t"><thead><tr><th class="l">Session</th><th></th><th class="l">Exchange</th><th class="l">Data</th><th class="l">Began, UTC</th><th>Minutes</th><th>Events</th><th class="l">Strategy</th><th class="l">Config</th><th class="l">Code</th><th>Orders</th><th>Fills</th><th>Net P&amp;L</th><th class="l">Data quality</th><th class="l">Replay against live</th></tr></thead><tbody>${L.sessions.map(s => `<tr data-id="${s.id}" data-n="1" class="${s.id === L.session ? "on" : ""}"><td class="l"><b>${esc(s.symbol)}</b></td><td class="l">${s.status === "complete" ? `<button data-do="replay">Replay</button> <button data-do="compare">Compare</button>` : ""}</td><td class="l">${esc(s.venue)}</td><td class="l">${s.level === "L3" ? "order-level" : s.level ? "price-level" : ""}</td><td class="l">${when(s.began)}</td><td>${s.ended ? num((s.ended - s.began) / 6e10, 1) : "n/a"}</td><td>${num(s.events, 0)}</td><td class="l">${(s.accounts || []).length > 2 ? `${s.accounts.length} strategies` : (s.accounts || []).map(QL.name).join(", ") || "none"}</td><td class="l">${P0(s)?.config_hash?.slice(0, 8) || ""}</td><td class="l">${(s.code_hash || "").slice(0, 8) || "not stored"}</td><td>${total(s, "orders") == null ? "" : num(total(s, "orders"), 0)}</td><td>${total(s, "fills") == null ? "" : num(total(s, "fills"), 0)}</td><td class="${sign(total(s, "net") || 0)}">${total(s, "net") == null ? "" : num(total(s, "net"), 2, true)}</td><td class="l ${issues(s).length ? "warn" : "ok"}">${s.status !== "complete" ? "" : issues(s).length ? issues(s).map(([k, v]) => `${v} ${k.replace("_", " ")}`).join(", ") : "no gap, nothing lost"}</td><td class="l ${!s.compared ? "" : s.compared.startsWith("REPLAY REPRO") ? "ok" : "bad"}">${s.status !== "complete" ? s.status : s.compared ? (s.compared.startsWith("REPLAY REPRO") ? "identical" : esc(s.compared.split(/[:.]/)[0])) + (/audit/.test(s.compared) ? ", audit differs" : "") : "not compared yet"}</td></tr>`).join("")}</tbody></table>`;
    },
  };
  const FILES = [["report.pdf", "Report, PDF"], ["report.json", "Report, JSON"], ["seconds.csv", "Seconds, CSV"], ["trades.csv", "Trades, CSV"], ["paper_orders.csv", "Paper orders, CSV"], ["paper_fills.csv", "Paper fills, CSV"], ["dataset.zip", "Everything a replay needs, ZIP"]];
  P.rsDetail = {
    title: "This session", deps: ["rec", "health"], ...free, note: () => L.session,
    mount(b) {
      b.addEventListener("click", async e => {
        const d = e.target.dataset, s = L.sessions.find(x => x.id === L.session);
        if (d.do === "aside") { const c = $("[name=confirm]", b).value.trim(), r = await QL.api("session/discard", { id: s.id, confirm: c }); QL.toast(r.error || `Put aside: ${r.kept_as}`); if (!r.error) { L.session = ""; L.compare = null; L.list(); } }
        if (d.back) { const r = await QL.api("session/restore", { name: d.back }); QL.toast(r.error || `${r.id} is back in the list`); L.list(); touch("rec"); }
      });
    },
    async draw(b) {
      if (!server()) return off(b); const s = L.sessions.find(x => x.id === L.session);
      if (!s) { b.dataset.for = ""; const g = await QL.api("session/discarded"); if (b.dataset.for) return; b.innerHTML = `<p class="empty">Select a session</p>` + (Array.isArray(g) && g.length ? `<h4>Put aside</h4>` + g.map(x => `<p class="fine">${esc(x.id)}, ${num(x.bytes / 1e6, 1)} MB <button data-back="${esc(x.name)}">Bring back</button></p>`).join("") : ""); return; }
      if (b.dataset.for === s.id + s.compared + s.report) return; b.dataset.for = s.id + s.compared + s.report;
      b.innerHTML = kv([["Session id", s.id], ["Source", `${s.venue}, public feed, ${s.level === "L3" ? "FULL ORDER-LEVEL DATA" : "PRICE-LEVEL DEPTH"}`], ["From, UTC", when(s.began)], ["To, UTC", s.ended ? when(s.ended) : "cut off, recovered"], ["Messages, events", `${num(s.lines, 0)}, ${num(s.events, 0)}`], ["Size", `${num(s.size / 1e6, 1)} MB`], ["Hash of the raw messages", s.raw_sha || "n/a"], ["Hash of the events", s.tape_sha || "n/a"], ["Engine, live package", `${s.engine || "not stored"}, ${s.code_hash || "not stored"}`], ["Alerts while it ran", num(s.alerts, 0)]]) +
        ((s.papers || []).length ? `<h4>Paper accounts</h4>` + QL.htable([["Strategy", p => QL.name(p.label), "l"], ["Config", p => p.config_hash], ["Queue", p => p.queue || "", "l"], ["Orders", p => num(p.orders, 0)], ["Fills", p => num(p.fills, 0)], ["Net P&L", p => num(p.net, 2, true), "s"]], s.papers) : "") +
        `<h4>Export</h4><p class="links">${s.report ? FILES.filter(([n]) => s.papers?.length || !n.startsWith("paper")).map(([n, t]) => `<a href="api/live/file/${s.id}/${n}" ${/json|csv|zip/.test(n) ? `download="${s.id}_${n}"` : `target="_blank"`}>${t}</a>`).join("") : "The report is being written"}</p><h4>Take it out of the list</h4><p class="fine">The recording is moved to data/live/.trash and can be brought back. Type its id to confirm.</p><div class="row"><input name="confirm" size="34" placeholder="${s.id}" aria-label="Session id"><button data-do="aside">Put aside</button></div>`;
    },
  };
  P.rsCompare = {
    title: "Live against replay", deps: ["rec"], ...free, note: () => L.session,
    draw(b) {
      const c = L.compare; if (!L.session) { b.innerHTML = `<p class="empty">Select a session</p>`; return; } if (!c) { b.innerHTML = `<p class="empty">Running the session again</p>`; return; } if (c.error) { b.innerHTML = `<p class="empty">Not compared yet. "Compare" runs the raw messages through the replay engine.</p>`; return; }
      const v = x => typeof x === "string" ? x : num(x, Number.isInteger(x) ? 0 : 4);
      b.innerHTML = `<p class="pban ${c.verdict.startsWith("REPLAY REPRO") ? "good" : "bad"}">${esc(c.verdict)}</p>` + QL.htable([["Metric", r => r.metric, "l"], ["Live", r => v(r.live)], ["Replay", r => v(r.replay)], ["Largest difference", r => v(r.worst)], ["Different", r => `${num(r.different, 0)} of ${num(r.compared, 0)}`, r => r.status === "ok" ? "ok" : "bad"], ["First difference", r => r.first ? `${r.first.ts ? new Date(r.first.ts / 1e6).toISOString().slice(11, 23) + ", " : ""}${r.first.account ? r.first.account + ", " : ""}${r.first.row != null ? "row " + r.first.row + ", " : ""}${r.first.field || ""}: ${v(r.first.live)} live, ${v(r.first.replay)} replayed` : r.different ? "see the report" : "none", r => r.different ? "l bad" : "l na"], ["What was compared", r => r.what, "l"]], c.rows) + c.not_compared.map(t => `<p class="fine">${esc(t)}</p>`).join("");
    },
  };

  // ----------------------------------------------------------------- screens
  Object.assign(QL.views, {
    live: ["Live Desk", "LIVE", [[[4, ["ladder", 34], ["tape", 21], ["lvFlow", 23]], [8, ["livePrice", 25], ["heatmap", 29], ["queueImb", 12], ["ofi", 12]]], [[3, ["lvOrders", 22]], [3, ["lvQueue", 22]], [3, ["lvInv", 22]], [3, ["lvPnl", 22]]]], false, "LD"],
    paper: ["Paper Desk", "LIVE", [[[12, ["pdAccounts", 20]]], [[3, ["pdControl", 58], ["pdOrder", 22]], [6, ["livePrice", 32], ["lvOrders", 24], ["fillsBlotter", 24]], [3, ["pdRisk", 30], ["lvInv", 25], ["lvPnl", 25]]], [[6, ["pnlCurve", 34]], [6, ["waterfall", 34]]]], false, "PD"],
    quote: ["Live Quote", "LIVE", [[[12, ["pdAccounts", 20]]], [[6, ["lvWhy", 42]], [3, ["lvQuote", 42]], [3, ["lvTerm", 42]]], [[8, ["livePrice", 38]], [4, ["lvFlow", 38]]]], false, "LQU"],
    liveflow: ["Live Flow", "LIVE", [[[5, ["lvFlow", 34], ["tape", 66]], [7, ["livePrice", 25], ["lvDelta", 20], ["ofi", 18], ["queueImb", 18], ["volume", 19]]]], false, "LF"],
    feed: ["Live Data Quality", "LIVE", [[[12, ["dqState", 18]]], [[5, ["dqTable", 50]], [4, ["dqRates", 25], ["dqAge", 25]], [3, ["dqClock", 50]]], [[8, ["dqLog", 32]], [4, ["dqAudit", 32]]]], false, "LDQ"],
    delays: ["Live Latency", "LIVE", [[[12, ["llChain", 15]]], [[7, ["llTable", 44]], [5, ["llModel", 44]]], [[4, ["llFeed", 41]], [4, ["llTime", 41]], [4, ["llBench", 41]]]], false, "LLT"],
    markets: ["Live Watchlist", "LIVE", [[[12, ["wlLive", 100]]]], false, "LWL"],
    recordings: ["Recordings", "LIVE", [[[12, ["rsTable", 40]]], [[12, ["rsCompare", 60]]]], false, "REC"],
  });
  QL.sections.splice(1, 0, "LIVE");
  /** Screens of the other groups that make sense while the market is still running. */
  QL.liveScreens = new Set(["overview", "book", "depth", "tape", "flow", "liquidity", "micro", "execution", "queue", "inventory", "pnl", "drawdown", "live", "paper", "quote", "liveflow", "feed", "delays", "markets", "recordings"]);
  for (const k of ["orders", "queueHero", "queueChart", "queueLog"]) P[k].l3 = true;
  for (const k of ["profile", "churn"]) P[k].recorded = true;  // averages over a finished session
})();
