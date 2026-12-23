// @ts-check
"use strict";
// Operations: observatory, health of the feed through time, alerts, paper accounts, risk, deployment, sessions, safety.
// Everything here is measured by the local server or read from its records. Without the server these panels say so.

(() => {
  const { S, D, C, num, short, pct, usd, esc, span, touch, $, kv } = QL;
  const P = QL.panels, q = QL.q, L = QL.live, SEC = 1e9;
  const free = { free: true }, server = () => !!QL.health?.live;
  const wall = t => new Date(t / 1e6).toISOString().slice(11, 19);
  const need = b => { b.innerHTML = `<p class="empty">${!QL.health ? "Measured by the local server: <code>python -m quantlob serve</code>" : "No live feed is open. LIVE in the header opens one."}</p>`; };
  const lamp = t => `<i class="lamp ${t}"></i>`;
  let sys = /** @type {any} */ (null);
  /** Load of the server: with every live update, else asked for every two seconds while a panel shows it. */
  const poll = async () => { if (!QL.health || !$("[data-p=obEngine]")) return; const r = await QL.api("system"); if (!r.error) { sys = r; touch("sys"); } };
  setInterval(poll, 2000);

  // ------------------------------------------------------------ observatory
  P.obFeeds = {
    title: "Feeds", deps: ["live1", "health"], ...free, server: true, note: "One line per connection and market. Rates over five seconds.",
    draw(b) {
      const W = L.watch.length ? L.watch : L.status?.markets || []; if (!server()) return need(b);
      if (!W.length) { if (!asked) { asked = true; QL.api("live/status").then(r => { if (r.venues) { L.status = r; touch("live1"); } }); } const v = L.status?.venues || []; b.innerHTML = QL.htable([["Venue", x => x.title, "l"], ["Data", x => !x.configured ? "" : x.level === "L3" ? "FULL ORDER-LEVEL DATA" : "PRICE-LEVEL DEPTH", "l"], ["Instruments", x => x.markets.map(m => m.symbol).join(", "), "l"], ["Connection", x => x.configured ? "ready, not opened" : "DATA SOURCE NOT CONFIGURED", x => x.configured ? "l na" : "l warn"]], v) + `<p class="fine">LIVE in the header opens a feed. The rows below then fill with measured values.</p>`; return; }
      b.innerHTML = QL.htable([["Venue", m => lineOf(m.venue)?.title || m.venue, "l"], ["Instrument", m => m.symbol, "l"], ["Connection", m => m.connected ? "CONNECTED" : "DISCONNECTED", m => m.connected ? "ok" : "bad"], ["Data", m => m.level === "L3" ? "FULL ORDER-LEVEL" : "PRICE-LEVEL DEPTH", "l"], ["Messages /s", m => num(lineOf(m.venue)?.per_s, 0)], ["Events /s", m => num(m.per_s, 0)], ["Trades /min", m => num(m.trades_per_min, 0)], ["Book", m => m.book, m => m.book === "SYNCED" ? "ok" : "warn"], ["Reconnects", m => num(lineOf(m.venue)?.reconnects, 0)], ["Data age", m => m.age_ms == null ? "n/a" : `${num(m.age_ms, 0)} ms`, m => m.stale ? "bad" : ""]], W) + `<p class="fine nq">NASDAQ LIVE: DATA SOURCE NOT CONFIGURED. The interface for a TotalView feed exists; no data are shown in its place.</p>`;
    },
  };
  let asked = false; const lineOf = v => L.feed[v] || L.status?.venues.find(x => x.venue === v)?.health;
  P.obChecks = {
    title: "What was verified", deps: ["meta", "model"], ...free, note: "Records of the last complete check.",
    draw(b) {
      const I = D.index, t = I?.tests, s = I?.safety, g = I?.golden; if (!t) { b.innerHTML = `<p class="empty">No record</p>`; return; } const n = k => t.suites.reduce((a, x) => a + x[k], 0), v = QL.validationOf(S.meta?.study)?.metrics || {}, off = Object.values(v).filter(m => m.enough && m.bias_lo != null && (m.bias_lo > 0 || m.bias_hi < 0)).length;
      const R = [[n("failed") ? "bad" : "ok", "Tests", `${num(n("passed"), 0)} passed, ${num(n("failed"), 0)} failed, ${num(n("skipped"), 0)} skipped`, t.when], [s?.impossible ? "ok" : "bad", "Real orders", s ? s.verdict : "not checked", `${num(s?.files, 0)} source files searched`], [I.engine === t.engine ? "ok" : "warn", "Engine", I.engine === t.engine ? "the tested engine is the running engine" : `tests ran with ${t.engine}`, I.engine], [g ? "ok" : "warn", "Golden record", g ? "every stored run equals its record" : "none", ""], [off ? "warn" : "ok", "Models of this market", `${off} of ${Object.keys(v).length} forecasts are biased`, "see Model Validation"], ["ok", "Data", `${num(I.datasets.length, 0)} studied sessions, every one with a content hash`, `built ${I.built?.slice(0, 16).replace("T", " ")}`]];
      b.innerHTML = `<table class="t rows"><tbody>${R.map(r => `<tr><td class="l">${lamp(r[0])}</td><td class="l">${r[1]}</td><td class="l wrap">${esc(r[2])}</td><td class="l na">${esc(r[3])}</td></tr>`).join("")}</tbody></table>`;
    },
  };
  const stage = k => L.quality?.latency?.[k], ms = x => x == null ? "n/a" : span(x);
  P.obEngine = {
    title: "Engine", deps: ["live1", "sys", "health"], ...free, server: true, mount() { poll(); }, note: "MEASURED in this process: typical (median) and slow (99%) of the last 4,096 updates.",
    draw(b) {
      const s = S.meta?.live ? L.system : sys?.system, h = QL.health, u = S.meta?.live ? L.quality : null; if (!h) return need(b);
      const t = (k, n) => stage(k) ? [n, `${ms(stage(k).p50)}, slow ${ms(stage(k).p99)}`] : null;
      b.innerHTML = kv([u && t("book", "Book update"), u && t("analytics", "Features and samples"), u && t("strategy", "Strategies"), u && t("pnl", "P&L of one account"), u && t("total", "Receipt to done"), u && ["Events per second", num(u.rates.events, 0)], u && ["Queue updates per second", num(u.queue_updates, 0)],
        ["CPU of the server", s ? `${num(s.cpu_percent, 0)}% of one core, ${s.cores} cores` : `load ${num(h.load, 2)} on ${h.cores} cores`], ["Memory now", s?.rss_mb ? `${num(s.rss_mb, 0)} MB` : "n/a"], ["Memory at most", `${num(s?.peak_mb ?? h.rss_mb, 0)} MB`], ["Waiting messages", s ? num(s.backlog, 0) : "no feed"], ["Waiting for the disk", s ? num(s.writing, 0) : "no recording"], ["Latest tick was late by", s ? `${num(s.lag_ms, 1)} ms` : "n/a"], !S.meta?.live && sys && ["Computations waiting", num(sys.waiting, 0)], !S.meta?.live && sys && ["Kept data pieces", `${num(sys.cache_mb, 0)} MB`], ["Last jump in the browser", QL.perf.seek != null ? `${num(QL.perf.seek, 1)} ms` : "n/a"], ["Drawing in the browser", S.meta?.live ? `${num(L.ui.draw, 1)} ms per update` : QL.perf.frame != null ? `${num(QL.perf.frame, 1)} ms per frame` : "n/a"]].filter(Boolean));
    },
  };
  const accounts = () => Object.entries(L.accounts);
  P.obStrategies = {
    title: "Strategies", deps: ["live"], ...free, server: true, note: "PAPER EXECUTION. No real orders.",
    mount(b, api) { b.onclick = e => { const t = e.target.closest("tr[data-i]"); if (t) { L.show(api.rows[+t.dataset.i][0]); QL.go("states"); } }; },
    draw(b, api) { const A = api.rows = accounts(); if (!A.length) return server() && S.meta?.live ? void (b.innerHTML = `<p class="empty">No strategy on this market yet</p>`) : need(b); b.innerHTML = QL.htable([["Strategy", x => QL.name(x[0]), "l"], ["State", x => x[1].status === "WATCHING" ? "DECIDES ONLY" : x[1].status, x => ({ RUNNING: "ok", HALTED: "bad", FLATTENING: "warn" })[x[1].status] || ""], ["Orders", x => num(x[1].orders, 0)], ["Fills", x => num(x[1].fills, 0)], ["Inventory", x => q.size(x[1].position)], ["Net P&L", x => usd(x[1].net), "s"], ["Fill rate", x => x[1].orders ? pct(x[1].fills / x[1].orders, 1) : "n/a"], ["Adverse, 1 s", x => { const m = x[0] === L.account ? QL.card(S.exp)?.results?.adverse_selection_ticks : null; return m == null ? x[0] === L.account ? "n/a" : "choose it" : `${num(m, 1, true)} t`; }]], A, { pick: 1, on: x => x[0] === L.account }); },
  };
  /** @returns {[number|null, string]} */
  const use = (v, lim, f = x => x) => lim ? [Math.min(1.2, v / lim), `${f(v)} of ${f(lim)}`] : [null, `${f(v)}, no limit`];
  /** All limits of a paper account: [name, share, text]. */
  /** @returns {[string, number|null, string][]} */
  const limits = (a, p) => { const l = a.limits; if (!l) return []; const cur = S.meta.instrument.currency === "USDT" ? v => `${num(v, 2)} USDT` : v => usd(v, 2, false); return [["Inventory", ...use(Math.abs(a.position), l.inventory, q.size)], ["Notional", ...use(a.exposure, l.notional, cur)], ["Open orders", ...use(a.open, l.open, v => num(v, 0))], ["Paper loss", ...use(Math.max(0, -a.net), l.loss, cur)], ["Order rate, busiest second", ...use(p?.busiest_s || 0, l.msgs_s, v => `${num(v, 0)} msg/s`)], ["Drawdown", null, `${cur(a.drawdown)} below the best`]]; };
  const barOf = (x, w = 1) => x == null ? "" : `<svg class="use" viewBox="0 0 120 9" preserveAspectRatio="none"><rect width="100" height="9" fill="${C.bg}"/><rect width="${Math.min(120, 100 * x * w)}" height="9" fill="${x >= 1 ? C.neg : x >= 0.8 ? C.warn : C.ink3}"/><rect x="80" width=".8" height="9" fill="${C.warn}"/><rect x="99.2" width=".8" height="9" fill="${C.neg}"/></svg>`;
  P.obRisk = {
    title: "Risk", deps: ["live", "live1"], ...free, server: true, note: "Chosen account. Yellow mark: 80% of the limit. Red mark: the limit.",
    draw(b) { const a = L.accounts[L.account]; if (!a?.limits) return S.meta?.live ? void (b.innerHTML = `<p class="empty">No paper account is chosen</p>`) : need(b); b.innerHTML = `<table class="t rows"><tbody>${limits(a, L.about[L.account]?.pace).map(([k, x, t]) => `<tr><td class="l">${k}</td><td class="bar1">${barOf(x)}</td><td>${esc(t)}</td></tr>`).join("")}<tr><td class="l">Kill switch</td><td></td><td class="${a.risk_state === "HALTED" ? "bad" : "ok"}">${a.status === "HALTED" ? "TRIGGERED" : "armed, key K"}</td></tr></tbody></table>`; },
  };
  P.obQuality = {
    title: "Data quality", deps: ["live1", "health"], ...free, server: true, note: "Counted from the messages of this session.",
    draw(b) { const u = S.meta?.live ? L.quality : null; if (!u) return need(b); const R = [["Sequence gaps", u.gaps + u.trade_gaps], ["Duplicates", u.duplicates], ["Malformed", u.malformed + u.invalid], ["Stale stamps", u.stale], ["Late stamps", u.late], ["Unknown orders", u.unknown], ["Books taken again", u.resyncs], ["Crossed book", u.crossed], ["Snapshots refused", u.snapshots_refused]]; b.innerHTML = `<table class="t rows"><tbody>${R.map(([k, v]) => `<tr><td class="l">${lamp(v ? k === "Late stamps" || k === "Duplicates" ? "warn" : "warn" : "ok")} ${k}</td><td class="${v ? "warn" : ""}">${num(v, 0)}</td></tr>`).join("")}</tbody></table>`; },
  };

  // ----------------------------------------------------- health of the feed
  /** Rows of the health record: of the running market, or of the recorded session on the screen. */
  let old = /** @type {any} */ ({});
  const record = () => { if (S.meta?.live) return L.health?.rows?.length ? { ...L.health, alerts: L.alerts } : null; const id = S.meta?.live_session; if (!id) return null; if (old[id] === undefined) { old[id] = null; QL.api(`live/file/${id}/alerts.json`).then(r => { old[id] = r?.health ? { ...r.health, alerts: r.alerts || [] } : null; touch("live1"); }); } return old[id]; };
  P.fhLanes = QL.lanes({
    title: "Health of the feed through time", deps: ["live1", "meta"], ...free, note: "One value per second, clock of this computer. Click: the market at that moment, while it is in memory.", why: () => S.meta?.live ? "The first seconds are being measured" : S.meta?.live_session ? "This recording was made before health was recorded" : "Needs a live feed or a recorded live session",
    view: () => { const h = record(); if (!h?.rows?.length) return [0, 1]; const n = h.rows.length, z = h.rows[n - 1][0] * SEC - S.meta.t0; return [Math.max(h.rows[0][0] * SEC - S.meta.t0, z - 1800 * SEC), z]; }, at: () => S.meta.live && S.playing ? NaN : S.t,
    lanes() {
      const h = record(); if (!h?.rows?.length || h.rows.length < 3) return null; const c = Object.fromEntries(h.columns.map((k, i) => [k, i])), R = h.rows, t = Float64Array.from(R, r => r[0] * SEC - S.meta.t0), v = k => Float64Array.from(R, r => r[c[k]] ?? NaN), ln = (name, k, color, fmt, limit) => ({ name, line: { t, v: v(k), color, zero: true }, fmt, limit, now: fmt(R[R.length - 1][c[k]]) }), f1 = x => x == null ? "n/a" : `${num(x, x < 10 ? 2 : 0)} ms`;
      const blocks = (bad, text, tn) => { const out = []; R.forEach((r, i) => { if (!bad(r)) return; const z = out[out.length - 1]; if (z && t[i] - z.u < 1.6 * SEC) z.u = t[i]; else out.push({ t: t[i] - SEC, u: t[i], tone: tn, text, tip: `<b>${text}</b>` }); }); return out; }, ticks = (k, text, tn) => R.flatMap((r, i) => r[c[k]] > 0 ? [{ t: t[i], tone: tn, w: 2.5, tip: `<b>${num(r[c[k]], 0)}</b><span>${text}</span>` }] : []);
      return [ln("Messages /s", "messages", "bid", x => num(x, 0)), ln("Newest message", "age_ms", "ink2", f1), ln("Extra delay", "delay_ms", "s4", f1), ln("Receipt to done", "process_ms", "model", f1), { name: "Sequence gap", h: 0.55, items: ticks("gaps", "messages missing", "bad") }, { name: "Book again", h: 0.55, items: ticks("resyncs", "book thrown away and taken again", "warn") }, { name: "Connection", h: 0.6, items: [...blocks(r => !r[c.connected], "DISCONNECTED", "bad"), ...ticks("reconnects", "connected again", "ok")] }, { name: "Stale, no book", h: 0.6, items: [...blocks(r => r[c.stale], "STALE", "bad"), ...blocks(r => r[c.connected] && !r[c.synced], "NO BOOK", "warn")] }, { name: "Alerts", h: 0.6, items: (h.alerts || []).map(a => ({ t: a.at - S.meta.t0, u: a.until ? Math.max(a.until, a.at + SEC) - S.meta.t0 : t[t.length - 1], tone: a.severity === "CRITICAL" ? "bad" : "warn", tip: `<b>${esc(a.title)}</b><span>${esc(a.cause)}</span>` })) }];
    },
  });
  P.alerts = {
    title: "Alerts", deps: ["live1", "meta", "health"], ...free, note: () => { const n = (record()?.alerts || L.alerts).filter(a => !a.until).length; return n ? `${n} open` : "Conditions that need a person. One line per episode."; },
    draw(b) {
      const A = S.meta?.live ? L.alerts : record()?.alerts || []; if (!S.meta?.live && !S.meta?.live_session) return need(b);
      const v = (x, u) => x == null ? "" : `${Math.abs(x) >= 100 ? num(x, 0) : num(x, 2)}${u ? " " + u : ""}`;
      b.innerHTML = A.length ? QL.htable([["Time", a => wall(a.at), "l"], ["Severity", a => a.severity, a => a.severity === "CRITICAL" ? "bad l" : "warn l"], ["Alert", a => a.title + (a.times > 1 ? `, ${a.times} times` : ""), "l"], ["Value", a => v(a.value, a.unit)], ["Threshold", a => v(a.threshold, a.unit)], ["Cause", a => a.cause, "l"], ["Action taken", a => a.action, "l"], ["State", a => a.until ? `over after ${span(a.until - a.at)}` : "OPEN", a => a.until ? "l na" : "l warn"]], A) : `<p class="empty">No alert since this market was opened. Watched: connection, stale data, sequence, audits, delay, processing, spread, volatility, inventory, paper loss, halts, queue, fill model.</p>`;
    },
  };

  // -------------------------------------------------------- paper accounts
  const money = v => S.meta.instrument.currency === "USDT" ? `${num(v, 2, true)} USDT` : usd(v);
  const none = b => { b.innerHTML = `<p class="empty">${S.meta?.live ? "No paper account on this market. Start one on the Paper Desk." : "Paper accounts exist on live data. PAPER in the header opens them."}</p>`; };
  P.acTable = {
    title: "Paper accounts", deps: ["live", "live1"], note: () => "Virtual money. The start capital is a round number, not a claim: limits, not capital, bound the risk.",
    mount(b, api) { b.onclick = e => { const t = e.target.closest("[data-c]"); if (t) L.show(t.dataset.c); }; void api; },
    draw(b) {
      const A = accounts().filter(([, a]) => a.status !== "WATCHING"); if (!A.length) return none(b); const cap = k => L.about[k]?.capital ?? 1e5;
      const R = /** @type {any[]} */ ([["State", (k, a) => a.status, (k, a) => ({ RUNNING: "ok", HALTED: "bad" })[a.status] || ""], ["Start capital", k => money(cap(k)).replace("+", "")], ["Balance", (k, a) => money(cap(k) + a.realized + a.fees + a.impact).replace("+", "")], ["Equity", (k, a) => money(cap(k) + a.net).replace("+", "")], ["Realized", (k, a) => money(a.realized), "s"], ["Unrealized", (k, a) => money(a.unrealized), "s"], ["Fees", (k, a) => money(a.fees), "s"], ["Impact, MODELED", (k, a) => money(a.impact), "s"], ["Net P&L", (k, a) => money(a.net), "s"], ["Drawdown", (k, a) => money(-a.drawdown)], ["Inventory", (k, a) => q.size(a.position)], ["Exposure", (k, a) => money(a.exposure).replace("+", "")], ["Open orders", (k, a) => num(a.open, 0)], ["Orders", (k, a) => num(a.orders, 0)], ["Fills", (k, a) => num(a.fills, 0)], ["Highest limit in use", (k, a) => { const m = limits(a, L.about[k]?.pace).filter(x => x[1] != null).sort((x, y) => y[1] - x[1])[0]; return m ? `${pct(m[1], 0)}, ${m[0].toLowerCase()}` : "n/a"; }], ["Settings", k => L.about[k]?.settings || "", "l"]]);
      b.innerHTML = `<table class="t"><thead><tr><th class="l">Account</th>${A.map(([k]) => `<th data-c="${k}" class="${k === L.account ? "sorted" : ""}">${QL.name(k)}</th>`).join("")}</tr></thead><tbody>${R.map(([n, f, c]) => `<tr><td class="l">${n}</td>${A.map(([k, a]) => { const v = f(k, a), z = typeof c === "function" ? c(k, a) : c === "s" ? String(v).startsWith(QL.MINUS) ? "dn" : String(v).startsWith("+") ? "up" : "" : ""; return `<td class="${z}${n === "Settings" ? " wrap" : ""}">${esc(v)}</td>`; }).join("")}</tr>`).join("")}</tbody></table>`;
    },
  };
  P.acEquity = {
    title: "Net P&L of all accounts", deps: ["live1"], note: "One value per second since this page was opened.", why: () => "No paper account has traded yet",
    chart: () => { const H = L.hist, k = accounts().filter(([, a]) => a.status !== "WATCHING").map(x => x[0]); if (H.length < 3 || !k.length) return null; return { x: { kind: "time", min: H[0].t, max: H[H.length - 1].t }, y: { label: S.meta.instrument.currency, zero: true }, marks: [...k.map(n => ({ type: "line", name: QL.name(n), x: H.map(h => h.t), y: H.map(h => h.net[n] ?? NaN), color: QL.stratColor(n), w: 1.6, end: QL.name(n) })), { type: "hline", y: 0, color: C.line2, free: true }] }; },
  };
  P.acParts = {
    title: "Where the P&L comes from", deps: ["live1", "exp"], note: () => `${QL.name(L.account) || "No account"}: the parts add up to the net P&L.`, why: () => "No fills yet",
    chart: () => { const p = L.run?.parts; if (!p || L.run.account !== L.account || !D.exp?.nF) return null; const k = [["Spread", "spread_capture"], ["Adverse sel.", "adverse_selection"], ["Inventory", "inventory"], ["Slippage", "slippage"], ["Impact", "impact"], ["Fees", "fees"], ["Net", "net"]].reverse(); return { x: { kind: "num", zero: true, fmt: v => usd(v, Math.abs(v) < 10 ? 2 : 0) }, y: { cats: k.map(x => x[0]), min: -0.5, max: 6.5 }, fixed: true, marks: [{ type: "rows", v: k.map(x => p[x[1]]), color: i => p[k[i][1]] >= 0 ? C.pos : C.neg, tag: i => usd(p[k[i][1]]), tip: i => `<b>${usd(p[k[i][1]], 4)}</b> ${k[i][0]}` }] }; },
  };

  // ------------------------------------------------------------------ risk
  P.rkMonitor = {
    title: "Limits", deps: ["live", "live1"], note: "What is used of every limit, for every account. Marks at 80% and at the limit. At the limit the engine itself refuses or stops, not this screen.",
    draw(b) {
      const A = accounts().filter(([, a]) => a.status !== "WATCHING" && a.limits); if (!A.length) return none(b); const T = A.map(([k, a]) => limits(a, L.about[k]?.pace));
      b.innerHTML = `<table class="t rows risk${A.length > 2 ? " many" : ""}"><thead><tr><th class="l">Limit</th>${A.map(([k, a]) => `<th class="l" colspan="2">${QL.name(k)}, ${a.status.toLowerCase()}</th>`).join("")}<th class="l">What happens at the limit</th></tr></thead><tbody>${T[0].map((x, i) => `<tr><td class="l">${x[0]}</td>${T.map(t => `<td class="bar1">${barOf(t[i][1])}</td><td class="${t[i][1] >= 1 ? "bad" : t[i][1] >= 0.8 ? "warn" : ""}">${t[i][1] == null ? "" : pct(t[i][1], 0) + "&ensp;"}${esc(t[i][2])}</td>`).join("")}<td class="l wrap">${["Quotes shrink; none that would exceed it is sent", "No order that would exceed it is sent", "No further order is sent", "HALTED: orders cancelled, position closed", "Orders of that second are held back", "Reported only"][i]}</td></tr>`).join("")}</tbody></table>`;
    },
  };
  P.rkRates = {
    title: "Order and message rate", deps: ["live1"], draw(b) { const A = accounts().filter(([k, a]) => a.status !== "WATCHING" && L.about[k]?.pace); if (!A.length) return none(b); b.innerHTML = QL.htable([["Account", x => QL.name(x[0]), "l"], ["Orders /s, now", x => num(L.about[x[0]].pace.orders_1s, 1)], ["one minute", x => num(L.about[x[0]].pace.orders_60s, 2)], ["Messages /s, now", x => num(L.about[x[0]].pace.messages_1s, 1)], ["one minute", x => num(L.about[x[0]].pace.messages_60s, 2)], ["Busiest second", x => num(L.about[x[0]].pace.busiest_s, 0)], ["Limit", x => num(x[1].limits.msgs_s, 0)], ["Held back", x => num(x[1].held_back, 0)]], A) + `<p class="fine">Messages are simulated orders and cancels. None of them leaves this computer.</p>`; },
  };
  P.rkInventory = { title: "Inventory against its limit", deps: ["view", "exp", "live1"], need: "exp", chart: () => { const r = D.exp, lim = r.card.config.risk.max_pos / r.ins.qty_scale, [a, z] = q.view(), t = [a], v = [r.position(a)]; for (let f = r.fills(a); f < r.nF && r.f_t[f] <= z; f++) { t.push(r.f_t[f]); v.push(r.f_pos[f] / r.ins.qty_scale); } t.push(z); v.push(v[v.length - 1]); return { x: { kind: "time" }, y: { label: q.unit + "s", zero: true }, marks: [{ type: "area", step: true, x: t, y: v, color: C.ours }, { type: "line", step: true, name: "Position", x: t, y: v, color: C.ours }, ...(lim ? [{ type: "hline", y: lim, color: C.neg, tag: "limit" }, { type: "hline", y: -lim, color: C.neg, tag: "limit" }] : [])] }; } };

  // ------------------------------------------------------------ paper desk
  P.pdFacts = {
    title: "Configured, observed, modeled", deps: ["live", "live1", "exp"], note: "What was set, what is measured on this market, and what is only a model.",
    draw(b) {
      const a = L.accounts[L.account], e = L.about[L.account], c = D.exp?.card.config, u = L.quality; if (!a || !e) return none(b); const l = a.limits || {}, f = u?.latency?.feed, rtt = u?.clock?.rtt_ms, w = L.why, cur = QL.cur(), T = (v, k) => v === "" || v == null ? "" : `${esc(v)} <i class="tag ${k}">${{ actual: "MEASURED", scenario: "MODELED", assumed: "ESTIMATED" }[k]}</i>`, fill = L.model?.metrics?.fill;
      const R = [["Strategy", QL.name(L.account), a.status === "WATCHING" ? "decides only" : a.status.toLowerCase(), e.settings || ""], ["Delay to the exchange", `${num(e.latency_ms, 1)} ms`, rtt ? T(`round trip ${num(rtt, 0)} ms`, "actual") : f ? T("feed delay below", "actual") : "", T("fixed delay per step", "scenario")], ["Queue", e.queue, S.meta.level === "L3" ? "every order visible" : "sizes per price", T(e.queue_kind === "ORDER-LEVEL" ? "place from the real queue" : "place", e.queue_kind === "ORDER-LEVEL" ? "scenario" : "assumed")], ["Fees", e.fees, money(a.fees), T(c ? QL.feeText(c.fees) : "", "scenario")], ["Order size", `${money(e.quote_notional).replace("+", "")}`, a.quote ? `${q.size(a.quote.bid_qty)} bid, ${q.size(a.quote.ask_qty)} ask` : "no quote", ""], ["Quoted spread", "", a.quote?.ask ? `${num(a.quote.ask - a.quote.bid, 0)} ticks, market ${num(cur.spread, 0)}` : `market ${num(cur.spread, 0)} ticks`, w ? T(`half spread ${num(w.half_bid, 1)} ticks`, "scenario") : ""], ["Signal", c?.strategy && L.account === "signal" ? `${Object.values(c.strategy.weights || {}).filter(Boolean).length} weights` : "", "", w ? T(`${num(w.signal, 2, true)} ticks`, "scenario") : ""], ["Largest inventory", q.size(l.inventory), q.size(Math.abs(a.position)), ""], ["Largest notional", money(l.notional).replace("+", ""), money(a.exposure).replace("+", ""), ""], ["Fill within 10 s", "", fill?.enough ? `${pct(fill.observed, 0)} of test orders` : S.meta.level === "L2" ? "not observable" : "after four minutes", a.resting[0] ? T(`${pct(a.resting[0].p_fill, 0)} for the first order`, "assumed") : fill?.enough ? T(`${pct(fill.predicted, 0)} on average`, "assumed") : ""]];
      b.innerHTML = `<table class="t"><thead><tr><th class="l"></th><th class="l">CONFIGURED</th><th class="l">OBSERVED</th><th class="l">MODELED</th></tr></thead><tbody>${R.map(r => `<tr><td class="l">${r[0]}</td><td class="l">${esc(r[1])}</td><td class="l">${String(r[2]).includes("<i") ? r[2] : esc(r[2])}</td><td class="l">${String(r[3]).includes("<i") ? r[3] : esc(r[3])}</td></tr>`).join("")}</tbody></table>`;
    },
  };

  // ------------------------------------------------------------ deployment
  const chain = () => L.about[L.account]?.deployment;
  P.dpChain = {
    title: "From research to paper", deps: ["live1", "exp"], note: () => chain() ? "The paper account runs the configuration which the study froze before its locked test." : "",
    draw(b) {
      const d = chain(), e = L.about[L.account], a = L.accounts[L.account]; if (!S.meta?.live || !a) return none(b); if (!d) { b.innerHTML = `<p class="pban">NOT A VALIDATED CONFIGURATION</p><p class="fine">${esc(e?.settings || "")}. Such an account observes the market; it says nothing about a research result.</p>`; return; }
      const f = L.model?.metrics, ok = d.differences.every(x => x.why), x = [["Research", d.study, [["Session", new Date(d.window[0] / 1e6).toISOString().slice(0, 10)], ["Data", d.dataset.sha], ["Engine", d.research_engine]]], ["Validated config", d.research_hash, [["Experiment", d.experiment], ["Role", d.role], ["Frozen", d.created.slice(0, 10)]]], ["Paper deployment", d.paper_hash, [["Account", QL.name(L.account)], ["Changed", `${d.differences.length} values, ${ok ? "all allowed" : "NOT allowed"}`], ["Engine", `${d.engine}${d.engine_proven ? ", proven equal" : ""}`]]], ["Live observation", `${num((S.meta.t1 - S.meta.t0 - e.start) / 6e10, 1)} min`, [["Paper orders", num(a.orders, 0)], ["Fills", num(a.fills, 0)], ["State", a.status]]], ["Model validation", f?.fill?.enough ? `fill ${num(100 * f.fill.bias, 1, true)} pt` : "pending", [["Window", "last 10 min"], ["Volatility", f?.volatility?.enough ? `${num(100 * (f.volatility.predicted / f.volatility.observed - 1), 0, true)}%` : "n/a"]]]];
      b.innerHTML = `<div class="prov five">${x.map(([k, v, r]) => `<div><h5>${k}</h5><b>${esc(v)}</b><dl>${r.map(([p, z]) => `<div><dt>${esc(p)}</dt><dd>${esc(z)}</dd></div>`).join("")}</dl></div>`).join("")}</div>`;
    },
  };
  P.dpDiff = {
    title: "What is different, and why", deps: ["live1"], note: "Every value of the paper configuration that is not the one of the study. A strategy parameter that differs would have stopped the start.",
    draw(b) { const d = chain(); if (!d) return none(b); const f = v => v == null ? "not set" : Array.isArray(v) ? `${v.length} values` : typeof v === "number" ? short(v) : String(v); b.innerHTML = QL.htable([["Value", x => x.path, "l"], ["Research", x => f(x.research)], ["Paper", x => f(x.paper)], ["Why it may differ", x => x.why || "NOT ALLOWED", x => x.why ? "l" : "l bad"]], d.differences) + `<p class="fine">All other values, ${num(Object.keys(flat(d.research_config)).length - d.differences.length, 0)} of them, are identical.</p>`; },
  };
  const flat = (o, p = "") => Object.entries(o).reduce((a, [k, v]) => v && typeof v === "object" && !Array.isArray(v) ? { ...a, ...flat(v, p + k + ".") } : { ...a, [p + k]: v }, {});
  P.dpExpect = {
    title: "Research expectation and live observation", deps: ["live1", "exp"], note: "Expected: locked test of the study. Observed: this paper account. Different size, delay or fees change the money, so compare the values per fill first.",
    draw(b) {
      const d = chain(), r = QL.card(S.exp)?.results, a = L.accounts[L.account]; if (!d || !a) return none(b); const x = d.expected.results, h = d.expected.hours, now = Math.max(1 / 3600, (S.meta.t1 - S.meta.t0 - L.about[L.account].start) / 3.6e12), few = a.fills < 30;
      const R = [["Value of a passive fill after 1 s, ticks", x.adverse_selection_ticks, r?.adverse_selection_ticks, v => num(v, 1, true)], ["Half spread earned, ticks", x.half_spread_captured_ticks, r?.half_spread_captured_ticks, v => num(v, 1, true)], ["Orders that were filled", x.fill_rate, r?.fill_rate, v => pct(v, 2)], ["Fills per hour", x.fills / h, a.fills / now, v => num(v, 0)], ["Orders per hour", x.quotes / h, a.orders / now, v => num(v, 0)], ["Queue ahead at entry, filled orders", x.queue_ahead_filled, r?.queue_ahead_filled, v => q.size(v)], ["Median time to a fill", x.time_to_fill_median_s, r?.time_to_fill_median_s, v => span(v * SEC)], ["Net P&L per hour", x.pnl_net / h, a.net / now, v => usd(v)], ["Order delay, ms", d.expected.latency_ms, L.about[L.account].latency_ms, v => num(v, 1)]];
      b.innerHTML = (few ? `<p class="fine warn">${num(a.fills, 0)} fills so far. Below 30 fills an average describes single trades.</p>` : "") + QL.htable([["Quantity", y => y[0], "l"], ["Research expectation", y => y[1] == null ? "n/a" : y[3](y[1])], ["Live observation", y => y[2] == null ? "n/a" : y[3](y[2])], ["Difference", y => y[1] == null || y[2] == null ? "" : y[3](y[2] - y[1])]], R) + `<p class="fine">${esc(d.note)}</p>`;
    },
  };

  // ---------------------------------------------------------------- safety
  P.safety = {
    title: "Can this program send a real order?", deps: ["meta"], ...free, note: "Result of a search through the complete source code, repeated with every test run.",
    draw(b) {
      const s = D.index?.safety; if (!s) { b.innerHTML = `<p class="empty">Not checked yet: <code>python -m quantlob safety</code></p>`; return; }
      b.innerHTML = `<p class="pban ${s.impossible && !s.gateway.length ? "good" : "bad"}">${esc(s.verdict)}</p><p class="fine">${esc(s.explanation)}</p>` + kv([["Files searched", `${num(s.files, 0)}, ${num(s.lines, 0)} lines`], ["Findings", num(s.bad.length, 0)], ["Files that name the forbidden words themselves", (s.words_not_searched || []).join(", ") || "n/a"], ["Order gateway", s.gateway.length ? s.gateway.join(", ") : "ABSENT"], ["Network calls in the program", num(s.calls.length, 0)], ["Environment variables it reads", s.environment.join(", ")]]) +
        `<h4>Market data interface, everything an exchange adapter can do</h4><p class="mono">${s.market_data_api.join(", ")}</p><h4>Paper execution, inside the simulator</h4><p class="mono">${s.paper_api.join(", ")}</p><h4>What this page can ask of the local server</h4><p class="mono">${[...s.page_requests.live, ...s.page_requests.recordings].join(", ")}</p>`;
    },
  };
  P.safetyUrls = { title: "Every address in the source code", deps: ["meta"], ...free, draw(b) { const s = D.index?.safety; if (!s) { b.innerHTML = ""; return; } b.innerHTML = QL.htable([["Address", x => x[0], "l"], ["Kind", x => x[1].kind, "l"], ["What for", x => x[1].what, "l"], ["Places", x => num(x[1].at.length, 0)]], Object.entries(s.addresses)); } };
  P.glossary = {
    title: "What the labels mean", deps: [], ...free, note: "The same words mean the same thing on every screen.",
    draw(b) { b.innerHTML = QL.htable([["Label", x => x[0], x => `l ${x[2] || ""}`], ["Meaning", x => x[1], "l wrap"]], QL.WORDS); },
  };
})();
