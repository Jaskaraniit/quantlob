// @ts-check
"use strict";
// What state is the market in, what state is the strategy in, and what happened when. Everything here is worked out from the same
// one-second series, the same events and the same orders that the other screens show, in replay and live alike. Nothing looks ahead:
// a value at the clock only uses seconds that were complete before it.

(() => {
  const { S, D, num, pct, span, sum, sorted, quantile, sign } = QL;
  const q = QL.q, SEC = 1e9;

  // ---------------------------------------------------------- market state
  const LOOK = 1800, NEED = 120, HIGH = 0.9, LOW = 0.1;   // seconds of past, seconds needed at least, ranks that count as unusual
  const PRESS = 1 / 3;                                    // imbalance at which one side is twice as large as the other
  /** Mean of the last `w` complete seconds up to index i. */
  const avg = (a, i, w) => { let s = 0, n = 0; for (let j = Math.max(0, i - w + 1); j <= i; j++) if (isFinite(a[j])) { s += a[j]; n++; } return n ? s / n : NaN; };
  /** Share of the past half hour that was below v; equal values count half. null while there is too little past. */
  const rank = (a, i, v, first = 0) => { let lo = 0, eq = 0, n = 0; for (let j = Math.max(first, i - LOOK); j < i; j++) { const x = a[j]; if (!isFinite(x)) continue; n++; if (x < v) lo++; else if (x === v) eq++; } return n >= NEED && isFinite(v) ? (lo + eq / 2) / n : null; };
  const memo = (k, f) => { const c = D.session.memo ||= {}; return c[k] ||= f(); };
  const depth = () => memo("ms_depth", () => D.session.bq5.map((v, i) => v + D.session.aq5[i]));
  const absOfi = () => memo("ms_aofi", () => D.session.ofi.map(Math.abs));
  /** Volatility and direction of the five minutes before second i, defined as in the regime study. */
  QL.fiveMinutes = i => {
    const m = D.session.mid, a = Math.max(0, i - 299); if (i - a < 30) return null;
    let s = 0, s2 = 0, n = 0; for (let j = a + 1; j <= i; j++) { const d = m[j] - m[j - 1]; if (isFinite(d)) { s += d; s2 += d * d; n++; } }
    let net = 0, way = 0; for (let j = a + 10; j <= i; j += 10) { const d = m[j] - m[j - 10]; if (isFinite(d)) { net += d; way += Math.abs(d); } }
    return { vol: Math.sqrt(Math.max(0, s2 / n - (s / n) ** 2)), trend: way > 0 ? Math.abs(net) / way : 0 };
  };
  const pctl = r => r == null ? "" : `higher than ${pct(r, 0)} of the last 30 min`;
  /** Every dimension of the market state at second i, with the rule that decided. */
  QL.marketState = i => {
    const s = D.session, first = s.first || 0, learn = "less than two minutes of past", out = /** @type {any[]} */ ([]);
    const add = (key, label, state, tone, value, why) => out.push({ key, label, state, tone, value, why });
    const by = (key, label, a, w, words, tones, text) => { const v = avg(a, i, w), r = rank(a, i, v, first); add(key, label, r == null ? "LEARNING" : r >= HIGH ? words[2] : r <= LOW ? words[0] : words[1], r == null ? "na" : r >= HIGH ? tones[2] : r <= LOW ? tones[0] : "", text(v), r == null ? learn : `${pctl(r)}; ${words[2]} from ${HIGH * 100}%, ${words[0]} to ${LOW * 100}%`); return r; };
    by("liquidity", "Liquidity", depth(), 10, ["THIN", "NORMAL", "DEEP"], ["warn", "", "ok"], v => `${q.size(v)} in 5 levels`);
    by("volatility", "Volatility", s.vol, 10, ["CALM", "NORMAL", "HIGH"], ["", "", "warn"], v => `${num(v, 2)} ticks/\u221as`);
    by("spread", "Spread", s.spread, 10, ["TIGHT", "NORMAL", "WIDE"], ["ok", "", "warn"], v => `${num(v, 1)} ticks`);
    const o = avg(s.ofi, i, 3), ro = rank(absOfi(), i, Math.abs(o), first);
    add("flow", "Order flow", ro == null ? "LEARNING" : ro < 0.75 ? "BALANCED" : o > 0 ? "BUYING" : "SELLING", ro == null ? "na" : ro < 0.75 ? "" : o > 0 ? "bidtx" : "asktx", `OFI ${num(o, 2, true)}`, ro == null ? learn : `size of the imbalance ${pctl(ro)}; a side is named from 75%`);
    const b = avg(s.imb1, i, 5); add("queue", "Queue", !isFinite(b) ? "LEARNING" : b > PRESS ? "BID HEAVY" : b < -PRESS ? "ASK HEAVY" : "EVEN", b > PRESS ? "bidtx" : b < -PRESS ? "asktx" : "", `imbalance ${num(b, 2, true)}`, "size at the best prices, 5 s average; a side is heavy when it is twice the other (\u00b10.33)");
    const w = 30, buy = sum([...s.buy.slice(Math.max(0, i - w + 1), i + 1)]), sell = sum([...s.sell.slice(Math.max(0, i - w + 1), i + 1)]), t = buy + sell > 0 ? (buy - sell) / (buy + sell) : null;
    add("trades", "Trades", t == null ? "NO TRADES" : t > PRESS ? "BUYERS" : t < -PRESS ? "SELLERS" : "TWO-SIDED", t == null ? "na" : t > PRESS ? "bidtx" : t < -PRESS ? "asktx" : "", t == null ? "none in 30 s" : `${num(t, 2, true)} of ${q.size(buy + sell)}`, "aggressive volume of the last 30 s; one side is named when it is twice the other (\u00b10.33)");
    const f = QL.fiveMinutes(i), thr = s.regime_thresholds?.vol != null ? s.regime_thresholds : D.doc?.regime_thresholds;
    if (!f || !thr) add("regime", "Regime", f ? "NO REFERENCE" : "LEARNING", "na", f ? `${num(f.vol, 2)} ticks/\u221as, path ${num(f.trend, 2)}` : "", f ? "no study of this market gives thresholds" : "needs five minutes of past");
    else { const v = f.vol > thr.vol, d = f.trend > thr.trend; add("regime", "Regime", `${v ? "HIGH VOL" : "LOW VOL"}, ${d ? "TREND" : "REVERT"}`, v ? "warn" : "", `${num(f.vol, 2)} t/\u221as, path ${num(f.trend, 2)}`, `last 5 min against the training-window medians: volatility ${num(thr.vol, 2)}, straightness of the path ${num(thr.trend, 2)}`); }
    out.push(QL.bookHealth(i));
    return out;
  };
  /** Can the book be trusted at this moment? */
  QL.bookHealth = i => {
    const h = (state, tone, value, why) => ({ key: "book", label: "Book", state, tone, value, why }), L = QL.live, live = S.meta?.live;
    if (live && !L.good()) { const [tone, text] = L.state(); return h(text === "BOOK NOT READY" || text === "BOOK RESYNC REQUIRED" ? "RESYNC" : "NO DATA", tone, text.toLowerCase(), L.row?.reason || "no strategy acts on an uncertain book"); }
    if (!q.hasEvents(S.t) || !D.market) { const sp = D.session.spread[i]; return h(sp > 0 ? "VALID" : sp === 0 ? "LOCKED" : "CROSSED", sp > 0 ? "ok" : "bad", "1 s series", "best bid below best ask; the messages of this moment are not loaded"); }
    const c = D.market.main, bid = c.best(0), ask = c.best(1), t = S.k > 0 ? D.market.ev.t[S.k - 1] : NaN, age = S.t - t, n = [0, 1].map(s => c.depth(s, 10).length);
    if (!isFinite(bid) || !isFinite(ask)) return h("ONE SIDE", "bad", "no best price", "one side of the book is empty");
    if (bid >= ask) return h(bid === ask ? "LOCKED" : "CROSSED", "bad", `${num(ask - bid, 0)} ticks`, "the best bid is not below the best ask");
    return h("HEALTHY", "ok", age < 1e6 && live ? "new message just now" : `last message ${span(age)} ago`, `bid below ask, ${n[0]} and ${n[1]} price levels in sight${live ? `, synchronized, ${QL.live.quality ? QL.live.quality.gaps + QL.live.quality.trade_gaps : 0} gaps` : ""}`);
  };
  /** State of every dimension on a time grid, for the lanes. */
  QL.stateLanes = (a, b) => {
    const n = D.session.n, i0 = Math.max(0, Math.floor(a / SEC)), i1 = Math.min(n - 1, Math.floor(b / SEC)), step = Math.max(1, Math.ceil((i1 - i0) / 240)), lanes = new Map();
    for (let i = i0; i <= i1; i += step) for (const x of QL.marketState(i)) { if (x.key === "book") continue; let l = lanes.get(x.key); if (!l) lanes.set(x.key, l = { name: x.label, items: [] }); const z = l.items[l.items.length - 1], t = (i + 1) * SEC; if (z && z.state === x.state) z.u = t + step * SEC; else { if (z) z.u = t; l.items.push({ t, u: t + step * SEC, state: x.state, tone: x.tone, value: x.value, why: x.why }); } }
    return [...lanes.values()];
  };

  // ------------------------------------------------------------ anomalies
  // Fixed, plain rules against the recent past of the same market. They describe; no strategy reads them and nothing was fitted.
  const RULES = QL.ANOMALY = {
    withdrawal: ["Liquidity withdrawal", "size in five levels below 40% of its median of five minutes"],
    widening: ["Spread widening", "spread at least 3 times and 2 ticks above its median of five minutes"],
    flow: ["Order-flow shock", "OFI beyond 8 robust standard deviations of ten minutes"],
    burst: ["Trade burst", "trades in one second far above the ten-minute rate (mean + 6 deviations, at least 8)"],
    cancels: ["Cancellation burst", "cancels in one second above mean + 6 deviations of ten minutes, at least 20"],
    imbalance: ["Imbalance shock", "imbalance of five levels moves by more than 0.8 within a second"],
    regime: ["Volatility transition", "volatility crosses twice its ten-minute median"],
  };
  /** Episodes between two seconds. Seconds that follow each other within ten seconds are one episode with its worst value. */
  QL.anomalies = (i0, i1) => {
    const s = D.session, n = s.n, first = s.first || 0; i0 = Math.max(first + NEED, i0); i1 = Math.min(n - 1, i1);
    if (i1 <= i0) return [];
    const open = /** @type {Record<string, any>} */ ({}), out = /** @type {any[]} */ ([]), dp = depth(), cache = new Map();
    const med = (k, a, i, w, f = x => x) => { const id = k + Math.floor(i / 20); let v = cache.get(id); if (v == null) { const j = Math.floor(i / 20) * 20; v = quantile(sorted([...a.slice(Math.max(first, j - w), j)].filter(isFinite).map(f)), 0.5); cache.set(id, v); } return v; };
    const stat = (k, a, i) => { const id = "s" + k + Math.floor(i / 20); let v = cache.get(id); if (!v) { const j = Math.floor(i / 20) * 20, x = [...a.slice(Math.max(first, j - 600), j)].filter(isFinite), m = QL.mean(x); cache.set(id, v = [m, QL.sd(x)]); } return v; };
    const hit = (key, i, value, limit, text, worse) => { const z = open[key]; if (z && i - z.last <= 10) { z.last = i; if (worse > z.worse) Object.assign(z, { value, limit, text, worse }); return; } out.push(open[key] = { key, i, last: i, t: (i + 1) * SEC, value, limit, text, worse }); };
    const trades = memo("ms_tr", () => s.n_buy.map((v, i) => v + s.n_sell[i]));
    for (let i = i0; i <= i1; i++) {
      const d0 = med("d", dp, i, 300), sp0 = med("p", s.spread, i, 300), o0 = 1.4826 * med("o", s.ofi, i, 600, Math.abs), v0 = med("v", s.vol, i, 600);
      if (dp[i] < 0.4 * d0) hit("withdrawal", i, dp[i], 0.4 * d0, `${q.size(dp[i])} left, usual ${q.size(d0)}`, d0 / dp[i]);
      if (s.spread[i] >= Math.max(3 * sp0, sp0 + 2)) hit("widening", i, s.spread[i], Math.max(3 * sp0, sp0 + 2), `${num(s.spread[i], 1)} ticks, usual ${num(sp0, 1)}`, s.spread[i]);
      if (o0 > 0 && Math.abs(s.ofi[i]) > 8 * o0) hit("flow", i, s.ofi[i], 8 * o0, `OFI ${num(s.ofi[i], 2, true)}, usual size ${num(o0, 2)}`, Math.abs(s.ofi[i]));
      const [tm, ts] = stat("t", trades, i), [cm, cs] = stat("c", s.n_cancel, i);
      if (trades[i] >= Math.max(8, tm + 6 * ts)) hit("burst", i, trades[i], Math.max(8, tm + 6 * ts), `${num(trades[i], 0)} trades in a second, usual ${num(tm, 1)}`, trades[i]);
      if (s.n_cancel[i] >= Math.max(20, cm + 6 * cs)) hit("cancels", i, s.n_cancel[i], Math.max(20, cm + 6 * cs), `${num(s.n_cancel[i], 0)} cancels in a second, usual ${num(cm, 0)}`, s.n_cancel[i]);
      const j = s.imb5[i] - s.imb5[i - 1]; if (Math.abs(j) > 0.8) hit("imbalance", i, j, 0.8, `${num(s.imb5[i - 1], 2, true)} to ${num(s.imb5[i], 2, true)}`, Math.abs(j));
      if (s.vol[i] > 2 * v0 && s.vol[i - 1] <= 2 * v0) hit("regime", i, s.vol[i], 2 * v0, `${num(s.vol[i], 2)} ticks/\u221as, usual ${num(v0, 2)}`, s.vol[i]);
    }
    return out.map(x => ({ ...x, name: RULES[x.key][0], rule: RULES[x.key][1] }));
  };

  // -------------------------------------------------------- strategy state
  QL.STATES = {
    IDLE: ["na", "No order is out and none is on its way"], SIGNAL: ["", "A quote is decided, no order is sent"], QUOTING: ["", "An order is on its way to the exchange"], WAITING: ["", "Our order rests behind the best price: no trade reaches it yet"],
    QUEUE: ["bidtx", "Our order stands in the queue at the best price"], "PARTIAL FILL": ["ourtx", "A part of an order is filled, the rest waits"], FILLED: ["ourtx", "An order was filled completely within the last second"], EXITING: ["warn", "Quoting has ended, the position is closed"], HALTED: ["bad", "A paper limit was reached; it needs a new start"],
  };
  const side = (r, i) => r.o_side[i] > 0 ? "buy" : "sell";
  /** Transitions of the strategy between two moments: [{t, state, from, why, order}]. Built from its orders, fills and commands and
   *  from the best prices of the event stream. */
  function machine(r, a, b, path) {
    const orders = /** @type {any[]} */ ([]), at = /** @type {any[]} */ ([]), end = r.card.config?.t_end != null && !S.meta.live ? r.card.config.t_end - S.meta.t0 : Infinity;
    for (let i = 0; i < r.nO; i++) { const e = isNaN(r.o_end[i]) || !r.o_end[i] ? Infinity : r.o_end[i]; if (e < a - 2 * SEC || r.o_decide[i] > b) continue; orders.push(i); at.push([r.o_decide[i], 0, i]); if (r.o_status[i] === 3) at.push([r.o_arrive[i], 5, i]); else { if (isFinite(r.o_arrive[i])) at.push([r.o_arrive[i], 1, i]); if (e < Infinity) at.push([e, 2, i]); } }
    for (let f = r.fills(a - 2 * SEC); f < r.nF && r.f_t[f] <= b; f++) { at.push([r.f_t[f], 3, f]); at.push([r.f_t[f] + SEC, 4, f]); }
    for (const c of S.meta.live ? QL.live.run?.controls || [] : []) if (c.at <= b) at.push([c.at, 6, c.op]);
    if (end < b) at.push([end, 7, 0]);
    for (let j = 1; j < path.t.length; j++) if (path.bid[j] !== path.bid[j - 1] || path.ask[j] !== path.ask[j - 1]) at.push([path.t[j], 8, j]);
    at.sort((x, y) => x[0] - y[0] || x[1] - y[1]);
    const flying = new Set(), rest = new Set(), done = new Map(), out = /** @type {any[]} */ ([]); let full = -1, op = "", closing = false, now = "", bid = path.bid[0], ask = path.ask[0];
    const touch = i => r.o_side[i] > 0 ? r.o_px[i] >= bid : r.o_px[i] <= ask, id = i => `${side(r, i)} order ${r.o_id[i]}`;
    for (const [t, kind, x] of at) {
      let why = "";
      if (kind === 0) { flying.add(x); why = `${id(x)} decided at ${q.px(r.o_px[x])}, on its way`; }
      else if (kind === 1) { flying.delete(x); if (!r.o_aggr[x]) rest.add(x); why = r.o_aggr[x] ? `${id(x)} sent as a market order` : `${id(x)} arrived ${touch(x) ? `at the best price, ${q.raw(r.o_ahead0[x])} ahead` : `${num(Math.abs(r.o_px[x] - (r.o_side[x] > 0 ? bid : ask)), 0)} ticks behind the best price`}`; }
      else if (kind === 2) { flying.delete(x); rest.delete(x); done.delete(x); why = r.o_status[x] === 1 ? `${id(x)} complete` : `${id(x)} cancelled${rest.size ? `, the other order ${[...rest].some(touch) ? "stays at the best price" : "waits behind the best price"}` : ""}`; }
      else if (kind === 3) { const o = r.f_order[x], got = (done.get(o) || 0) + r.f_qty[x], whole = r.o_status[o] === 1 && !(r.byOrder.get(o) || []).some(f => r.f_t[f] > t); done.set(o, got); if (whole) { full = t; rest.delete(o); } why = `${id(o)}: ${q.raw(r.f_qty[x])} filled at ${q.px(r.f_px[x])}, ${QL.Run.REASON[r.f_reason[x]]}`; }
      else if (kind === 4) { if (full < t - SEC) continue; why = "one second after the fill"; }
      else if (kind === 5) { flying.delete(x); why = `${id(x)} rejected: it would have traded at once`; }
      else if (kind === 6) { op = x; why = `command: ${x}`; }
      else if (kind === 7) { closing = true; why = "end of the quoting time"; }
      else { bid = path.bid[x]; ask = path.ask[x]; if (!rest.size) continue; why = `best prices now ${q.px(bid)} and ${q.px(ask)}`; }
      let state;
      if (closing || op === "flatten") state = "EXITING"; else if (full >= 0 && t < full + SEC) state = "FILLED";
      else if ([...rest].some(i => done.has(i))) state = "PARTIAL FILL"; else if ([...rest].some(touch)) state = "QUEUE"; else if (rest.size) state = "WAITING"; else if (flying.size) state = "QUOTING"; else state = op === "watch" ? "SIGNAL" : "IDLE";
      if (state !== now) { out.push({ t, state, from: now || null, why, order: kind <= 2 || kind === 5 ? x : kind === 3 ? r.f_order[x] : -1, fill: kind === 3 ? x : -1 }); now = state; }
    }
    return out;
  }
  let kept = /** @type {any} */ ({});
  /** Transitions that belong to what is on the screen, up to three minutes; the list always reaches the clock. */
  QL.strategyStates = () => {
    const r = D.exp; if (!r || !D.market || !q.hasEvents(S.t)) return null;
    const I = D.market.info, v = q.view(); let [a, b] = v[1] - v[0] <= 300 * SEC && S.t >= v[0] && S.t <= v[1] ? v : [S.t - 90 * SEC, S.t + 30 * SEC];
    a = Math.max(I.a, a); b = Math.min(I.b, b); if (b <= a) return null;
    const key = `${r.card.id}|${a}|${b}|${I.k}|${r.nO}|${r.nF}`;
    if (kept.key !== key || kept.r !== r) kept = { key, r, a, b, list: machine(r, a, b, D.market.path(a, b)) };
    return kept;
  };
  /** The state at the clock, with the state before it, since when and why. */
  QL.stateNow = () => {
    const L = QL.live, acc = S.meta?.live ? L.accounts[L.account] : null, x = QL.strategyStates(), l = x ? x.list.filter(z => z.t <= S.t) : [], z = l[l.length - 1];
    if (acc && S.playing) {
      const was = z?.state || null, now = (state, why) => ({ state, from: was === state ? z?.from ?? null : was, t: z?.t ?? null, why });
      if (acc.status === "HALTED") return now("HALTED", acc.reason); if (acc.status === "STOPPED") return now("IDLE", acc.reason || "stopped"); if (acc.status === "FLATTENING") return now("EXITING", acc.reason || "closing the position"); if (acc.status === "WATCHING") return { state: "SIGNAL", from: null, t: null, why: "this account decides only; it sends no paper order" };
    }
    return z || (S.meta?.live && !acc ? { state: "IDLE", from: null, t: null, why: "no paper account is chosen" } : null);
  };

  // ------------------------------------------------------------- time line
  QL.STAGES = ["Market", "Book", "Flow", "Signal", "Decision", "Order", "Queue", "Fill", "Markout", "P&L"];
  let line = /** @type {any} */ ({});
  /** Everything that happened between two moments, in one order: market event to P&L. */
  QL.happened = (a, b) => {
    const m = D.market, r = D.exp; if (!m) return [];
    a = Math.max(a, m.info.a); b = Math.min(b, m.info.b);
    const key = `${a}|${b}|${m.info.k}|${r?.card.id}|${r?.nO}|${r?.nF}|${m.n}`; if (line.key === key) return line.rows;
    const rows = /** @type {any[]} */ ([]), add = (t, stage, what, value, x = {}) => { if (t >= a && t <= b) rows.push({ t, stage, what, value, ...x }); }, T = m.tape, qs = S.meta.instrument.qty_scale;
    let i0 = 0, i1 = T.length; while (i0 < i1) { const c = (i0 + i1) >> 1; T[c].t < a ? i0 = c + 1 : i1 = c; }
    for (let i = i0; i < T.length && T[i].t <= b; i++) { const x = T[i]; add(x.t, 0, x.buy ? "Aggressive buy" : "Aggressive sell", `${q.raw(x.qty)} at ${q.px(x.px)}`, { tone: x.buy ? "bidtx" : "asktx", k: x.i, size: x.qty / qs }); }
    const p = m.path(a, b); for (let j = 1; j < p.t.length; j++) if (p.bid[j] !== p.bid[j - 1] || p.ask[j] !== p.ask[j - 1]) { const d = (p.bid[j] + p.ask[j] - p.bid[j - 1] - p.ask[j - 1]) / 2; add(p.t[j], 1, d > 0 ? "Mid up" : d < 0 ? "Mid down" : "Spread changed", `${q.px(p.bid[j])} / ${q.px(p.ask[j])}`, { tone: sign(d), d }); }
    for (const x of QL.anomalies(Math.floor(a / SEC), Math.min(Math.floor(b / SEC), D.session.n - 1))) add(x.t, 2, x.name, x.text, { tone: "warn" });
    if (r) {
      const nc = r.contrib.length;
      for (let i = 0; i < r.nO; i++) {
        const e = r.o_end[i]; if (r.o_decide[i] > b || (e < a && isFinite(e))) continue;
        const o = { order: i };
        if (nc) add(r.o_decide[i], 3, "Signal", `${num(r.w_signal[i], 2, true)} ticks`, { ...o, tone: sign(r.w_signal[i]) });
        add(r.o_decide[i], 4, `Decided: ${side(r, i)}`, `${q.raw(r.o_qty[i])} at ${q.px(r.o_px[i])}`, o);
        if (r.o_status[i] === 3) add(r.o_arrive[i], 5, "Rejected", "would have traded at once", { ...o, tone: "warn" }); else add(r.o_arrive[i], 5, r.o_aggr[i] ? "Market order arrived" : "Arrived", `after ${span(r.o_arrive[i] - r.o_decide[i])}`, o);
        if (!r.o_aggr[i] && r.o_status[i] !== 3) add(r.o_arrive[i], 6, "Joined the queue", `${q.raw(r.o_ahead0[i])} ahead`, o);
        if (r.o_status[i] === 2) add(e, 6, "Cancelled", `${q.raw(r.o_ahead1[i])} still ahead`, { ...o, tone: "na" });
      }
      for (let f = r.fills(a - 2 * SEC); f < r.nF && r.f_t[f] <= b; f++) { const o = { order: r.f_order[f], fill: f }, v = QL.after(f, 1000); add(r.f_t[f], 7, `${r.f_side[f] > 0 ? "Bought" : "Sold"}, ${QL.Run.REASON[r.f_reason[f]]}`, `${q.raw(r.f_qty[f])} at ${q.px(r.f_px[f])}`, { ...o, tone: "ourtx" }); if (isFinite(v)) add(r.f_t[f] + SEC, 8, "Worth after 1 s", `${num(v, 2, true)} ticks`, { ...o, tone: sign(v), v }); const w = r.p_spread[f] + r.p_slip[f] + r.p_adverse[f] + r.p_inventory[f] + r.p_fee[f] + r.p_impact[f]; if (isFinite(w)) add(r.f_t[f] + SEC, 9, "P&L of this fill", QL.usd(w, 3), { ...o, tone: sign(w), v: w }); }
    }
    rows.sort((x, y) => x.t - y.t || x.stage - y.stage); line = { key, rows }; return rows;
  };
})();
