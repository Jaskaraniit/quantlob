// @ts-check
"use strict";
// Screens about the market: overview, ladder, queues, heatmap, tape, microstructure, liquidity.

(() => {
  const { S, D, C, num, short, pct, usd, clock, esc, span, set, touch, $, $$, range, upper, sum, mean, sd, sorted, quantile, sign, key } = QL;
  /** Panels by name: { title, deps, chart | draw | mount, note, need }. @type {Record<string, any>} */
  const P = QL.panels = QL.panels || {};
  const SEC = 1e9;

  // ---------------------------------------------------------------- shortcuts
  const q = QL.q = {
    get tick() { return S.meta.instrument.tick; },
    get unit() { return S.meta.instrument.unit === "coins" ? "coin" : "share"; },
    get dp() { return S.meta.instrument.unit === "coins" ? 4 : 0; },
    /** Price in ticks as currency. */
    px: (v, extra = 0) => num(v * S.meta.instrument.tick, Math.max(2, Math.round(-Math.log10(S.meta.instrument.tick))) + extra),
    size: v => S.meta.instrument.unit === "coins" ? (v && Math.abs(v) < 5e-5 ? num(v, 8) : num(v, 4)) : num(v, 0),
    raw: v => q.size(v / S.meta.instrument.qty_scale),
    len: () => S.meta.t1 - S.meta.t0,
    view: () => S.meta.live ? QL.liveView() : S.view || [0, S.meta.t1 - S.meta.t0],
    /** Index of the one-second sample at time t. */
    sec: t => Math.max(0, Math.min(D.session.n - 1, Math.floor(t / SEC))),
    mid: t => { const m = D.session.mid; return m[q.sec(t)] + D.session.mid_base; },
    hasEvents: t => !!D.market && D.market.covers(t),
    /** Event-level detail is used when the visible window is short enough to draw it honestly. */
    fine: (max = 120 * SEC) => { const [a, b] = q.view(); if (S.meta.live) max = 1200 * SEC; return !!D.market && b - a <= max && D.market.covers(a) && D.market.covers(b); },
  };
  const xs = () => D.session.x ||= Float64Array.from(range(D.session.n, i => i * SEC));
  const roll = (a, w) => { const out = new Float64Array(a.length); let s = 0; for (let i = 0; i < a.length; i++) { s += a[i]; if (i >= w) s -= a[i - w]; out[i] = s; } return out; };
  const memo = (k, f) => { const c = D.session.memo ||= {}; return c[k] ||= f(); };
  /** One-second series derived from the exported ones. Definitions are shown next to every chart. */
  const series = QL.series = {
    midPx: () => memo("mp", () => D.session.mid.map(v => (v + D.session.mid_base))),
    bid: () => memo("b", () => Float64Array.from(D.session.mid, (v, i) => v + D.session.mid_base - D.session.spread[i] / 2)),
    ask: () => memo("a", () => Float64Array.from(D.session.mid, (v, i) => v + D.session.mid_base + D.session.spread[i] / 2)),
    micro: () => memo("mi", () => Float64Array.from(D.session.mid, (v, i) => v + D.session.mid_base + D.session.micro[i])),
    trades: () => memo("tr", () => roll(D.session.n_buy.map((v, i) => v + D.session.n_sell[i]), 60)),
    signed: () => memo("sv", () => { let c = 0; return Float64Array.from(D.session.buy, (v, i) => c += v - D.session.sell[i]); }),
    flowImb: () => memo("fi", () => { const b = roll(D.session.buy, 60), s = roll(D.session.sell, 60); return b.map((v, i) => v + s[i] > 0 ? (v - s[i]) / (v + s[i]) : NaN); }),
    cancelAdd: () => memo("ca", () => { const c = roll(D.session.n_cancel, 60), a = roll(D.session.n_add, 60); return c.map((v, i) => a[i] > 0 ? v / a[i] : NaN); }),
    pressure: () => memo("bp", () => D.session.bq5.map((v, i) => (v - D.session.aq5[i]) / (v + D.session.aq5[i] || 1))),
    ret: () => memo("r5", () => D.session.mid.map((v, i) => i >= 5 ? v - D.session.mid[i - 5] : 0)),
    realized: () => memo("rv", () => { const m = D.session.mid, d = Float64Array.from(m, (v, i) => i ? (v - m[i - 1]) ** 2 : 0), s = roll(d, 300); return s.map((v, i) => Math.sqrt(v) / (m[i] + D.session.mid_base) * 1e4); }),
    /** Size within five levels per tick of spread, as a percentile of the session. */
    liquidity: () => memo("lq", () => { const v = D.session.bq5.map((x, i) => (x + D.session.aq5[i]) / Math.max(D.session.spread[i], 1e-9)), s = sorted(v); return v.map(x => 100 * upper(s, x) / s.length); }),
  };

  /** Over a long window a noisy one-second series is a solid block. There it is drawn as median and middle half of equal pieces of time. */
  const pieces = (y, a, b, n = 240) => {
    const i0 = Math.max(0, Math.floor(a / SEC)), i1 = Math.min(y.length, Math.ceil(b / SEC)), w = Math.ceil((i1 - i0) / n), x = [], m = [], lo = [], hi = [];
    for (let i = i0; i < i1; i += w) { const v = sorted([...y.slice(i, Math.min(i1, i + w))].filter(isFinite)); if (!v.length) continue; x.push((i + w / 2) * SEC); m.push(QL.quantile(v, 0.5)); lo.push(QL.quantile(v, 0.25)); hi.push(QL.quantile(v, 0.75)); }
    return { x, m, lo, hi };
  };
  const kept = new WeakMap();
  const drawn = ([name, y, color, extra], raw) => { const [a, b] = q.view(); if (raw || b - a < 1800 * SEC) return [{ type: "line", name, x: xs(), y, color, w: 1.2, ...extra }]; let p = kept.get(y); if (!p || p.a !== a || p.b !== b) kept.set(y, p = { a, b, ...pieces(y, a, b) }); return [{ type: "band", x: p.x, lo: p.lo, hi: p.hi, color, alpha: 0.22, quiet: true }, { type: "line", name, x: p.x, y: p.m, color, w: 1.3 }]; };

  // --------------------------------------------------------------- overview
  /** [name, text at the clock, line, tone] @type {any[]} */
  const KPI = [
    ["Mid price", () => q.px(cur().mid, 1), () => series.midPx()], ["Best bid", () => q.px(cur().bid), () => series.bid()], ["Best ask", () => q.px(cur().ask), () => series.ask()],
    ["Spread", () => usd(cur().spread * q.tick, Math.max(2, -Math.log10(q.tick)), false), () => D.session.spread], ["Spread, ticks", () => num(cur().spread, 1), () => D.session.spread],
    ["Bid depth, 5 levels", () => q.size(cur().b5), () => D.session.bq5], ["Ask depth, 5 levels", () => q.size(cur().a5), () => D.session.aq5], ["Order imbalance", () => num(cur().imb, 2, true), () => D.session.imb1, 1],
    ["Microprice", () => q.px(cur().micro, 2), () => series.micro()], ["Trades per minute", () => num(cur("trades"), 0), () => series.trades()], ["Volatility, ticks/\u221as", () => num(cur("vol"), 2), () => D.session.vol],
    ["Realized vol, 5 min, bps", () => num(cur("realized"), 2), () => series.realized()], ["Market order imbalance", () => num(cur("flowImb"), 2, true), () => series.flowImb(), 1], ["Cancel/add ratio", () => num(cur("cancelAdd"), 2), () => series.cancelAdd()],
    ["Book pressure", () => num(cur("pressure"), 2, true), () => series.pressure(), 1], ["Liquidity score", () => num(cur("liquidity"), 0) + " / 100", () => series.liquidity()],
  ];
  /** Values at the clock: from the live order book when the event stream covers this moment, else from the one-second series. */
  function cur(name) {
    const i = q.sec(S.t), s = D.session;
    if (name) return series[name] ? series[name]()[i] : s[name][i];
    const live = q.hasEvents(S.t) && D.market.main;
    if (live) { const c = D.market.main, bq = c.bestSize(0), aq = c.bestSize(1), five = x => sum(c.depth(x, 5).map(l => l.qty)) / S.meta.instrument.qty_scale, bid = c.best(0), ask = c.best(1); return { mid: c.mid, bid, ask, spread: ask - bid, b5: five(0), a5: five(1), imb: (bq - aq) / (bq + aq), micro: (aq * bid + bq * ask) / (bq + aq) }; }
    const m = s.mid[i] + s.mid_base;
    return { mid: m, bid: m - s.spread[i] / 2, ask: m + s.spread[i] / 2, spread: s.spread[i], b5: s.bq5[i], a5: s.aq5[i], imb: s.imb1[i], micro: m + s.micro[i] };
  }
  QL.cur = cur;
  P.kpis = {
    title: "Market state", note: "Values at the clock. Lines show the last five minutes.", deps: ["t"], bare: true,
    mount(b) { b.className += " kpis"; b.innerHTML = KPI.map(k => `<div><span>${esc(k[0])}</span><b></b><canvas></canvas></div>`).join(""); },
    draw(b) {
      const i = q.sec(S.t), fresh = b.dataset.i !== String(i) || b.dataset.w !== String(b.clientWidth);
      b.dataset.i = i; b.dataset.w = b.clientWidth;
      [...b.children].forEach((d, j) => {
        const k = KPI[j], v = k[1](), el = d.children[1];
        if (el.textContent !== v) el.textContent = v;
        el.className = k[3] ? (v.startsWith(QL.MINUS) ? "asktx" : v.startsWith("+") ? "bidtx" : "") : "";
        if (!fresh) return;
        const c = d.children[2], w = c.clientWidth, h = c.clientHeight, r = devicePixelRatio || 1, a = k[2](), i0 = Math.max(0, i - 300), g = c.getContext("2d");
        c.width = w * r; c.height = h * r; g.setTransform(r, 0, 0, r, 0, 0);
        let lo = Infinity, hi = -Infinity;
        for (let x = i0; x <= i; x++) if (isFinite(a[x])) { lo = Math.min(lo, a[x]); hi = Math.max(hi, a[x]); }
        if (k[3]) { hi = Math.max(Math.abs(lo), Math.abs(hi)); lo = -hi; g.strokeStyle = C.line; g.beginPath(); g.moveTo(0, h / 2); g.lineTo(w, h / 2); g.stroke(); }
        g.strokeStyle = C.s1; g.lineWidth = 1.2; g.beginPath();
        for (let x = i0; x <= i; x++) if (isFinite(a[x])) { const X = (x - i0) / 300 * w, Y = h - 2 - (a[x] - lo) / (hi - lo || 1) * (h - 4); x === i0 ? g.moveTo(X, Y) : g.lineTo(X, Y); }
        g.stroke();
      });
    },
  };

  /** Marks for our fills and for resting quotes, shared by all price charts. */
  const fillMarks = (y = f => D.exp.f_px[f]) => {
    const r = D.exp; if (!r) return [];
    const [v0, v1] = q.view(), seen = r.fills(v1) - r.fills(v0), k = seen > 600 ? 0.42 : seen > 200 ? 0.6 : 1;  // smaller when crowded
    const m = [...r.f_maker.keys()].filter(i => r.f_maker[i]), a = [...r.f_maker.keys()].filter(i => !r.f_maker[i]);
    const make = (id, name, color, rad) => id.length && { type: "dots", name, x: id.map(i => r.f_t[i]), y: id.map(y), r: rad, shape: i => r.f_side[id[i]] > 0 ? "up" : "dn", color, key: color, ring: i => id[i] === S.fill, tip: i => QL.fillTip(id[i]), pick: i => QL.pickFill(id[i]) };
    return [make(m, "Our fills", C.ours, 4.5 * k), make(a, "Our aggressive orders", C.warn, 4 * k)];
  };
  QL.fillMarks = fillMarks;
  QL.fillTip = f => { const r = D.exp; return `<em>${clock(r.f_t[f], 6)}</em><div><b>${r.f_side[f] > 0 ? "Bought" : "Sold"} ${q.raw(r.f_qty[f])} at ${q.px(r.f_px[f])}</b></div><div><b>${QL.Run.REASON[r.f_reason[f]]}</b><span>how it filled</span></div><div><b>${num(QL.after(f, 1000), 2, true)}</b><span>ticks after 1 s</span></div>`; };
  /** Markout of fill f: side * (mid after h ms - fill price), in ticks. */
  QL.after = (f, ms) => { const r = D.exp, h = r.horizons_ms, j = h.indexOf(ms); return r.f_side[f] * r.f_after[f * h.length + j]; };
  const quoteLines = () => {
    const r = D.exp; if (!r) return [];
    const [a, b] = q.view();
    if (b - a > 15 * 60 * SEC) return [];
    if (b - a > 120 * SEC) return [["e_bid", "Our bid"], ["e_ask", "Our ask"]].map(([k, name]) => ({ type: "line", step: true, name, x: r.e_t, y: r[k], color: C.ours, w: 1, dash: k === "e_ask" ? [3, 2] : null }));
    const x = [], y = [], side = [[], []];
    for (let i = 0; i < r.nO; i++) { if (!r.o_aggr[i] && r.o_status[i] !== 3 && !isNaN(r.o_arrive[i]) && r.o_arrive[i] <= b && !(r.o_end[i] < a)) side[r.o_side[i] > 0 ? 0 : 1].push(i); }
    if (side[0].length + side[1].length > 500) return side.map((k, s) => {  // hundreds of short quotes: one line per side, broken where nothing of ours rested
      const X = [], Y = []; k.forEach((i, j) => { X.push(Math.max(a, r.o_arrive[i])); Y.push(r.o_px[i]); const e = r.o_end[i], n = j + 1 < k.length ? r.o_arrive[k[j + 1]] : b; if (e < n - 5e7) { X.push(e); Y.push(NaN); } });
      return { type: "line", step: true, name: s ? "Our ask" : "Our bid", x: X, y: Y, color: C.ours, w: 1, alpha: 0.8, dash: s ? [3, 2] : null }; });
    for (let i = 0; i < r.nO; i++) { if (r.o_aggr[i] || r.o_status[i] === 3) continue; const s = r.o_arrive[i], e = isNaN(r.o_end[i]) ? b : r.o_end[i]; if (e < a || s > b || isNaN(s)) continue; x.push(s, e, e); y.push(r.o_px[i], r.o_px[i], NaN); }
    return [{ type: "line", name: "Our quotes", x, y, color: C.ours, w: 1.6, quiet: true }];
  };
  const touchLines = () => {
    if (q.fine()) { const p = D.market.path(...q.view()); return [{ type: "line", step: true, name: "Best bid", x: p.t, y: p.bid, color: C.bid }, { type: "line", step: true, name: "Best ask", x: p.t, y: p.ask, color: C.ask }]; }
    return [{ type: "line", name: "Best bid", x: xs(), y: series.bid(), color: C.bid, w: 1.1 }, { type: "line", name: "Best ask", x: xs(), y: series.ask(), color: C.ask, w: 1.1 }];
  };
  const tradeDots = (max = 10 * 60 * SEC) => {
    const [a, b] = q.view();
    if (!D.market || b - a > max || !D.market.covers(a)) return [];
    const T = D.market.tape, i0 = upper(tapeT(), a), i1 = upper(tapeT(), b), big = (D.session.trades.q95 || 1) * S.meta.instrument.qty_scale * 1.5, t = T.slice(i0, i1);
    return [["Buyers", true, C.bid], ["Sellers", false, C.ask]].map(([name, buy, color]) => { const v = t.filter(x => x.buy === buy); return v.length && { type: "dots", name, x: v.map(x => x.t), y: v.map(x => x.px), r: i => 1.3 + 3.2 * Math.sqrt(Math.min(1, v[i].qty / big)), color, key: color, alpha: 0.75, tip: i => `<em>${clock(v[i].t, 6)}</em><div><b>${buy ? "Buyer" : "Seller"} took ${q.raw(v[i].qty)} at ${q.px(v[i].px)}</b></div>`, pick: i => { set({ event: v[i].i }); QL.seekEvent(v[i].i + 1); } }; });
  };
  const tapeT = () => D.market.tapeT ||= Float64Array.from(D.market.tape, x => x.t);
  QL.tapeT = tapeT;
  P.price = {
    title: "Price", note: "Click to move the clock, drag to select a region, scroll to zoom, double-click to reset.", deps: ["view", "exp", "fill", "market"],
    chart: () => ({ x: { kind: "time" }, y: { label: "price", int: true, fmt: v => q.px(v) }, pickY: y => { QL.level = Math.round(y); touch("level"); }, marks: [...touchLines(), !q.fine() && { type: "line", name: "Microprice", x: xs(), y: series.micro(), color: C.model, w: 1, alpha: 0.8 }, ...tradeDots(), ...quoteLines(), ...fillMarks()] }),
  };

  // ----------------------------------------------------------------- ladder
  const ROWS = 34;
  /** What happened at each price during the last second: size added, cancelled and traded. */
  function pulse(t) {
    const m = D.market, a = m.at(t - SEC), b = m.at(t), key = `pulse${b}`, out = [new Map(), new Map()]; if (m.cache.has(key)) return m.cache.get(key);
    const c = m.cursor.go(Math.max(m.ev.lead, a)), e = m.ev;
    while (c.k < b) { const i = c.k, y = e.type[i], own = e.ok[i] && y >= 2 && y <= 4, r = e.ref[i], s = own ? c.os[r] : e.side[i] > 0 ? 0 : 1, p = own ? c.opx[r] : e.px[i], z = own && y === 2 && !e.qty[i] ? c.oq[r] : e.qty[i]; c.step(); if (y === 6) continue; const g = out[s].get(p) || [0, 0, 0]; g[y === 1 ? 0 : y >= 4 ? 2 : 1] += z; out[s].set(p, g); }
    m.keep(key, out); return out;
  }
  P.ladder = {
    title: "Order book", deps: ["t", "k", "exp", "order", "level"], min: 300, need: "events", note: "Asks on the left, bids on the right, price in the middle. First and last column: what was added (+), cancelled (\u2212) or traded (x) at that price in the last second. White: our order, with its place in the queue.",
    tools: `<label>Rows <select data-r="mode"><option value="ticks">every tick</option><option value="levels">live levels</option></select></label>`,
    mount(b, api) {
      b.className += " ladder";
      b.innerHTML = `<table><thead><tr><th>1 s</th><th>Ask size</th><th>Orders</th><th>Queue</th><th>Price</th><th>Queue</th><th>Orders</th><th>Bid size</th><th>1 s</th></tr></thead><tbody></tbody></table>`;
      api.sel = $("[data-r=mode]", api.root); api.sel.onchange = () => { api.top = null; api.own = true; api.draw(); };
      $("tbody", b).addEventListener("click", e => { const r = e.target.closest("tr"); if (r?.dataset.p) { QL.level = +r.dataset.p; touch("level"); } });
    },
    draw(b, api) {
      if (api.of !== S.meta.name) { api.of = S.meta.name; api.top = null; api.sel.value = S.meta.stats?.spread_ticks > 6 || S.meta.instrument.unit === "coins" ? "levels" : "ticks"; }  // floating spreads: empty ticks would push the book off the screen
      $("th:nth-child(5)", b).style.width = Math.max(52, q.px(D.market.main.best(0)).length * 7.1 + 14) + "px";
      const c = D.market.main, body = $("tbody", b), n = Math.max(8, Math.floor((b.clientHeight - 19) / 17)), half = n >> 1, live = D.exp ? D.exp.live(S.t + 1) : [];
      const tiny = v => v > 0 && v < 1e-3 ? "<.001" : short(v);
      while (body.children.length < n) body.insertAdjacentHTML("beforeend", `<tr><td class="fx"></td><td class="az"><i></i><span></span></td><td></td><td class="qq"><i></i></td><td class="pp"></td><td class="qq"><i></i></td><td class="al"></td><td class="bz al"><i></i><span></span></td><td class="fx al"></td></tr>`);
      while (body.children.length > n) body.lastElementChild.remove();
      const bb = c.best(0), ba = c.best(1), mine = new Map(), rows = [], fx = pulse(S.t);
      for (const i of live) mine.set((D.exp.o_side[i] > 0 ? 0 : 1) + ":" + D.exp.o_px[i], i);
      if (api.sel.value === "ticks") {  // the window follows the mid only when it drifts near an edge, so prices stay put
        const mid = Math.round((bb + ba) / 2);
        if (api.top == null || mid > api.top - n * 0.22 || mid < api.top - n * 0.78) api.top = mid + half;
        for (let i = 0; i < n; i++) rows.push(api.top - i);
      } else {
        const a = c.depth(1, half).map(l => l.px), d = c.depth(0, n - half).map(l => l.px);
        for (const k of mine.keys()) { const [s, p] = k.split(":"); (+s ? a : d).push(+p); }
        const uniq = x => [...new Set(x)];
        rows.push(...uniq(a).sort((x, y) => y - x).slice(-half), ...uniq(d).sort((x, y) => y - x).slice(0, n - half));
      }
      const L = [new Map(), new Map()];
      for (const s of [0, 1]) for (const l of c.depth(s, 400)) { L[s].set(l.px, l); if (s ? l.px > rows[0] : l.px < rows[rows.length - 1]) break; }
      const top = Math.max(1, ...rows.flatMap(p => [L[0].get(p)?.qty || 0, L[1].get(p)?.qty || 0])), put = (el, t, k) => { if (el.textContent !== t) el.textContent = t; if (k != null && el.className !== k) el.className = k; };
      [...body.children].forEach((r, j) => {
        const p = rows[j], d = r.children; if (p == null) { r.hidden = true; return; } r.hidden = false;
        const x = [L[0].get(p), L[1].get(p)];
        r.dataset.p = p; r.className = (p === bb ? "bb " : p === ba ? "ba " : "") + (p > bb && p < ba ? "mid" : "") + (QL.level === p ? " pick" : "");
        put(d[4], q.px(p));
        for (const s of [0, 1]) {
          const l = x[s], [f, size, ord, que] = s ? [d[0], d[1], d[2], d[3]] : [d[8], d[7], d[6], d[5]], i = mine.get(s + ":" + p), g = fx[s].get(p), al = s ? "" : " al";
          put(size.lastChild, l ? q.raw(l.qty) : ""); size.firstChild.style.width = l ? Math.max(1, 100 * l.qty / top) + "%" : "0"; put(ord, l && S.meta.level !== "L2" ? String(l.n) : "");
          put(f, !g ? "" : g[2] ? "x" + tiny(g[2] / S.meta.instrument.qty_scale) : g[0] >= g[1] ? "+" + tiny((g[0] - g[1]) / S.meta.instrument.qty_scale) : QL.MINUS + tiny((g[1] - g[0]) / S.meta.instrument.qty_scale), "fx" + al + (!g ? "" : g[2] ? " hit" : g[0] >= g[1] ? " add" : " cut"));
          if (i == null) { if (que.className !== "qq") { que.className = "qq"; que.title = ""; que.firstChild.removeAttribute("style"); } continue; }
          const w = D.market.place(c, s, p, D.market.joined(D.exp, i)), own = D.exp.left(i, S.t), tot = w.ahead + w.behind + own || 1, a = 100 * w.ahead / tot, o = Math.max(9, 100 * own / tot), lead = Math.min(a, 100 - o);
          que.className = "qq on"; que.title = `${q.raw(w.ahead)} ahead of our ${q.raw(own)}, ${q.raw(w.behind)} behind`;
          que.firstChild.style.background = `linear-gradient(90deg,${s ? C.ask : C.bid} ${lead}%,${C.ours} ${lead}% ${lead + o}%,${C.line2} ${lead + o}%)`;
          r.className += s ? " oa" : " ob";
        }
      });
    },
  };

  // ------------------------------------------------ individual orders at a price
  P.orders = {
    title: "Orders at the touch", note: "One block per resting order, first in line on the left. White is ours; the outlined block was changed by the last event.", deps: ["t", "k", "exp", "level"], need: "events", canvas: true,
    paint(g, W, H) {
      const c = D.market.main, r = D.exp, live = r ? r.live(S.t + 1) : [], e = D.market.ev, last = c.k - 1, lastRef = last >= 0 && e.ok[last] && e.type[last] !== 5 ? e.ref[last] : -1, want = [];
      for (const s of [0, 1]) { const own = live.find(i => (r.o_side[i] > 0 ? 0 : 1) === s), p = QL.level != null && c.size(s, QL.level) ? QL.level : own != null ? r.o_px[own] : c.best(s); want.push([s, p]); }
      const hh = Math.min(44, (H - 34) / 2 - 14);
      want.forEach(([s, p], row) => {
        const own = live.find(i => (r.o_side[i] > 0 ? 0 : 1) === s && r.o_px[i] === p), w = own != null ? D.market.place(c, s, p, D.market.joined(r, own)) : null, list = w ? w.queue : c.queue(s, p), left = own != null ? r.left(own, S.t) : 0;
        const y = 16 + row * (hh + 30), total = sum(list.map(o => o.qty)) + left || 1, blocks = [];
        let put = own == null;
        for (const o of list) { if (!put && o.seq >= w.mine) { blocks.push([left, -1]); put = true; } blocks.push([o.qty, o.ref]); }
        if (!put) blocks.push([left, -1]);
        g.font = QL.FONT(11); g.textAlign = "left"; g.fillStyle = C.ink2;
        g.fillText(`${s ? "ASK" : "BID"} ${q.px(p)}  ${list.length} orders, ${q.raw(total - left)}` + (w ? `  |  ${q.raw(w.ahead)} ahead, ours ${q.raw(left)}, ${q.raw(w.behind)} behind` : ""), 0, y - 5);
        const gap = blocks.length > W / 4 ? 0 : 1, min = own != null ? 7 : 1, room = W - blocks.length * gap - (own != null ? min : 0);
        let x = 0;
        for (const [v, ref] of blocks) { const ww = Math.max(ref === -1 ? min : 0.6, room * v / total); g.fillStyle = ref === -1 ? C.ours : s ? C.ask : C.bid; g.globalAlpha = ref === -1 ? 1 : 0.62; g.fillRect(x, ref === -1 ? y - 2 : y, ww, ref === -1 ? hh + 4 : hh); g.globalAlpha = 1; if (ref === lastRef) { g.strokeStyle = C.ink; g.lineWidth = 1.5; g.strokeRect(x, y, Math.max(3, ww), hh); } x += ww + gap; }
        if (!blocks.length) { g.fillStyle = C.ink3; g.fillText("empty", 0, y + 14); }
      });
    },
  };

  // ---------------------------------------------------------------- heatmap
  const MODES = { depth: "Resting size", normal: "Normalized", imbalance: "Imbalance", change: "Liquidity change", add: "Orders added", cancel: "Orders cancelled", traded: "Traded" };
  const HELP = {
    depth: "Time-weighted resting size. Blue rests on the bid, orange on the ask.", normal: "Size as a share of the largest level at that moment.", imbalance: "Bid size against ask size at the same distance from the mid.",
    change: "Change of resting size from one column to the next: green grew, red shrank.", add: "Size of new limit orders per cell.", cancel: "Size cancelled per cell.", traded: "Size traded per cell.",
  };
  QL.heatMode = "depth";
  /** Depth layers for the visible window: from events when short, else from the grid the C++ engine exported. */
  function layers() {
    const [a, b] = q.view(), s = D.session, i0 = q.sec(a), i1 = q.sec(b);
    let lo = Infinity, hi = -Infinity;
    for (let i = i0; i <= i1; i++) { const m = s.mid[i] + s.mid_base, w = s.spread[i] / 2; if (m - w < lo) lo = m - w; if (m + w > hi) hi = m + w; }
    if (q.fine(200 * SEC)) {
      const p = D.market.path(a, b);
      for (const v of p.bid) if (v < lo) lo = v;
      for (const v of p.ask) if (v > hi) hi = v;
      const pad = Math.max(8, (hi - lo) * 0.25), bin = Math.max(1, Math.ceil((hi - lo + 2 * pad) / 90)), l0 = Math.floor((lo - pad) / bin) * bin, rows = Math.ceil((hi + pad - l0) / bin) + 1;
      return D.market.grid(a, b, 360, l0, bin, rows);
    }
    const g = s.grid, G = memo("grid", () => { const n = g.cols * g.rows; return range(5, k => { const o = new Float64Array(n), u = s.gridData, p = g.peak[k] / 65535 ** 2; for (let i = 0; i < n; i++) o[i] = u[k * n + i] ** 2 * p * S.meta.instrument.qty_scale; return o; }); });
    const pad = Math.max(8, (hi - lo) * 0.2);
    return { L: G, cols: g.cols, rows: g.rows, lo: g.px0, bin: g.bin, a: 0, b: s.n * SEC, y0: lo - pad, y1: hi + pad };
  }
  /** The last picture: moving the clock does not repaint it. @type {{key?: string, img?: any}} */
  let heatCache = {};
  function heat(G, mode) {
    const cacheKey = [mode, G.a, G.b, G.lo, G.bin, G.rows, S.meta.name].join("|");
    if (heatCache.key === cacheKey) return heatCache.img;
    const { L, cols, rows } = G, cv = document.createElement("canvas"); cv.width = cols; cv.height = rows;
    const g = /** @type {any} */ (cv.getContext("2d")), im = g.createImageData(cols, rows), bg = QL.rgbOf(C.panel), bid = QL.rgbOf(C.bid), ask = QL.rgbOf(C.ask), pos = QL.rgbOf(C.pos), neg = QL.rgbOf(C.neg), add = QL.rgbOf(C.s3), cxl = QL.rgbOf(C.s5), tr = QL.rgbOf(C.ink);
    const n = cols * rows, val = new Float64Array(n), hue = new Uint8Array(n);
    if (mode === "add" || mode === "cancel" || mode === "traded") { const s = L[{ add: 2, cancel: 3, traded: 4 }[mode]]; for (let i = 0; i < n; i++) val[i] = s[i]; }
    else for (let c = 0; c < cols; c++) {
      let top = 0;
      if (mode === "normal") for (let r = 0; r < rows; r++) top = Math.max(top, L[0][c * rows + r], L[1][c * rows + r]);
      let bb = -1, ba = rows;
      if (mode === "imbalance") { for (let r = rows - 1; r >= 0; r--) if (L[0][c * rows + r] > L[1][c * rows + r]) { bb = r; break; } for (let r = 0; r < rows; r++) if (L[1][c * rows + r] > L[0][c * rows + r]) { ba = r; break; } }
      for (let r = 0; r < rows; r++) {
        const i = c * rows + r, b = L[0][i], a = L[1][i];
        if (mode === "change") { val[i] = c ? b + a - L[0][i - rows] - L[1][i - rows] : 0; continue; }
        if (mode === "imbalance") { const d = r <= bb ? bb - r : r >= ba ? r - ba : -1; if (d < 0) continue; const x = bb - d >= 0 ? L[0][c * rows + bb - d] : 0, y = ba + d < rows ? L[1][c * rows + ba + d] : 0; val[i] = x + y ? (x - y) / (x + y) : 0; continue; }
        val[i] = Math.max(a, b) / (mode === "normal" ? top || 1 : 1); hue[i] = a > b ? 1 : 0;
      }
    }
    const abs = Float64Array.from(val, Math.abs).filter(v => v > 0).sort(), cap = mode === "normal" || mode === "imbalance" ? 1 : quantile(abs, 0.985) || 1;
    for (let c = 0; c < cols; c++) for (let r = 0; r < rows; r++) {
      const i = c * rows + r, v = val[i], f = Math.min(1, Math.abs(v) / cap), k = ((rows - 1 - r) * cols + c) * 4;
      const to = mode === "change" ? (v > 0 ? pos : neg) : mode === "imbalance" ? (v > 0 ? bid : ask) : mode === "add" ? add : mode === "cancel" ? cxl : mode === "traded" ? tr : hue[i] ? ask : bid, z = QL.mix(bg, to, v ? 0.07 + 0.75 * f ** 0.75 : 0);
      im.data[k] = z[0]; im.data[k + 1] = z[1]; im.data[k + 2] = z[2]; im.data[k + 3] = 255;
    }
    g.putImageData(im, 0, 0);
    heatCache = { key: cacheKey, img: cv };
    return cv;
  }
  P.heatmap = {
    title: "Liquidity heatmap", deps: ["view", "exp", "fill", "market", "heat"], note: () => HELP[QL.heatMode],
    tools: `<span class="seg" data-r="modes">${Object.entries(MODES).map(([k, t]) => `<button data-m="${k}">${t}</button>`).join("")}</span>`,
    mount(b, api) { const seg = $("[data-r=modes]", api.root); seg.onclick = e => { const m = e.target.dataset.m; if (m) { QL.heatMode = m; touch("heat"); } }; api.seg = seg; },
    chart: api => {
      $$("button", api.seg).forEach(x => x.classList.toggle("on", x.dataset.m === QL.heatMode));
      const G = layers(), img = heat(G, QL.heatMode), y0 = G.y0 ?? G.lo - G.bin / 2, y1 = G.y1 ?? G.lo + (G.rows - 0.5) * G.bin, r = D.exp, [a, b] = q.view(), dead = [];
      if (r && b - a <= 120 * SEC) for (let i = 0; i < r.nO; i++) if (r.o_status[i] === 2 && r.o_end[i] >= a && r.o_end[i] <= b) dead.push(i);
      if (dead.length > 250) dead.length = 0;  // a mark per cancel would bury the picture; zooming in brings them back
      return {
        x: { kind: "time" }, y: { label: "price", int: true, min: y0, max: y1, fmt: v => q.px(v) }, pickY: y => { QL.level = Math.round(y); touch("level"); },
        marks: [{ type: "image", canvas: img, x0: G.a, x1: G.b, y0v: G.lo - G.bin / 2, y1v: G.lo + (G.rows - 0.5) * G.bin }, ...touchLines().map(m => ({ ...m, color: C.ink, w: 1, quiet: true, name: m.name })), ...tradeDots(5 * 60 * SEC),
          ...quoteLines(), dead.length && { type: "dots", name: "Our cancels", x: dead.map(i => r.o_end[i]), y: dead.map(i => r.o_px[i]), r: 2.4, shape: "x", color: C.warn, tip: i => `<em>${clock(r.o_end[dead[i]], 6)}</em><div><b>We cancelled ${q.raw(r.o_qty[dead[i]])} at ${q.px(r.o_px[dead[i]])}</b></div>`, pick: i => QL.pickOrder(dead[i]) }, ...fillMarks()],
        tipAt: (x, y) => { const c = Math.floor((x - G.a) / (G.b - G.a) * G.cols), j = Math.floor((y - G.lo) / G.bin + 0.5), i = c * G.rows + j; if (c < 0 || c >= G.cols || j < 0 || j >= G.rows) return ""; const s = v => q.raw(v); return `<em>${clock(x)} at ${q.px(G.lo + j * G.bin)}</em><div><b>${s(G.L[0][i])}</b><span>resting on the bid</span></div><div><b>${s(G.L[1][i])}</b><span>resting on the ask</span></div><div><b>${s(G.L[2][i])}</b><span>added</span></div><div><b>${s(G.L[3][i])}</b><span>cancelled</span></div><div><b>${s(G.L[4][i])}</b><span>traded</span></div>`; },
      };
    },
  };
  P.liqMap = { ...P.heatmap, title: "Where liquidity builds and disappears", note: () => HELP.change, tools: "", mount() {}, chart: api => { const keep = QL.heatMode; QL.heatMode = "change"; try { return P.heatmap.chart({ ...api, seg: document.createElement("i") }); } finally { QL.heatMode = keep; } } };

  // ------------------------------------------------------------------- tape
  const tapeRows = () => D.market.tapeRows ||= (() => {  // clusters: same aggressor again within 100 ms. Bursts: top 1% of one-second volume.
    const T = D.market.tape, M = D.market.mids, big = (D.session.trades.q95 || Infinity) * S.meta.instrument.qty_scale, vol = [];
    let c = 0, w = 0, j = 0;
    T.forEach((x, i) => { if (i && (x.t - T[i - 1].t > 1e8 || x.buy !== T[i - 1].buy)) c++; w += x.qty; while (T[j].t < x.t - SEC) w -= T[j++].qty; vol.push(w); x.cluster = c; });
    const cut = quantile(sorted(vol), 0.99), size = new Map();
    T.forEach(x => size.set(x.cluster, (size.get(x.cluster) || 0) + 1));
    const mid = t => M.v[Math.max(0, upper(M.t, t) - 1)];
    return T.map((x, i) => ({ ...x, big: x.qty >= big, burst: vol[i] >= cut, run: size.get(x.cluster), impact: x.mid1 - x.mid0, move: (x.buy ? 1 : -1) * (mid(x.t + SEC) - x.mid0) }));
  })();
  /** Did this trade fill an order of ours? */
  const ours = x => { const r = D.exp; if (!r) return false; const i = upper(r.f_t, x.t) - 1; return i >= 0 && r.f_t[i] === x.t && !!r.f_maker[i]; };
  P.tape = {
    title: "Trade tape", deps: ["t", "tapef", "exp"], need: "events", note: "Mid move: change caused by the trade itself, in ticks. Markout: mid move one second later in the aggressor's direction. Clicking a trade moves every screen to it.",
    tools: `<span class="seg" data-r="tf"><button data-f="all" class="on">All</button><button data-f="buy">Buys</button><button data-f="sell">Sells</button><button data-f="big">Large</button><button data-f="burst">Bursts</button><button data-f="run">Clusters</button><button data-f="ours">Ours</button></span><label>Min size <input data-r="min" size="6" inputmode="decimal"></label>`,
    mount(b, api) {
      api.f = "all"; api.min = 0;
      $("[data-r=tf]", api.root).onclick = e => { const f = e.target.dataset.f; if (!f) return; api.f = f; $$("[data-r=tf] button", api.root).forEach(x => x.classList.toggle("on", x === e.target)); api.rows = null; api.draw(); };
      $("[data-r=min]", api.root).oninput = e => { api.min = parseFloat(e.target.value) || 0; api.rows = null; api.draw(); };
      api.table = QL.table(b, {
        cols: [["Time", x => clock(x.t, 6), "l"], ["Price", x => q.px(x.px)], ["Size", x => q.raw(x.qty)], ["Side", x => x.buy ? "BUY" : "SELL", "c"], ["Aggressor", x => x.hidden ? "hit hidden order" : x.buy ? "lifted the ask" : "hit the bid", "l"], ["Mid move", x => num(x.impact, 1, true)], ["Markout 1 s", x => num(x.move, 1, true)], ["Tag", x => [ours(x) && "OURS", x.big && "LARGE", x.burst && "BURST", x.run > 2 && `x${x.run}`].filter(Boolean).join(" "), "l"]],
        cls: x => (x.buy ? "buy" : "sell") + (x.big ? " big" : "") + (x.burst ? " burst" : "") + (ours(x) ? " ours" : ""), pick: x => { set({ event: x.i }); QL.seekEvent(x.i + 1); }, newest: true, name: "trade_tape",
      });
    },
    draw(b, api) {
      const all = tapeRows(), m = api.min * S.meta.instrument.qty_scale;
      if (!api.rows || api.of !== all) { api.of = all; api.rows = all.filter(x => x.qty >= m && (api.f === "all" || (api.f === "buy" ? x.buy : api.f === "sell" ? !x.buy : api.f === "run" ? x.run > 2 : api.f === "ours" ? ours(x) : x[api.f]))); api.t = Float64Array.from(api.rows, x => x.t); }
      api.table.show(api.rows, upper(api.t, S.t));
    },
  };
  const bucket = () => { const [a, b] = q.view(), w = b - a; return w > 30 * 60 * SEC ? 60 : w > 5 * 60 * SEC ? 10 : 1; };
  const agg = (a, w) => { const n = Math.ceil(a.length / w), o = new Float64Array(n); for (let i = 0; i < a.length; i++) o[Math.floor(i / w)] += a[i]; return o; };
  P.volume = {
    title: "Aggressive volume", deps: ["view"], note: () => `Per ${bucket()} s. Buyers above the line, sellers below.`,
    chart: () => { const w = bucket(), b = agg(D.session.buy, w), s = agg(D.session.sell, w).map(v => -v), x = range(b.length, i => i * w * SEC); return { x: { kind: "time" }, y: { label: q.unit + "s" }, marks: [{ type: "bars", name: "Buyers", x, y: b, width: w * SEC * 0.9, left: true, color: C.bid }, { type: "bars", name: "Sellers", x, y: s, width: w * SEC * 0.9, left: true, color: C.ask }] }; },
  };
  P.tradeSizes = {
    title: "Trade sizes", deps: ["market", "exp"], note: "All aggressive orders of the session, size on a logarithmic axis.",
    chart: () => { const z = D.session.trades; if (!z?.count.length) return null; const mid = z.count.map((_, i) => Math.sqrt(z.edges[i] * z.edges[i + 1])); return { x: { kind: "log", label: `size, ${q.unit}s, ${num(z.n, 0)} trades`, floor: z.edges[0] * 0.5 }, y: { label: "trades", zero: true }, marks: [{ type: "area", step: true, x: mid, y: z.count, color: C.s1 }, { type: "line", step: true, x: mid, y: z.count, color: C.s1, name: "Trades" }, { type: "vline", x: [z.q95], tag: "95%", color: C.warn, dash: [3, 3], free: true }] }; },
  };
  // ------------------------------------------------------------- order flow
  P.flowRates = {
    title: "Message rates", deps: ["view"], note: () => `New orders, cancels and executions per second, averaged over ${bucket() < 10 ? 5 : bucket()} s.`,
    chart: () => { const w = Math.max(5, bucket()), f = k => agg(D.session[k], w).map(v => v / w), a = f("n_add"), x = range(a.length, i => (i + 0.5) * w * SEC); return { x: { kind: "time" }, y: { label: "per second", zero: true }, marks: [{ type: "area", x, y: a, color: C.s3, alpha: 0.12 }, { type: "line", name: "New orders", x, y: a, color: C.s3 }, { type: "line", name: "Cancels", x, y: f("n_cancel"), color: C.s5 }, { type: "line", name: "Aggressive orders x 10", x, y: agg(D.session.n_buy.map((v, i) => v + D.session.n_sell[i]), w).map(v => v / w * 10), color: C.ink }] }; },
  };
  P.flowSplit = {
    title: "Flow in the region", deps: ["region", "view", "exp"], note: () => "Sizes in the selected region, or in the visible window.",
    chart: () => { const [a, b] = S.region || q.view(), i0 = q.sec(a), i1 = q.sec(b) + 1, g = k => sum(D.session[k].subarray(i0, i1)), v = [["Cancelled", g("q_cancel"), C.s5], ["Added", g("q_add"), C.s3], ["Sold aggressively", g("sell"), C.ask], ["Bought aggressively", g("buy"), C.bid]], net = v[3][1] - v[2][1]; return { x: { kind: "log", label: `${q.unit}s, logarithmic; net bought ${short(net)}`, floor: Math.max(1e-4, Math.min(...v.map(x => x[1] || Infinity)) / 4), min: Math.max(1e-4, Math.min(...v.map(x => x[1] || Infinity)) / 4) }, y: { cats: v.map(x => x[0]), min: -0.5, max: 3.5 }, fixed: true, marks: [{ type: "rows", v: v.map(x => x[1]), color: i => v[i][2], tag: i => short(v[i][1]) }] }; },
  };
  P.liqNet = {
    title: "Liquidity building and disappearing", deps: ["view"], note: "Change of the size within five levels over the last 60 seconds. Above zero the side is filling up, below it is being withdrawn or traded away.",
    chart: () => { const d = k => memo("d60" + k, () => D.session[k].map((v, i, a) => i >= 60 ? v - a[i - 60] : NaN)); return { x: { kind: "time" }, y: { label: q.unit + "s in 60 s", sym: true }, marks: [...drawn(["Bids", d("bq5"), C.bid, { w: 1.1 }]), ...drawn(["Asks", d("aq5"), C.ask, { w: 1.1 }]), { type: "hline", y: 0, color: C.ink3, free: true }] }; },
  };

  // ------------------------------------------------------------------ depth
  P.depthNow = {
    title: "Cumulative depth", deps: ["t", "k"], need: "events", note: "Everything resting within 25 levels of the touch, and our orders.",
    chart: () => { const c = D.market.main, qs = S.meta.instrument.qty_scale, side = s => { const x = [], y = []; let cum = 0; for (const l of c.depth(s, 25)) { x.push(l.px); y.push(cum += l.qty / qs); } return { x, y }; }, b = side(0), a = side(1), own = (D.exp?.live(S.t + 1) || []).map(i => D.exp.o_px[i]); if (!b.x.length || !a.x.length) return null; const rb = { x: [...b.x].reverse(), y: [...b.y].reverse() }; return { x: { kind: "num", label: "price", fmt: v => q.px(v), pad: 0.02 }, y: { label: `${q.unit}s`, zero: true }, fixed: true, marks: [{ type: "area", step: true, ...rb, color: C.bid }, { type: "area", step: true, ...a, color: C.ask }, { type: "line", step: true, name: "Bids", ...rb, color: C.bid, fmt: q.size }, { type: "line", step: true, name: "Asks", ...a, color: C.ask, fmt: q.size }, own.length && { type: "vline", x: own, color: C.ours, tag: "ours", free: true }] }; },
  };
  P.depthTime = {
    title: "Depth through time", deps: ["view"], note: "Size resting within the best 1, 5 and 10 levels. Asks are drawn below the line.",
    chart: () => ({ x: { kind: "time" }, y: { label: q.unit + "s" }, marks: [1, 5, 10].flatMap((n, j) => { const o = { w: [1.6, 1.1, 0.8][j], alpha: [1, 0.7, 0.45][j] }, t = `${n} level${n > 1 ? "s" : ""}`; return [...drawn([`${t}, bid`, D.session["bq" + n], C.bid, o]), ...drawn([`${t}, ask`, memo("n" + n, () => D.session["aq" + n].map(v => -v)), C.ask, o])].filter(m => m.type === "line").map(m => ({ ...m, ...o })); }) }),
  };
  /** Distances shown in the shape charts: LOBSTER files cover ten levels, order-level feeds the whole book. */
  const SHAPE = () => S.meta.source_key === "lobster" && D.session.grid.bin === 1 ? 10 : 24;
  P.profile = {
    title: "Average book shape", deps: ["market", "exp"], note: () => "Session average by distance from the mid." + (S.meta.source_key === "lobster" ? " The LOBSTER files show ten price levels per side; nothing is known beyond them." : ""),
    chart: () => {
      const p = memo("profile", () => { const s = D.session, g = s.grid, n = g.cols * g.rows, K = SHAPE(), out = range(2, () => new Float64Array(K)), cnt = range(2, () => new Float64Array(K)); for (let c = 0; c < g.cols; c++) { const m = s.mid[Math.min(s.n - 1, Math.floor((c + 0.5) / g.cols * s.n))] + s.mid_base; for (let r = 0; r < g.rows; r++) { const z = g.px0 + r * g.bin - m, k = z > 0 ? 1 : 0, d = Math.floor(Math.abs(z) / g.bin); if (d >= K) continue; out[k][d] += s.gridData[k * n + c * g.rows + r] ** 2 * g.peak[k] / 65535 ** 2; cnt[k][d]++; } } return out.map((v, k) => v.map((x, i) => cnt[k][i] > g.cols * 0.5 ? x / cnt[k][i] : NaN)); });
      const x = range(SHAPE(), i => (i + 0.5) * D.session.grid.bin);
      return { x: { kind: "num", label: "distance from mid, ticks" }, y: { label: `${q.unit}s resting`, zero: true }, marks: [{ type: "line", name: "Bids", x, y: p[0], color: C.bid, points: 2 }, { type: "line", name: "Asks", x, y: p[1], color: C.ask, points: 2 }] };
    },
  };
  P.churn = {
    title: "Where orders come and go", deps: ["market"], note: "Session total by distance from the mid.",
    chart: () => { const s = D.session, g = s.grid, n = g.cols * g.rows, K = SHAPE(), v = memo("churn", () => { const o = range(3, () => new Float64Array(K)); for (let c = 0; c < g.cols; c++) { const m = s.mid[Math.min(s.n - 1, Math.floor((c + 0.5) / g.cols * s.n))] + s.mid_base; for (let r = 0; r < g.rows; r++) { const d = Math.floor(Math.abs(g.px0 + r * g.bin - m) / g.bin); if (d < K) for (const k of [0, 1, 2]) o[k][d] += s.gridData[(k + 2) * n + c * g.rows + r] ** 2 * g.peak[k + 2] / 65535 ** 2; } } return o; }), x = range(K, i => (i + 0.5) * g.bin); return { x: { kind: "num", label: "distance from mid, ticks" }, y: { label: q.unit + "s", zero: true }, marks: [{ type: "line", name: "Added", x, y: v[0], color: C.s3, points: 2 }, { type: "line", name: "Cancelled", x, y: v[1], color: C.s5, points: 2 }, { type: "line", name: "Traded", x, y: v[2], color: C.ink, points: 2 }] }; },
  };
  const line = (title, label, get, o = {}) => ({ title, deps: ["view"], note: () => { const [a, b] = q.view(), t = o.note || ""; return o.raw || b - a < 1800 * SEC ? t : `Median and middle half of every ${span((b - a) / 240)}. ${t}`; }, chart: () => ({ x: { kind: "time" }, y: { label, zero: o.zero, sym: o.sym, min: o.min, max: o.max, fmt: o.fmt }, marks: [...[].concat(get()).flatMap(m => drawn(m, o.raw)), o.sym && { type: "hline", y: 0, color: C.axis, dash: [], free: true }, ...(o.more ? o.more() : [])] }) });
  P.liqScore = line("Liquidity score", "percentile", () => [["Score", series.liquidity(), C.s3]], { min: 0, max: 100, note: "Size within five levels per tick of spread, ranked within the session. 100 is the most liquid moment." });
  P.spreadLine = line("Spread", "ticks", () => [["Spread", D.session.spread, C.ink]], { zero: true });
  P.ofi = line("Order flow imbalance", "-1 to 1", () => [["50 changes", D.session.ofi, C.s1], ["500 changes", D.session.ofi_slow, C.model]], { sym: true, note: "Cont-Kukanov-Stoikov imbalance over the last touch changes." });
  P.microDev = line("Microprice minus mid", "ticks", () => [["Microprice - mid", D.session.micro, C.model]], { sym: true });
  P.tradeImb = line("Trade imbalance", "-1 to 1", () => [["Last 50 trades", D.session.timb, C.s1], ["Last 60 s", series.flowImb(), C.s2]], { sym: true });
  P.signedVol = line("Signed volume", "cumulative", () => [["Bought minus sold", series.signed(), C.s1]], { raw: true });
  P.cancelAdd = line("Cancel/add ratio", "60 s", () => [["Cancels per new order", series.cancelAdd(), C.s5]], {});
  P.queueImb = line("Queue imbalance", "-1 to 1", () => [["Touch", D.session.imb1, C.s1], ["Five levels", series.pressure(), C.s3]], { sym: true });
  P.retLine = line("Return over 5 s", "ticks", () => [["Mid change", series.ret(), C.ink]], { sym: true });
  P.depthLine = line("Depth, five levels", "size", () => [["Bids", D.session.bq5, C.bid], ["Asks", D.session.aq5, C.ask]], { zero: true });
  P.volLine = line("Volatility", "ticks/\u221as", () => [["Two-minute average", D.session.vol, C.warn]], { zero: true, raw: true });
  P.intensity = line("Trade intensity", "per minute", () => [["Trades", series.trades(), C.s1]], { zero: true, raw: true });

  // ----------------------------------------------------------------- region
  /** Statistics of a time region from the one-second series and our own fills. */
  QL.regionStats = ([a, b]) => {
    const s = D.session, i0 = q.sec(a), i1 = Math.max(i0 + 1, q.sec(b)), cut = k => s[k].subarray(i0, i1 + 1), m = cut("mid"), d = range(m.length - 1, i => m[i + 1] - m[i]), buy = sum(cut("buy")), sell = sum(cut("sell")), r = D.exp;
    const out = [["From", clock(a, 1)], ["To", clock(b, 1)], ["Length", span(b - a)], ["Mid change, ticks", num(m[m.length - 1] - m[0], 1, true)], ["High - low, ticks", num(Math.max(...m) - Math.min(...m), 1)], ["Volatility, ticks/\u221as", num(sd(d), 2)], ["Average spread, ticks", num(mean(cut("spread")), 2)], ["Average depth, 5 levels", q.size(mean(cut("bq5")) + mean(cut("aq5")))],
      ["Bought", q.size(buy)], ["Sold", q.size(sell)], ["Trade imbalance", num((buy - sell) / (buy + sell || 1), 2, true)], ["Trades", num(sum(cut("n_buy")) + sum(cut("n_sell")), 0)], ["Orders added", num(sum(cut("n_add")), 0)], ["Orders cancelled", num(sum(cut("n_cancel")), 0)], ["Cancel/add ratio", num(sum(cut("n_cancel")) / (sum(cut("n_add")) || 1), 2)], ["Average order flow imbalance", num(mean(cut("ofi")), 2, true)]];
    if (r) { const f0 = r.fills(a), f1 = r.fills(b), k = range(f1 - f0, i => i + f0).filter(i => r.f_maker[i]); out.push(["Our passive fills", String(k.length)], ["Our P&L change", usd(r.net(b, q.mid(b)) - r.net(a, q.mid(a)))], ["Position at start, end", `${q.size(r.position(a))} \u2192 ${q.size(r.position(b))}`], ["Fill value after 1 s, ticks", k.length ? num(sum(k.map(i => QL.after(i, 1000) * r.f_qty[i])) / sum(k.map(i => r.f_qty[i])), 2, true) : "no fills"]); }
    return out;
  };
  P.region = {
    title: "Selected region", deps: ["region", "exp", "view"], note: "Drag across any time chart to select a region. Without a selection the visible window is used.", csv: () => "measure,value\n" + QL.regionStats(S.region || q.view()).map(r => r.map(x => `"${x}"`).join(",")).join("\n"),
    draw(b) { b.innerHTML = `<dl class="kv">${QL.regionStats(S.region || q.view()).map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>`; },
  };
})();
