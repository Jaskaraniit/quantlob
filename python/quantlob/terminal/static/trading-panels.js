// @ts-check
"use strict";
// Screens about our own trading: quotes, queue position, fills, latency, adverse selection, inventory, P&L.

(() => {
  const { S, D, C, num, short, pct, usd, clock, esc, span, set, touch, $, $$, range, upper, sum, mean, sd, sorted, quantile, sign, key, q, series } = QL;
  const P = QL.panels, SEC = 1e9, STATUS = QL.Run.STATUS, REASON = QL.Run.REASON;
  const qs = () => S.meta.instrument.qty_scale;
  const kv = (rows, cls = "") => `<dl class="kv ${cls}">${rows.filter(Boolean).map(([k, v, c]) => `<div><dt>${esc(k)}</dt><dd class="${c || ""}">${v == null ? "n/a" : esc(v)}</dd></div>`).join("")}</dl>`;
  QL.kv = kv;
  const R = () => D.exp;
  const passive = r => r.passive ||= range(r.nO).filter(i => !r.o_aggr[i] && r.o_status[i] !== 3 && !isNaN(r.o_arrive[i]));
  /** Passive fills that count now: all of them, or those of the chosen market regime (see rgFilter). */
  const makers = r => { const k = JSON.stringify(QL.regime || {}); if (r.makersAt !== k) { r.makersAt = k; r.makers = range(r.nF).filter(i => r.f_maker[i] && QL.inRegime(r.f_t[i])); } return r.makers; };

  // ---------------------------------------------------------------- regimes
  /** Chosen regime: { vol: true, trend: false, ... }, true = the high state. Empty: no filter. */
  QL.regime = {};
  QL.minuteState = (k, i) => { const v = D.session["min_" + k][i]; return isFinite(v) ? v > D.session.regime_thresholds[k] : null; };
  QL.inRegimeMinute = i => Object.entries(QL.regime).every(([k, v]) => QL.minuteState(k, i) === v);
  QL.inRegime = t => QL.inRegimeMinute(Math.min(D.session.min_vol.length - 1, Math.floor(t / 6e10)));
  /** Shaded minutes of the chosen regime, for every time chart. */
  QL.regimeBands = () => { if (!Object.keys(QL.regime).length) return null; const n = D.session.min_vol.length, from = [], to = []; for (let i = 0; i < n; i++) if (QL.inRegimeMinute(i)) { if (to.length && to[to.length - 1] === i * 6e10) to[to.length - 1] = (i + 1) * 6e10; else { from.push(i * 6e10); to.push((i + 1) * 6e10); } } return { type: "span", from, to, color: C.panel2, quiet: true, back: true }; };
  const RNAME = { vol: ["high volatility", "low volatility"], trend: ["trending", "mean reverting"], depth: ["high liquidity", "low liquidity"], spread: ["wide spread", "tight spread"] };
  QL.regimeText = () => Object.entries(QL.regime).map(([k, v]) => RNAME[k][v ? 0 : 1]).join(", ");
  const only = t => { const x = QL.regimeText(); return x ? `Only in: ${x}. ${t}` : t; };

  // ------------------------------------------------------------- selection
  /** The order all detail panels talk about: the selected one, else the newest resting one, else the last decision. */
  QL.focus = () => { const r = R(); if (!r || !r.nO) return -1; if (S.order >= 0 && S.order < r.nO) return S.order; const l = r.live(S.t + 1); return l.length ? l[0] : Math.max(0, r.decision(S.t)); };
  QL.pickOrder = i => { const r = R(); set({ order: i, fill: -1 }); QL.seek(isNaN(r.o_arrive[i]) ? r.o_decide[i] : r.o_arrive[i] + 1); };
  QL.pickFill = f => { const r = R(); set({ fill: f, order: r.f_order[f] }); QL.seek(r.f_t[f]); };
  const focusFill = () => { const r = R(); if (!r) return -1; if (S.fill >= 0 && S.fill < r.nF) return S.fill; const o = r.byOrder.get(S.order); if (o) return o[0]; if (S.order >= 0 && S.order < r.nO && S.route === "fills") return -1; const n = r.fills(S.t), k = n ? n - 1 : r.nF ? 0 : -1; return k >= 0 && D.market && !D.market.covers(r.f_t[k]) && n < r.nF && D.market.covers(r.f_t[n]) ? n : k; };

  QL.focusFill = focusFill;

  // --------------------------------------------------------------- blotters
  P.ordersBlotter = {
    title: "Our orders", deps: ["t", "exp", "order", "of"], need: "exp",
    tools: `<span class="seg" data-r="of"><button data-f="all" class="on">All</button><button data-f="live">Resting now</button><button data-f="hit">Filled</button><button data-f="rej">Rejected</button><button data-f="aggr">Aggressive</button></span>`,
    mount(b, api) {
      api.f = "all";
      $("[data-r=of]", api.root).onclick = e => { const f = e.target.dataset.f; if (!f) return; api.f = f; api.rows = null; $$("[data-r=of] button", api.root).forEach(x => x.classList.toggle("on", x === e.target)); api.draw(); };
      const r = i => R();
      api.table = QL.table(b, {
        cols: [["#", i => String(i)], ["Decided", i => clock(r().o_decide[i], 6), "l"], ["Side", i => r().o_side[i] > 0 ? "BUY" : "SELL", "c"], ["Price", i => q.px(r().o_px[i])], ["Size", i => q.raw(r().o_qty[i])], ["Filled", i => r().o_done[i] ? q.raw(r().o_done[i]) : ""], ["Outcome", i => STATUS[r().o_status[i]], "l"], ["Queue at entry", i => r().o_aggr[i] ? "" : q.raw(r().o_ahead0[i])],
          ["Traded ahead", i => r().o_exec[i] ? q.raw(r().o_exec[i]) : ""], ["Cancelled ahead", i => r().o_cancel[i] ? q.raw(r().o_cancel[i]) : ""], ["To exchange", i => span(r().o_arrive[i] - r().o_decide[i])], ["Rested", i => span(r().o_end[i] - r().o_arrive[i])], ["P(fill 10 s)", i => pct(r().o_pfill[i], 0)], ["Inventory then", i => q.raw(r().o_pos[i])]],
        cls: i => (r().o_side[i] > 0 ? "buy" : "sell") + (i === S.order ? " on" : "") + (r().o_status[i] === 3 ? " off" : ""), pick: i => QL.pickOrder(i), newest: true, name: "orders",
      });
    },
    draw(b, api) {
      const r = R(), k = api.f;
      if (k === "live") return api.table.show(r.live(S.t + 1), 1e9);
      if (!api.rows || api.of !== r) { api.of = r; api.rows = range(r.nO).filter(i => k === "all" || (k === "hit" ? r.o_done[i] > 0 : k === "rej" ? r.o_status[i] === 3 : r.o_aggr[i])); api.t = Float64Array.from(api.rows, i => r.o_decide[i]); }
      api.table.show(api.rows, upper(api.t, S.t));
    },
  };
  /** Net P&L contribution of one fill. */
  const worth = f => { const r = R(); return r.p_spread[f] + r.p_slip[f] + r.p_adverse[f] + r.p_inventory[f] + r.p_fee[f] + r.p_impact[f]; };
  P.fillsBlotter = {
    title: "Our fills", deps: ["t", "exp", "fill", "region"], need: "exp", note: "Select a fill to move every screen to that moment. P&L is its contribution to the session's net result.",
    tools: `<label class="chk"><input type="checkbox" data-r="all" checked> whole session</label>`,
    mount(b, api) {
      const r = () => R();
      $("[data-r=all]", api.root).onchange = () => api.draw();
      api.table = QL.table(b, { cols: [["Time", f => clock(r().f_t[f], 6), "l"], ["Side", f => r().f_side[f] > 0 ? "BUY" : "SELL", "c"], ["Price", f => q.px(r().f_px[f])], ["Size", f => q.raw(r().f_qty[f])], ["How", f => REASON[r().f_reason[f]], "l"], ["Waited", f => span(r().f_age[f])], ["Queue at entry", f => q.raw(r().o_ahead0[r().f_order[f]])], ["Edge at fill", f => num(r().f_side[f] * (r().f_mid0[f] - r().f_px[f]), 2, true)], ["After 100 ms", f => num(QL.after(f, 100), 2, true)], ["After 1 s", f => num(QL.after(f, 1000), 2, true)], ["After 10 s", f => num(QL.after(f, 10000), 2, true)], ["P&L", f => usd(worth(f), 3)], ["Position", f => q.raw(r().f_pos[f])]],
        cls: f => (r().f_side[f] > 0 ? "buy" : "sell") + (f === S.fill ? " on" : ""), pick: f => QL.pickFill(f), name: "fills" });
    },
    draw(b, api) { const r = R(); if (api.of !== r) { api.of = r; api.rows = range(r.nF); } api.table.show(api.rows, $("[data-r=all]", api.root).checked ? r.nF : r.fills(S.t)); },
  };
  P.execStats = {
    title: "Execution summary", deps: ["exp"], need: "exp",
    draw(b) {
      const m = R().card.results, s = R().card.stats, sc = v => q.size(v);
      b.innerHTML = kv([["Quotes accepted", num(m.quotes, 0)], ["Passive fills", num(m.maker_fills, 0)], ["Fill rate", pct(m.fill_rate, 2)], ["Partly filled", pct(m.partial_fill_rate, 2)], ["Cancelled", pct(m.cancel_rate)], ["Rejected, would have crossed", pct(m.reject_rate)], ["Cancels that came too late", num(m.late_cancels, 0)], ["Median time to fill", m.time_to_fill_median_s == null ? "n/a" : span(m.time_to_fill_median_s * 1e9)], ["Median quote life", span((m.quote_life_median_s || 0) * 1e9)],
        ["Queue at entry, all quotes", sc(m.queue_ahead_all)], ["Queue at entry, filled ones", sc(m.queue_ahead_filled)], ["Volume traded", sc(m.volume)], ["Share of market volume", pct(m.participation, 2)], ["Volume from quotes inside the spread", pct(m.improving_quote_share)], ["Decisions", num(s.decisions, 0)], ["Latency cost", usd(-m.latency_cost, 2)]]);
    },
  };
  P.fillReasons = { title: "How fills happened", deps: ["exp"], need: "exp", note: "Share of passive volume.", chart: () => { const f = R().card.results.fill_reasons || {}, k = Object.keys(f); return k.length && R().nF ? { x: { kind: "num", min: 0, max: 1, fmt: v => pct(v, 0) }, y: { cats: k.map(x => x.replace("_", " ")), min: -0.5, max: k.length - 0.5 }, fixed: true, marks: [{ type: "rows", v: k.map(x => f[x]), color: C.s1, tip: i => `<b>${pct(f[k[i]])}</b> ${esc(k[i].replace("_", " "))}` }] } : null; }, why: () => "No passive fills in this run" };

  // --------------------------------------------------------- queue position
  /** Queue in front of and behind order i after every event at its price, replayed from the recorded book. */
  QL.queuePath = i => {
    const r = R(), key = "qp" + i;
    if (!D.market || !D.market.covers(r.o_arrive[i])) return null;
    const cache = r.paths ||= new Map();
    if (cache.has(key)) return cache.get(key);
    const joined = D.market.at(r.o_arrive[i]), end = D.market.at(isNaN(r.o_end[i]) ? D.market.info.b : r.o_end[i]), c = D.market.cursor.go(joined), s = r.o_side[i] > 0 ? 0 : 1, p = r.o_px[i], mine = joined * 1024 + 512, e = D.market.ev, w = D.market.place(c, s, p, joined);
    let ahead = w.ahead, behind = w.behind, traded = 0, gone = 0;
    const out = { t: [r.o_arrive[i]], ahead: [ahead], behind: [behind], traded: [0], gone: [0], ev: [-1] };
    while (c.k < end) {
      const k = c.k, y = e.type[k], own = e.ok[k] && y >= 2 && y <= 4, ref = e.ref[k], hit = own ? c.os[ref] === s && c.opx[ref] === p : y === 1 && e.ok[k] && (e.side[k] > 0 ? 0 : 1) === s && e.px[k] === p, before = hit && own ? [c.oq[ref], c.seq[ref] < mine] : null;
      c.step();
      if (!hit) continue;
      const n = D.market.place(c, s, p, joined);
      if (before && before[1]) { const d = ahead - n.ahead; if (d > 0) y === 4 ? traded += d : gone += d; }
      ahead = n.ahead; behind = n.behind;
      out.t.push(e.t[k]); out.ahead.push(ahead); out.behind.push(behind); out.traded.push(traded); out.gone.push(gone); out.ev.push(k);
      if (out.t.length > 60000) break;
    }
    cache.set(key, out);
    return out;
  };
  const queueNow = i => { const r = R(), p = QL.queuePath(i); if (!p) return null; const j = Math.max(0, upper(p.t, S.t) - 1), t = Math.min(Math.max(S.t, r.o_arrive[i]), isNaN(r.o_end[i]) ? Infinity : r.o_end[i]); return { ahead: p.ahead[j], behind: p.behind[j], traded: p.traded[j], gone: p.gone[j], left: r.left(i, S.t), waited: (t - r.o_arrive[i]) / SEC, start: p.ahead[0], j, p }; };
  P.queueHero = {
    title: "Queue position", deps: ["t", "exp", "order", "fill"], need: "events", canvas: true, note: () => { const i = QL.focus(), r = R(); return i < 0 ? "" : `Order ${i}: ${r.o_side[i] > 0 ? "buy" : "sell"} ${q.raw(r.o_qty[i])} at ${q.px(r.o_px[i])}, ${STATUS[r.o_status[i]]}`; },
    why: () => "Pick one of our orders in the blotter, or press play",
    paint(g, W, H) {
      const i = QL.focus(), r = R();
      if (i < 0 || r.o_aggr[i]) return false;
      const n = queueNow(i);
      if (!n) return false;
      const c = D.market.main, s = r.o_side[i] > 0 ? 0 : 1, side = s ? C.ask : C.bid, scale = Math.max(n.start, n.ahead + n.left + n.behind, 1), X = v => v / scale * (W - 2), bar = Math.min(190, H * 0.36), y0 = 26;
      const inLine = S.t >= r.o_arrive[i] && !(S.t >= r.o_end[i]), w = inLine ? D.market.place(c, s, r.o_px[i], D.market.joined(r, i)) : null;
      g.textAlign = "left";
      const label = (t, x, y, col) => { g.font = QL.FONT(11); g.fillStyle = col; g.fillText(t, Math.min(x, W - g.measureText(t).width - 2), y); };
      // --- the queue now, order by order
      let x = 0;
      const cell = (v, col, a) => { const ww = X(v); g.globalAlpha = a; g.fillStyle = col; g.fillRect(x, y0, Math.max(0.5, ww - (ww > 3 ? 1 : 0)), bar); g.globalAlpha = 1; x += ww; };
      if (w) { for (const o of w.queue) if (o.seq < w.mine) cell(o.qty, side, 0.75); } else cell(n.ahead, side, 0.45);
      const xo = x, own = Math.max(8, X(n.left));
      g.fillStyle = C.ours; g.fillRect(xo, y0 - 5, own, bar + 10); x = xo + own;
      if (w) { for (const o of w.queue) if (o.seq >= w.mine) cell(o.qty, C.line2, 1); } else cell(n.behind, C.line2, 0.7);
      label(`AHEAD ${q.raw(n.ahead)}`, 0, y0 - 11, C.ink2); g.font = QL.FONT(11); const to = `OURS ${q.raw(n.left)}`, wo = g.measureText(to).width, tb = `BEHIND ${q.raw(n.behind)}`, wb = g.measureText(tb).width, left = xo + own + 10 + wo + (n.behind ? wb + 16 : 0) > W; label(to, left ? Math.min(Math.max(120, xo - wo - 6), W - (n.behind ? wb + 16 : 0) - wo - 4) : xo + own + 6, y0 - 11, C.ours); if (n.behind) label(tb, W - wb - 2, y0 - 11, C.ink2);
      // --- where the initial queue went
      const y1 = y0 + bar + 38, h1 = Math.min(100, H * 0.2);
      x = 0;
      const part = (v, col, a = 1) => { const ww = X(v); g.globalAlpha = a; g.fillStyle = col; g.fillRect(x, y1, Math.max(0, ww - 1), h1); g.globalAlpha = 1; x += ww; };
      part(n.traded, C.ink2); part(n.gone, C.s5, 0.8); part(n.ahead, side, 0.45);
      g.strokeStyle = C.ink3; g.setLineDash([3, 3]); g.beginPath(); g.rect(0.5, y1 - 2.5, X(n.start), h1 + 5); g.stroke(); g.setLineDash([]);
      label("The queue we joined: ", 0, y1 - 8, C.ink3);
      let lx = 0; const ly = y1 + h1 + 16;
      for (const [t, col] of [[`traded ${q.raw(n.traded)}`, C.ink2], [`cancelled ${q.raw(n.gone)}`, C.s5], [`still ahead ${q.raw(n.ahead)}`, side]]) { g.fillStyle = col; g.fillRect(lx, ly - 8, 9, 9); label(t, lx + 14, ly, C.ink2); lx += g.measureText(t).width + 34; }
      return true;
    },
  };
  P.queueFacts = {
    title: "Queue facts", deps: ["t", "exp", "order", "fill"], need: "events",
    draw(b) {
      const i = QL.focus(), r = R(), n = i >= 0 && !r.o_aggr[i] ? queueNow(i) : null;
      if (!n) { b.innerHTML = `<p class="empty">Pick one of our orders</p>`; return; }
      const rate = n.waited > 0 ? (n.traded + n.gone) / n.waited : 0, eta = n.left <= 0 ? 0 : rate > 0 ? (n.ahead + n.left) / rate : Infinity, pf = r.o_pfill[i];
      b.innerHTML = kv([["Queue when we joined", q.raw(n.start)], ["Queue ahead now", q.raw(n.ahead)], ["Traded ahead", q.raw(n.traded)], ["Cancelled ahead", q.raw(n.gone)], ["Queue behind", q.raw(n.behind)], ["Progress through the queue", n.start ? pct(1 - Math.min(n.ahead, n.start) / n.start) : "first in line"], ["Time in line", span(n.waited * SEC)], ["Depletion rate, per s", q.raw(rate)], ["Estimated time to fill", n.left <= 0 ? "filled" : isFinite(eta) ? span(eta * SEC) : "no movement yet"], ["P(fill within 10 s), at entry", pct(pf)], ["Expected fill, at entry", isFinite(pf) ? q.raw(pf * r.o_qty[i]) : "n/a"], ["Size left", q.raw(n.left)]]) +
        `<p class="fine">Position is exact for order-level data. Time to fill extrapolates the pace so far; the probability is the calibrated model's forecast when the order joined.</p>`;
    },
  };
  P.queueChart = {
    title: "Queue ahead over the life of the order", deps: ["exp", "order", "fill", "t"], need: "events",
    chart: () => {
      const i = QL.focus(), r = R(); if (i < 0 || r.o_aggr[i]) return null;
      const p = QL.queuePath(i); if (!p) return null;
      const t = p.t.map(v => (v - r.o_arrive[i]) / 1e6), end = ((isNaN(r.o_end[i]) ? p.t[p.t.length - 1] : r.o_end[i]) - r.o_arrive[i]) / 1e6, u = v => [...v, v[v.length - 1]].map(z => z / qs()), x = [...t, end], fl = (r.byOrder.get(i) || []).map(f => (r.f_t[f] - r.o_arrive[i]) / 1e6), now = (S.t - r.o_arrive[i]) / 1e6;
      return { x: { kind: "num", label: "ms since the order reached the exchange", unit: "ms" }, y: { label: q.unit + "s", zero: true, tip: v => q.size(v) }, pickAt: v => QL.seek(r.o_arrive[i] + v * 1e6),
        marks: [{ type: "area", step: true, x, y: u(p.ahead), color: r.o_side[i] > 0 ? C.bid : C.ask }, { type: "line", step: true, name: "Ahead", x, y: u(p.ahead), color: r.o_side[i] > 0 ? C.bid : C.ask }, { type: "line", step: true, name: "Behind", x, y: u(p.behind), color: C.ink3 }, { type: "line", step: true, name: "Traded ahead", x, y: u(p.traded), color: C.ink2, dash: [4, 2] }, { type: "line", step: true, name: "Cancelled ahead", x, y: u(p.gone), color: C.s5, dash: [4, 2] },
          fl.length && { type: "vline", x: fl, color: C.ours, tag: "fill" }, now >= 0 && now <= end && { type: "vline", x: [now], color: C.cursor, free: true }] };
    }, why: () => "Pick one of our passive orders",
  };
  P.fillCalib = { title: "Fill probability: forecast against outcome", deps: ["market"], note: () => `Unseen orders, 10-second horizon. Skill against always predicting the average: ${num(D.doc.shadow.fill.skill, 3)}.`, chart: () => { const r = D.doc.shadow.fill.rows, x = r.map(v => v.predicted); return { x: { kind: "num", label: "forecast", fmt: v => pct(v, 0) }, y: { label: "filled", fmt: v => pct(v, 0) }, fixed: true, marks: [{ type: "line", name: "Perfect forecast", x: [Math.min(...x), Math.max(...x)], y: [Math.min(...x), Math.max(...x)], color: C.ink3, dash: [4, 3], quiet: true }, { type: "band", name: "95% interval", x, lo: r.map(v => v.lo), hi: r.map(v => v.hi), color: C.model }, { type: "line", name: "Outcome", x, y: r.map(v => v.actual), color: C.model, points: 3 }] }; } };
  P.queueValue = { title: "What a place in the queue is worth", deps: ["market"], note: () => D.doc.queue_value.note + ". Development data.", chart: () => { const r = D.doc.queue_value.rows, x = r.map((_, i) => i); return { x: { kind: "cat", cats: r.map(v => pct(v.place, 0)), label: "share of the queue ahead of us when we join" }, y: { label: `net ticks per ${q.unit} after ${D.doc.queue_value.mark_s} s`, zero: true }, marks: [{ type: "band", name: "95% interval", x, lo: r.map(v => v.net_lo), hi: r.map(v => v.net_hi), color: C.model }, { type: "line", name: "Net edge per fill", x, y: r.map(v => v.net_ticks), color: C.model, points: 3 }, { type: "hline", y: 0, color: C.ink3 }] }; } };
  P.realOrders = { title: "Checked against real orders", deps: ["market"], note: "A virtual order was placed directly behind each of these real orders.", draw(b) { const r = D.doc.real_orders, e = r.edge?.["1s"], ci = v => v ? `${num(v[0])} (${num(v[1])} to ${num(v[2])})` : "n/a"; b.innerHTML = kv([["Real orders followed", num(r.n, 0)], ["Of these, traded", num(r.real_executed, 0)], ["Virtual order filled while the real one ahead still waited", num(r.filled_before_order_ahead_by_queue, 0)], ["Real one traded: virtual one filled at once", pct(r.probe_filled_within_0ms)], ["Real one traded: virtual one filled within 1 s", pct(r.probe_filled_within_1s)], ["Ticks after 1 s, real orders", ci(e?.real)], ["Ticks after 1 s, virtual orders", ci(e?.virtual)]]); } };
  P.aheadHist = { title: "Queue at entry: filled against unfilled", deps: ["exp"], need: "exp", chart: () => { const r = R(), p = passive(r), a = p.filter(i => r.o_done[i] > 0).map(i => r.o_ahead0[i] / qs()), b = p.filter(i => !r.o_done[i]).map(i => r.o_ahead0[i] / qs()); if (!a.length) return null; const ecdf = v => { const s = sorted(v); return { x: Float64Array.from(s), y: Float64Array.from(s, (_, i) => (i + 1) / s.length) }; }; const far = quantile(sorted([...a, ...b]), 0.98); return { x: { kind: "num", label: `${q.unit}s ahead at entry, up to the 98% largest`, min: 0, max: far || undefined }, y: { label: "share of orders", min: 0, max: 1, fmt: v => pct(v, 0) }, marks: [{ type: "line", step: true, name: `Filled (${a.length})`, ...ecdf(a), color: C.ours }, { type: "line", step: true, name: `Never filled (${b.length})`, ...ecdf(b), color: C.s1 }] }; }, why: () => "No passive fills in this run" };
  P.waitHist = { title: "Time to fill", deps: ["exp"], need: "exp", chart: () => { const r = R(), v = makers(r).map(f => Math.max(0.01, r.f_age[f] / 1e6)); return v.length > 2 ? hist(v, { log: true, label: "ms in line before the fill", color: C.ours }) : null; }, why: () => "Fewer than three passive fills" };

  /** Histogram as a chart spec. */
  function hist(v, o = {}) {
    const s = sorted(v.filter(isFinite)), n = o.n || Math.min(40, Math.max(8, Math.ceil(Math.sqrt(s.length) * 2))), lo = o.lo ?? quantile(s, o.trim ?? 0), hi = o.hi ?? quantile(s, 1 - (o.trim ?? 0)), L = o.log ? x => Math.log10(x) : x => x, E = o.log ? x => 10 ** x : x => x, a = L(lo), b = L(hi) === L(lo) ? L(lo) + 1 : L(hi), h = new Float64Array(n);
    for (const x of s) if (x >= lo && x <= hi) h[Math.min(n - 1, Math.max(0, Math.floor((L(x) - a) / (b - a) * n)))]++;
    const e = range(n + 1, i => E(a + (b - a) * i / n)), mid = range(n, i => o.log ? Math.sqrt(e[i] * e[i + 1]) : (e[i] + e[i + 1]) / 2);
    const main = o.log ? [{ type: "line", step: true, x: e.slice(0, -1), y: h, color: o.color || C.s1, name: o.name || "Count" }, { type: "area", step: true, x: e.slice(0, -1), y: h, color: o.color || C.s1 }] : [{ type: "bars", x: mid, y: h, width: e[1] - e[0], color: o.colorOf ? i => o.colorOf(mid[i]) : o.color || C.s1, name: o.name || "Count", tip: i => `<b>${num(h[i], 0)}</b> between ${num(e[i], o.dp ?? 2)} and ${num(e[i + 1], o.dp ?? 2)}` }];
    return { x: { kind: o.log ? "log" : "num", label: o.label, floor: lo * 0.9 || 1e-9 }, y: { label: o.ylabel || "count", zero: true }, marks: [...main, ...(o.marks || [])] };
  }
  QL.hist = hist;

  // ------------------------------------------------------- life of one fill
  P.trace = {
    title: "Life of a fill", deps: ["exp", "fill", "order", "t"], need: "exp", note: "From the decision to its share of the P&L. Pick any fill in a chart or in the blotter.",
    draw(b) {
      const r = R(), f = focusFill();
      if (f < 0) { b.innerHTML = `<p class="empty">This run has no fills</p>`; return; }
      const i = r.f_order[f], sd_ = r.f_side[f], t0 = r.o_decide[i], step = (n, t, big, small, cls = "") => `<li class="${cls}"><span>${n}</span><time>${t == null ? "" : clock(t, 6)}</time><b>${big}</b><small>${small}</small></li>`, d = t => "+" + span(t - t0), after = QL.after(f, 1000), w = worth(f), aggr = !r.f_maker[f];
      const why = aggr ? "Position closed at market because quoting had stopped" : `reservation ${q.px(r.o_res[i], 2)}, half spread ${num(r.o_half[i], 2)} ticks`;
      b.innerHTML = `<ol class="trace">` +
        step("Decision", t0, `${sd_ > 0 ? "Buy" : "Sell"} ${q.raw(r.o_qty[i])} at ${aggr ? "market" : q.px(r.o_px[i])}`, `${why}; inventory ${q.raw(r.o_pos[i])}`) +
        step("Sent", r.o_send[i], d(r.o_send[i]), "feed and decision delay") + step("At the exchange", r.o_arrive[i], d(r.o_arrive[i]), `network and gateway; the mid had moved ${num(r.o_mid2[i] - r.o_mid[i], 1, true)} ticks`) +
        (aggr ? "" : step("Joined the queue", r.o_arrive[i], `${q.raw(r.o_ahead0[i])} ahead`, `${["behind the touch", "at the touch", "improved the touch"][r.o_join[i]]}; forecast ${pct(r.o_pfill[i], 0)} to fill in 10 s`) + step("Waited", null, span(r.f_age[f]), `${q.raw(r.o_exec[i])} traded and ${q.raw(r.o_cancel[i])} cancelled in front of it`)) +
        step("Filled", r.f_t[f], `${q.raw(r.f_qty[f])} at ${q.px(r.f_px[f])}`, `${REASON[r.f_reason[f]]}; ${num(sd_ * (r.f_mid0[f] - r.f_px[f]), 2, true)} ticks from the mid`, "hit") +
        step("One second later", r.f_t[f] + SEC, `${num(after, 2, true)} ticks`, after < 0 ? "the price moved through us: adverse selection" : "still worth more than we paid", after < 0 ? "bad" : "good") +
        step("Share of net P&L", null, usd(w, 3), `valued to the end of the session, so buys and sells offset; spread ${usd(r.p_spread[f] + r.p_slip[f], 3)}, adverse ${usd(r.p_adverse[f], 3)}, inventory ${usd(r.p_inventory[f], 3)}, fees ${usd(r.p_fee[f], 3)}, impact ${usd(r.p_impact[f], 3)}`, w < 0 ? "bad" : "good") + `</ol>`;
    },
  };
  P.around = {
    title: "Price around the fill", deps: ["exp", "fill", "order"], need: "events", note: "Event-level best bid and ask from one second before the decision to two seconds after the fill.",
    chart: () => {
      const r = R(), f = focusFill(); if (f < 0) return null;
      const i = r.f_order[f], a = Math.max(D.market.info.a, r.o_decide[i] - SEC), b = Math.min(D.market.info.b, r.f_t[f] + 2.2 * SEC); if (!D.market.covers(r.f_t[f])) return null;
      const from = Math.max(a, r.f_t[f] - 30 * SEC), p = D.market.path(from, b), x = p.t.map(t => (t - r.f_t[f]) / 1e6), rel = t => (t - r.f_t[f]) / 1e6;
      return { x: { kind: "num", label: "ms relative to the fill", unit: "ms" }, y: { label: "price", int: true, fmt: v => q.px(v) }, pickAt: v => QL.seek(r.f_t[f] + v * 1e6), marks: [{ type: "line", step: true, name: "Best bid", x, y: p.bid, color: C.bid }, { type: "line", step: true, name: "Best ask", x, y: p.ask, color: C.ask }, r.f_maker[f] && { type: "line", name: "Our order", x: [Math.max(rel(from), rel(r.o_arrive[i])), 0], y: [r.f_px[f], r.f_px[f]], color: C.ours, w: 2, quiet: true }, { type: "dots", name: "Fill", x: [0], y: [r.f_px[f]], r: 6, shape: r.f_side[f] > 0 ? "up" : "dn", color: C.ours, tip: () => QL.fillTip(f) }, { type: "vline", x: [rel(r.o_decide[i]), rel(r.o_arrive[i]), 1000].filter(v => v >= rel(from)), color: C.ink3, dash: [3, 3], tag: k => [rel(r.o_decide[i]), rel(r.o_arrive[i]), 1000].map((v, z) => ({ v, t: ["decision", "arrival", "+1 s"][z] })).filter(x => x.v >= rel(from))[k]?.t }] };
    }, why: () => S.fill < 0 && S.order >= 0 ? "This order was never filled" : "No event data for this fill",
  };

  // ---------------------------------------------------------------- latency
  QL.lat = { i: null, src: "validation" };
  const latRows = () => { const lab = D.doc.lab?.sensitivity.latency, f = R()?.card.strategy || D.doc.primary; return QL.lat.src === "test" || !lab ? D.doc.test.latency.rows.map(r => ({ x: r.latency_ms, ...r })) : lab[f]; };
  const latIndex = () => { const r = latRows(); if (QL.lat.i == null || QL.lat.i >= r.length) QL.lat.i = Math.max(0, r.findIndex(v => v.x === D.doc.latency_ms)); return QL.lat.i; };
  P.latControl = {
    title: "Latency", deps: ["exp", "market", "lat"], need: "exp", note: "Full engine re-runs at every setting, from market event to order at the exchange. Between settings nothing is interpolated.",
    tools: `<span class="seg" data-r="src"><button data-s="validation" class="on">Development data, 20 settings</button><button data-s="test">Locked test, 12 settings</button></span>`,
    mount(b, api) {
      b.innerHTML = `<div class="lat"><input type="range" min="0" step="1" aria-label="Latency"><output></output><div class="tiles"></div></div>`;
      $("input", b).oninput = e => { QL.lat.i = +e.target.value; touch("lat"); };
      $("[data-r=src]", api.root).onclick = e => { const s = e.target.dataset.s; if (!s) return; QL.lat.src = s; QL.lat.i = null; $$("[data-r=src] button", api.root).forEach(x => x.classList.toggle("on", x === e.target)); touch("lat"); };
    },
    draw(b) {
      const rows = latRows(), i = latIndex(), r = rows[i], z = rows[Math.max(0, rows.findIndex(v => v.x === D.doc.latency_ms))], inp = $("input", b), d = (k, f) => r === z ? "" : ` (${f(r[k] - z[k])})`;
      inp.max = rows.length - 1; inp.value = i; $("output", b).textContent = `${r.x} ms`;
      const T = [["Net P&L", usd(r.pnl_net), r.pnl_net, d("pnl_net", v => usd(v))], ["Session Sharpe", num(r.sharpe_session), r.sharpe_session, `${num(r.sharpe_lo)} to ${num(r.sharpe_hi)}`], ["Fill rate", pct(r.fill_rate, 2), 0, `${r.maker_fills} fills`], ["Adverse selection, ticks", num(r.adverse_selection_ticks), r.adverse_selection_ticks, "first second"], ["Fill value after 1 s, ticks", num(r.realized_half_spread_ticks), r.realized_half_spread_ticks, "spread included"], ["Spread capture", usd(r.pnl_spread_capture), r.pnl_spread_capture, ""], ["Inventory risk", num(r.inventory_std, q.dp + 1), 0, "std of position"]];
      $(".tiles", b).innerHTML = T.map(([n, v, s, x]) => `<div><span>${n}</span><b class="${sign(s)}">${v}</b><small>${esc(x || "\u00a0")}</small></div>`).join("");
    },
  };
  const lx = { kind: "log", floor: 0.05, ticks: [0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 25, 50, 100, 250], fmt: v => v <= 0.05 ? "0" : String(v), label: "latency, ms", unit: "ms", tip: v => v <= 0.05 ? "0" : String(v) };
  const latChart = (title, y, get, o = {}) => ({ title, deps: ["exp", "market", "lat"], need: "exp", note: o.note, chart: () => { const r = latRows(), x = r.map(v => Math.max(0.05, v.x)); return { x: lx, y: { label: y, zero: o.zero, fmt: o.fmt }, pickAt: v => { QL.lat.i = r.reduce((a, z, j) => Math.abs(Math.log(Math.max(0.05, z.x) / v)) < Math.abs(Math.log(Math.max(0.05, r[a].x) / v)) ? j : a, 0); touch("lat"); }, fixed: true, marks: [...get(r, x), { type: "vline", x: [x[latIndex()]], color: C.cursor, free: true }, o.zero0 && { type: "hline", y: 0, color: C.ink3 }] }; } });
  P.latPnl = latChart("Latency frontier", "net P&L, USD", (r, x) => [{ type: "line", name: "Net P&L", x, y: r.map(v => v.pnl_net), color: C.ink, w: 2, points: 3, pointColor: i => r[i].pnl_net >= 0 ? C.pos : C.neg }, { type: "line", name: "Before fees and impact", x, y: r.map(v => v.pnl_gross), color: C.ink3, dash: [4, 3] }], { zero0: 1, note: () => { const n = QL.lat.src === "test" ? D.doc.test.latency.note : latRows()[0].note; return n[0].toUpperCase() + n.slice(1) + "."; } });
  P.latSharpe = latChart("Session Sharpe", "Sharpe", (r, x) => [{ type: "band", name: "95% interval", x, lo: r.map(v => v.sharpe_lo), hi: r.map(v => v.sharpe_hi), color: C.s1 }, { type: "line", name: "Sharpe", x, y: r.map(v => v.sharpe_session), color: C.s1, points: 2.5 }], { zero0: 1 });
  P.latFill = latChart("Fill rate", "share of quotes", (r, x) => [{ type: "line", name: "Fill rate", x, y: r.map(v => v.fill_rate), color: C.s1, points: 2.5, fmt: v => pct(v, 2) }], { zero: true, fmt: v => pct(v, 2) });
  P.latAdverse = latChart("Adverse selection", "ticks", (r, x) => [{ type: "line", name: "Mid move against us, 1 s", x, y: r.map(v => v.adverse_selection_ticks), color: C.neg, points: 2.5 }, { type: "line", name: "Fill value after 1 s", x, y: r.map(v => v.realized_half_spread_ticks), color: C.s3, points: 2.5 }], { zero0: 1 });
  P.latCapture = latChart("Where the P&L goes", "USD", (r, x) => [["Spread capture", "pnl_spread_capture", C.s1], ["Adverse selection", "pnl_adverse_selection", C.s2], ["Inventory", "pnl_inventory", C.s3], ["Fees or rebates", "pnl_fees", C.s4]].map(([name, k, color]) => ({ type: "line", name, x, y: r.map(v => v[k]), color, points: 2 })), { zero0: 1 });
  P.latInv = latChart("Inventory risk", "std of position", (r, x) => [{ type: "line", name: "Position std", x, y: r.map(v => v.inventory_std), color: C.s4, points: 2.5 }], { zero: true });
  P.pipeline = {
    title: "Latency pipeline of one order", deps: ["exp", "order", "fill", "t"], need: "exp", note: "MODEL ASSUMPTION: constant delay per leg (feed 40%, decision 10%, network 40%, exchange 10%). Ties go to the market.",
    draw(b) {
      const r = R(), i = QL.focus(); if (i < 0) { b.innerHTML = `<p class="empty">No orders</p>`; return; }
      const L = r.card.latency, t0 = r.o_decide[i], fl = r.o_fill[i], st = [["Market event", t0], ["We see it", t0 + L.feed_ns], ["Order leaves", r.o_send[i]], ["Reaches exchange", r.o_send[i] + L.network_ns], ["Live in the book", r.o_arrive[i]], isNaN(fl) ? ["Cancelled or closed", r.o_end[i]] : ["First fill", fl]].filter(x => !isNaN(x[1])), total = Math.max(1, st[Math.min(4, st.length - 1)][1] - t0);
      b.innerHTML = `<div class="pipe">${st.map(([n, t], k) => `<div class="${k > 4 ? "late" : ""}"><time>${clock(t, 6)}</time><b>${n}</b><small>+${span(t - t0)}</small></div>${k < st.length - 1 ? `<i style="flex:${k < 4 ? Math.max(0.35, (st[k + 1][1] - t) / total * 4) : 1.2}"><u>${span(st[k + 1][1] - t)}</u></i>` : ""}`).join("")}</div><p class="fine">Order ${i}, ${r.o_side[i] > 0 ? "buy" : "sell"} at ${q.px(r.o_px[i])}. While it travelled the mid moved ${num(r.o_mid2[i] - r.o_mid[i], 1, true)} ticks${r.o_status[i] === 3 ? "; it would have crossed the market on arrival, so the exchange rejected it" : ""}.</p>`;
    },
  };

  // ------------------------------------------------------ adverse selection
  QL.markH = 1000;
  /** Quantity-weighted markout curve with a bootstrap over one-minute blocks. Same definition as metrics.markouts. */
  function markouts(r, ids, ref) {
    const H = r.horizons_ms, n = H.length, out = { x: H, y: [], lo: [], hi: [], n: ids.length };
    if (!ids.length) return out;
    const blk = ids.map(f => Math.floor(r.f_t[f] / 6e10)), u = [...new Set(blk)], at = new Map(u.map((b, i) => [b, i])), rnd = QL.rng(7), draws = u.length > 1 ? range(300, () => { const w = new Float64Array(u.length); for (let i = 0; i < u.length; i++) w[Math.floor(rnd() * u.length)]++; return w; }) : null;
    for (let j = 0; j < n; j++) {
      const a = new Float64Array(u.length), w = new Float64Array(u.length);
      ids.forEach((f, k) => { const v = r.f_after[f * n + j]; if (isNaN(v)) return; const z = r.f_side[f] * (ref === "mid" ? v + r.f_px[f] - r.f_mid0[f] : v), i = at.get(blk[k]); a[i] += z * r.f_qty[f]; w[i] += r.f_qty[f]; });
      const W = sum(w); out.y.push(W ? sum(a) / W : NaN);
      if (!draws) { out.lo.push(NaN); out.hi.push(NaN); continue; }
      const b = sorted(draws.map(d => { let x = 0, y = 0; for (let i = 0; i < d.length; i++) { x += d[i] * a[i]; y += d[i] * w[i]; } return x / Math.max(y, 1e-12); }));
      out.lo.push(quantile(b, 0.025)); out.hi.push(quantile(b, 0.975));
    }
    return out;
  }
  QL.markouts = markouts;
  const hx = { kind: "log", floor: 1, ticks: [1, 10, 100, 1000, 10000], fmt: v => v < 1000 ? v + " ms" : v / 1000 + " s", label: "time after the fill" };
  const curveMarks = (list, band = true) => list.flatMap(([name, m, color]) => m.n ? [band && { type: "band", x: m.x, lo: m.lo, hi: m.hi, color, quiet: true, alpha: 0.13 }, { type: "line", name: `${name} (${m.n})`, x: m.x, y: m.y, color, points: 2.5 }] : []);
  const pickH = v => { const H = R().horizons_ms; QL.markH = H.reduce((a, h) => Math.abs(Math.log(h / v)) < Math.abs(Math.log(a / v)) ? h : a, H[0]); touch("markh"); };
  const hmark = () => ({ type: "vline", x: [QL.markH], color: C.cursor, free: true });
  const zero = { type: "hline", y: 0, color: C.ink3 };
  const mkPanel = (title, note, get, why) => ({ title, note: () => only(note), deps: ["exp", "markh", "regime"], need: "exp", why: () => why || "No passive fills in this run", chart: () => { const l = get(R()); return l.some(x => x[1].n) ? { x: hx, y: { label: `ticks per ${q.unit}` }, fixed: true, pickAt: pickH, marks: [...curveMarks(l), zero, hmark()] } : null; } });
  P.markCurve = mkPanel("Markout curve", "What a passive fill is worth after a while, spread included. Bands are 95% intervals from one-minute blocks. Click to choose the horizon for the panels below.", r => [["Fill value", markouts(r, makers(r)), C.ours], ["Mid move only", markouts(r, makers(r), "mid"), C.neg]]);
  P.markSides = mkPanel("Buys against sells", "Fill value, spread included.", r => [["Buys", markouts(r, makers(r).filter(f => r.f_side[f] > 0)), C.bid], ["Sells", markouts(r, makers(r).filter(f => r.f_side[f] < 0)), C.ask]]);
  P.markPassive = mkPanel("Passive against aggressive", "Aggressive orders pay the spread at once.", r => [["Passive", markouts(r, makers(r)), C.ours], ["Aggressive", markouts(r, range(r.nF).filter(f => !r.f_maker[f])), C.warn]], "No fills in this run");
  P.markReasons = mkPanel("By fill reason", "Queue fills against fills from trade-throughs and crossing orders.", r => [0, 1, 2, 3].map(k => [REASON[k], markouts(r, makers(r).filter(f => r.f_reason[f] === k)), [C.s1, C.s2, C.s3, C.s4][k]]).filter(x => x[1].n));
  const values = () => { const r = R(); return makers(r).map(f => [f, QL.after(f, QL.markH)]).filter(v => isFinite(v[1])); };
  const htext = () => QL.markH < 1000 ? QL.markH + " ms" : QL.markH / 1000 + " s";
  P.markHist = { title: "Distribution of fill values", deps: ["exp", "markh", "regime"], need: "exp", note: () => only(`Every passive fill, ${htext()} later.`), chart: () => { const v = values().map(x => x[1]); return v.length > 4 ? hist(v, { trim: 0.005, label: "ticks", colorOf: x => x >= 0 ? C.pos : C.neg, marks: [{ type: "vline", x: [mean(v)], tag: "mean", color: C.ink }] }) : null; }, why: () => "Fewer than five passive fills" };
  P.markEcdf = { title: "Cumulative distribution", deps: ["exp", "markh"], need: "exp", note: () => `Share of fills worth less than x after ${htext()}.`, chart: () => { const r = R(), v = values(), e = s => { const z = sorted(s); return { x: z, y: z.map((_, i) => (i + 1) / z.length) }; }; if (v.length < 5) return null; const b = v.filter(x => r.f_side[x[0]] > 0).map(x => x[1]), a = v.filter(x => r.f_side[x[0]] < 0).map(x => x[1]); return { x: { kind: "num", label: "ticks" }, y: { min: 0, max: 1, label: "share of fills", fmt: x => pct(x, 0) }, marks: [{ type: "line", step: true, name: "Buys", ...e(b), color: C.bid }, { type: "line", step: true, name: "Sells", ...e(a), color: C.ask }, { type: "vline", x: [0], color: C.ink3, dash: [4, 3] }] }; }, why: () => "Fewer than five passive fills" };
  P.markViolin = { title: "Spread of outcomes by horizon", deps: ["exp"], need: "exp", note: "Shapes show where fills end up; the bar is the median.", chart: () => { const r = R(), H = r.horizons_ms, m = makers(r); if (m.length < 5) return null; return { x: { kind: "cat", cats: H.map(h => h < 1000 ? h + "ms" : h / 1000 + "s") }, y: { label: "ticks" }, marks: [{ type: "violin", name: "Fill value", data: H.map((_, j) => m.map(f => r.f_side[f] * r.f_after[f * H.length + j]).filter(isFinite)), color: C.model, tip: i => { const v = sorted(m.map(f => r.f_side[f] * r.f_after[f * H.length + i]).filter(isFinite)); return `<b>${num(quantile(v, 0.5))}</b> median, ${num(quantile(v, 0.05))} to ${num(quantile(v, 0.95))} covers 90%`; } }, zero] }; }, why: () => "Fewer than five passive fills" };
  P.markScatter = {
    title: "What bad fills have in common", deps: ["exp", "markh", "mx"], need: "exp", note: () => `Fill value after ${htext()} against what was known when the order was sent. Click a dot to open the fill.`,
    tools: `<label>Against <select data-r="mx"><option value="imb">book imbalance towards us</option><option value="wait">time in line, ms</option><option value="ahead">queue at entry</option><option value="spread">spread, ticks</option><option value="sigma">volatility</option><option value="pfill">fill forecast</option></select></label>`,
    mount(b, api) { api.sel = $("[data-r=mx]", api.root); api.sel.onchange = () => touch("mx"); },
    chart: api => { const r = R(), k = api.sel.value, v = values(); if (v.length < 5) return null; const g = f => { const i = r.f_order[f]; return k === "imb" ? r.f_side[f] * r.o_imb[i] : k === "wait" ? Math.max(0.01, r.f_age[f] / 1e6) : k === "ahead" ? r.o_ahead0[i] / qs() : k === "spread" ? r.o_spread[i] : k === "sigma" ? r.o_sigma[i] : r.o_pfill[i]; }, x = v.map(z => g(z[0])), y = v.map(z => z[1]), mx = mean(x), my = mean(y), rho = sum(x.map((a, i) => (a - mx) * (y[i] - my))) / Math.sqrt(sum(x.map(a => (a - mx) ** 2)) * sum(y.map(a => (a - my) ** 2)) || 1); return { x: { kind: k === "wait" ? "log" : "num", floor: 0.01, label: `${api.sel.selectedOptions[0].text}   (correlation ${num(rho, 2, true)})` }, y: { label: "ticks" }, marks: [{ type: "dots", name: "Fills", x, y, r: 3, alpha: 0.8, color: i => y[i] >= 0 ? C.pos : C.neg, ring: i => v[i][0] === S.fill, tip: i => QL.fillTip(v[i][0]), pick: i => QL.pickFill(v[i][0]) }, zero] }; }, why: () => "Fewer than five passive fills",
  };
  P.spreadSplit = { title: "Spread decomposition", deps: ["exp"], need: "exp", note: () => `Ticks per ${q.unit} of passive volume.`, chart: () => { const m = R().card.results; if (m.half_spread_captured_ticks == null) return null; const r = R(), fee = sum(makers(r).map(f => r.p_fee[f])) / (m.volume || 1) / q.tick, c = ["Half spread earned", "Moved against us, 1 s", "Left after 1 s", "Fee or rebate", "Net, all costs"], v = [m.half_spread_captured_ticks, m.adverse_selection_ticks, m.realized_half_spread_ticks, fee, m.net_per_unit_ticks]; return { x: { kind: "cat", cats: c }, y: { label: "ticks", zero: true }, marks: [{ type: "bars", y: v, color: (i, x) => x >= 0 ? C.pos : C.neg, tag: i => num(v[i], 2, true), tip: i => `<b>${num(v[i], 3, true)}</b> ${c[i]}` }] }; }, why: () => "No passive fills in this run" };
  P.spreadFacts = { title: "Per fill, in ticks", deps: ["exp"], need: "exp", draw(b) { const m = R().card.results; b.innerHTML = kv([["Spread captured", num(m.half_spread_captured_ticks, 3, true)], ["Effective spread", num(m.effective_spread_ticks, 3)], ["Adverse selection, 1 s", num(m.adverse_selection_ticks, 3, true), sign(m.adverse_selection_ticks)], ["Realized half spread, 1 s", num(m.realized_half_spread_ticks, 3, true), sign(m.realized_half_spread_ticks)], ["Net execution value, all costs", num(m.net_per_unit_ticks, 3, true), sign(m.net_per_unit_ticks)], ["Share of the spread given back", m.half_spread_captured_ticks ? pct(-m.adverse_selection_ticks / m.half_spread_captured_ticks) : "n/a"]]); } };

  // --------------------------------------------------------------- strategy
  const terms = i => { const r = R(), w = r.contrib.length; return { mid: r.o_mid[i], signal: r.w_signal[i], skew: r.w_skew[i], base: r.w_base[i], vol: r.w_vol[i], flow: r.w_flow[i], target: r.w_target[i], parts: r.contrib.map((n, j) => [n, r.w_contrib[i * w + j]]) }; };
  const quoteOf = () => { const r = R(); let i = QL.focus(); if (S.order < 0) { i = r.decision(S.t); while (i > 0 && r.o_aggr[i]) i--; } return i; };
  const FEAT = QL.FEAT = { imb1: "Imbalance at the touch", imb5: "Imbalance, 5 levels", micro_dev: "Microprice minus mid", ofi_w0: "Order flow, 10 changes", ofi_w1: "Order flow, 50 changes", ofi_w2: "Order flow, 100 changes", ofi_w3: "Order flow, 500 changes", trade_imb_w0: "Trades, last 10", trade_imb_w1: "Trades, last 50", trade_imb_w2: "Trades, last 100", trade_imb_w3: "Trades, last 500", ret_fast: "Mid against 1 s average", ret_slow: "Mid against 30 s average", hawkes_imb: "Hawkes buy against sell" };
  const QNOTE = "One order has one side: the other side of the same decision is a separate order.";
  P.why = {
    title: "Why this quote?", deps: ["exp", "order", "fill", "t"], need: "exp", note: () => { const r = R(), i = quoteOf(); return i < 0 ? "" : `Order ${i}, decided ${clock(r.o_decide[i], 6)}. Ticks relative to the mid at the decision.`; },
    chart: () => {
      const r = R(), i = quoteOf(); if (i < 0 || r.o_aggr[i]) return null;
      const w = terms(i), s = r.o_side[i], steps = [["Mid", 0], ["Signal", w.signal], ["Inventory", w.skew], ["Base spread", -s * w.base], ["Volatility", -s * w.vol], w.flow ? ["Flow", -s * w.flow] : null].filter(Boolean), y0 = [], y = [];
      let at = 0; for (const [, d] of steps) { y0.push(at); at += d; y.push(at); }
      const px = r.o_px[i] - w.mid; steps.push(["Rounded to a tick", px - at]); y0.push(at); y.push(px); steps.push([s > 0 ? "Our bid" : "Our ask", px]); y0.push(0); y.push(px);
      const n = steps.length;
      return { x: { kind: "cat", cats: steps.map(z => z[0]) }, y: { label: "ticks from mid" }, marks: [{ type: "bars", y0, y, color: k => k === n - 1 ? (s > 0 ? C.bid : C.ask) : k === 1 ? C.model : k === 2 ? C.warn : k === n - 2 ? C.ink3 : C.s3, tag: k => k === 0 ? "" : num(k === n - 1 ? px : steps[k][1], 2, true), tip: k => `<b>${num(steps[k][1], 4, true)} ticks</b> ${steps[k][0]}` }, zero, { type: "hline", y: w.signal + w.skew, color: C.ink2, tag: "reservation price", dash: [2, 3], free: true }] };
    }, why: () => "Aggressive orders close a position; they are not quotes",
  };
  P.whyText = {
    title: "In words", deps: ["exp", "order", "fill", "t"], need: "exp",
    draw(b) {
      const r = R(), i = quoteOf(); if (i < 0) { b.innerHTML = `<p class="empty">No quote yet</p>`; return; }
      if (r.o_aggr[i]) { b.innerHTML = `<p>Order ${i} is aggressive. Quoting had stopped, so the strategy closed its position at market.</p>`; return; }
      const w = terms(i), c = r.card.config.strategy, s = r.o_side[i], inv = r.o_pos[i] / qs(), top = [...w.parts].sort((a, z) => Math.abs(z[1]) - Math.abs(a[1])).filter(z => Math.abs(z[1]) > 1e-6), T = v => num(v, 2, true) + " ticks", L = [];
      L.push(c.kind === 3 ? `Fair value is the mid ${T(w.signal)}: the signals point ${w.signal > 0 ? "up" : w.signal < 0 ? "down" : "nowhere"}${top.length ? `, mostly ${FEAT[top[0][0]] || top[0][0]} (${T(top[0][1])})` : ""}${Math.abs(w.signal) >= (c.alpha_cap ?? 3) - 1e-9 ? ", capped" : ""}.` : "Fair value is the mid: this strategy uses no price signal.");
      L.push(c.kind === 0 ? "It ignores inventory." : inv === 0 && !w.target ? "Inventory is flat, so there is no inventory shift." : `Inventory is ${q.size(inv)}${w.target ? ` with a target of ${num(w.target, 2)} quotes` : ""}, which shifts the centre ${T(w.skew)} so that ${w.skew < 0 ? "selling" : "buying"} becomes more likely.`);
      L.push(c.kind === 0 ? `The half spread is fixed at ${num(w.base, 2)} ticks.` : `The half spread is ${num(w.base + w.vol + w.flow, 2)} ticks: ${num(w.base, 2)} for the calibrated fill intensity and ${num(w.vol, 2)} for volatility (${num(r.o_sigma[i], 2)} ticks/\u221as).`);
      L.push(`That gives ${q.px(w.mid + w.signal + w.skew - s * (w.base + w.vol + w.flow), 2)}, rounded away from the market and kept ${s > 0 ? "below the best ask" : "above the best bid"}: ${s > 0 ? "bid" : "ask"} ${q.px(r.o_px[i])} for ${q.raw(r.o_qty[i])}.`);
      b.innerHTML = `<ul class="say">${L.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` + kv([["Fair value", q.px(w.mid + w.signal, 3)], ["Reservation price", q.px(r.o_res[i], 3)], ["Half spread, ticks", num(r.o_half[i], 3)], ["Inventory shift, ticks", num(w.skew, 3, true)], ["Signal, ticks", num(w.signal, 3, true)], ["Volatility part, ticks", num(w.vol, 3)], ["Order size", q.raw(r.o_qty[i])], ["Hawkes adjustment", r.contrib.includes("hawkes_imb") ? num(w.parts.find(p => p[0] === "hawkes_imb")[1], 3, true) : c.kind === 3 ? "not used: no gain on unseen data" : "not part of this strategy"], ["Forecast to fill in 10 s", pct(r.o_pfill[i])], ["Outcome", STATUS[r.o_status[i]]]]) + `<p class="fine">${QNOTE} The terms are rebuilt from the features at the decision and must equal the engine's record, or the export fails.</p>`;
    },
  };
  P.contrib = { title: "What the signal is made of", deps: ["exp", "order", "fill", "t"], need: "exp", note: "Weight times feature at this decision, in ticks of expected mid change.", chart: () => { const r = R(), i = quoteOf(); if (i < 0 || !r.contrib.length) return null; const p = terms(i).parts; return { x: { kind: "num", label: "ticks" }, y: { cats: p.map(z => FEAT[z[0]] || z[0]), min: -0.5, max: p.length - 0.5 }, fixed: true, marks: [{ type: "rows", v: p.map(z => z[1]), color: (k, v) => v >= 0 ? C.pos : C.neg, tip: k => `<b>${num(p[k][1], 4, true)}</b> ${FEAT[p[k][0]] || p[k][0]}` }, { type: "vline", x: [0], color: C.axis }] }; }, why: () => "This strategy uses no signals" };
  P.quoteChart = {
    title: "Quotes and reservation price", deps: ["view", "exp", "fill", "market"], need: "exp", note: "Zoom in below two minutes for event-level quotes.",
    chart: () => { const r = R(), base = P.price.chart(), [a, b] = q.view(), fine = q.fine(), i0 = Math.max(0, upper(r.o_decide, a) - 1), i1 = upper(r.o_decide, b), k = fine ? range(i1 - i0, i => i + i0).filter(i => !r.o_aggr[i]) : null; return { ...base, marks: [...base.marks.filter(m => m && m.name !== "Microprice" && m.name !== "Buyers" && m.name !== "Sellers"), { type: "line", step: true, name: "Reservation price", x: k ? k.map(i => r.o_decide[i]) : r.e_t, y: k ? k.map(i => r.o_res[i]) : r.e_res, color: C.model, w: 1.3 }] }; },
  };
  const perOrder = (name, get, color) => { const r = R(), p = r.quoted ||= range(r.nO).filter(i => !r.o_aggr[i]); return { type: "line", step: true, name, x: Float64Array.from(p, i => r.o_decide[i]), y: Float64Array.from(p, get), color, w: 1.1, alpha: q.fine(600 * SEC) ? 1 : 0.4 }; };
  P.adjust = { title: "Adjustments through time", deps: ["view", "exp"], need: "exp", note: "Shift of the quote centre at every decision, in ticks.", chart: () => ({ x: { kind: "time" }, y: { label: "ticks" }, marks: [perOrder("Signal", i => R().w_signal[i], C.model), perOrder("Inventory", i => R().w_skew[i], C.warn), zero] }) };
  P.halfSpread = { title: "Half spread through time", deps: ["view", "exp"], need: "exp", chart: () => ({ x: { kind: "time" }, y: { label: "ticks", zero: true }, marks: [perOrder("Half spread", i => R().o_half[i], C.s3), perOrder("Volatility part", i => R().w_vol[i], C.warn)] }) };
  P.stratTable = { title: "Four strategies, one procedure", deps: ["market", "exp"], note: "Same data, costs and selection rules. Locked test window. Hover a row for its parameters, click it to open the run.", draw(b) { const F = D.doc.test.families, ids = D.doc.test.experiments; b.innerHTML = QL.htable([["Strategy", k => QL.name(k), "l"], ["Net P&L", k => usd(F[k].metrics.pnl_net), "s"], ["Sharpe", k => num(F[k].metrics.sharpe_session)], ["95% interval", k => `${num(F[k].metrics.sharpe_lo)} to ${num(F[k].metrics.sharpe_hi)}`], ["Fills", k => num(F[k].metrics.maker_fills, 0)], ["Fill value 1 s", k => num(F[k].metrics.realized_half_spread_ticks)], ["Drawdown", k => usd(-F[k].metrics.max_drawdown)], ["Max pos.", k => q.size(F[k].metrics.inventory_max)]], Object.keys(F), { on: k => ids[k] === S.exp, pick: "strategy" }); $$("tbody tr", b).forEach((t, i) => { const k = Object.keys(F)[i]; t.title = QL.params(F[k].params); }); b.onclick = e => { const t = e.target.closest("tr[data-i]"); if (t) QL.openExp(ids[Object.keys(F)[+t.dataset.i]]); }; } };
  P.stratCurves = { title: "Net P&L of all four", deps: ["view", "runs", "meta"], note: "USD after all costs.", chart: () => { QL.loadFamilies(); const r = D.runs, ids = S.meta.experiments, k = QL.FAM.filter(f => r[ids[f]]); return k.length ? { x: { kind: "time" }, y: { label: "USD", zero: true }, marks: [...k.map(f => { const e = r[ids[f]]; return { type: "line", name: QL.name(f), x: e.e_t, y: e.e_net, color: QL.stratColor(f), w: f === D.doc.primary ? 2 : 1.2 }; }), zero] } : null; }, why: () => "Loading runs" };

  // -------------------------------------------------------------- inventory
  const cap = () => R().card.config.risk.max_pos / qs();
  /** Position after every fill: exact, not sampled. */
  const posPath = r => r.pp ||= { x: Float64Array.from([0, ...r.f_t, q.len()]), y: Float64Array.from([0, ...r.f_pos, r.nF ? r.f_pos[r.nF - 1] : 0], v => v / qs()) };
  P.invChart = { title: "Position", deps: ["view", "exp", "fill"], need: "exp", note: "Dashed lines are the position limit. Triangles are fills.", chart: () => { const r = R(), t = r.card.config.strategy, tgt = t.inv_target_coef ? perOrder("Target", i => r.w_target[i] * t.quote_qty / qs(), C.model) : null; return { x: { kind: "time" }, y: { label: q.unit + "s", tip: q.size }, marks: [{ type: "area", step: true, ...posPath(r), color: C.s4 }, { type: "line", step: true, name: "Position", ...posPath(r), color: C.s4, w: 1.5 }, tgt, { type: "hline", y: cap(), tag: "limit", color: C.neg, soft: Math.max(...r.e_pos.map(Math.abs)) < cap() * 0.3 }, { type: "hline", y: -cap(), tag: "limit", color: C.neg, soft: Math.max(...r.e_pos.map(Math.abs)) < cap() * 0.3 }, zero, ...QL.fillMarks(f => r.f_pos[f] / qs())] }; } };
  P.invFacts = { title: "Inventory now", deps: ["t", "exp"], need: "exp", draw(b) { const r = R(), pos = r.position(S.t), i = Math.max(0, r.decision(S.t)), n = r.fills(S.t), last = n ? r.f_t[n - 1] : NaN, m = r.card.results, inv = sum(range(n).map(f => r.p_inventory[f])); b.innerHTML = `<div class="gauge"><i style="left:${50 + 50 * Math.max(-1, Math.min(1, pos / cap()))}%"></i><span>${MINUS(cap())}</span><span>0</span><span>${q.size(cap())}</span></div>` + kv([["Position", q.size(pos), sign(pos)], ["Target", q.size(r.w_target[i] * r.card.config.strategy.quote_qty / qs())], ["Limit", q.size(cap())], ["Used", pct(Math.abs(pos) / cap())], ["Value at the mid", usd(pos * QL.cur().mid * q.tick, 0)], ["Last change", isNaN(last) ? "none yet" : span(S.t - last) + " ago"], ["Inventory P&L of the session", usd(m.pnl_inventory), sign(m.pnl_inventory)], ["Of it, from fills so far", usd(inv), sign(inv)], ["Std of position", q.size(m.inventory_std)], ["Largest position", q.size(m.inventory_max)], ["Time above half the limit", pct(m.time_outside_half_limit)], ["Position at the end", q.size(m.final_position)]]); } };
  const MINUS = v => QL.MINUS + q.size(v);
  P.invHist = { title: "Distribution of position", deps: ["exp"], need: "exp", note: "Share of session seconds.", chart: () => { const v = [...R().e_pos], h = hist(v, { n: 31, label: q.unit + "s", color: C.s4, dp: q.dp }); h.marks[0].y = h.marks[0].y.map(x => x / v.length); h.marks[0].tip = i => `<b>${pct(h.marks[0].y[i])}</b> of the time near ${q.size(h.marks[0].x[i])}`; h.y = { label: "time", zero: true, fmt: x => pct(x, 0) }; return h; } };
  P.invPnl = { title: "P&L from holding", deps: ["view", "exp"], need: "exp", note: "Position times mid change, accumulated. The rest of the P&L comes from trading.", chart: () => { const r = R(), y = r.hold ||= (() => { let c = 0; return Float64Array.from(r.e_pos, (p, i) => i ? c += r.e_pos[i - 1] * (r.e_mid[i] - r.e_mid[i - 1]) * q.tick : 0); })(); return { x: { kind: "time" }, y: { label: "USD" }, marks: [{ type: "line", name: "Holding", x: r.e_t, y, color: C.s4 }, { type: "line", name: "Net P&L", x: r.e_t, y: r.e_net, color: C.ink, w: 1.6 }, zero] }; } };
  P.invVol = { title: "Position risk", deps: ["view", "exp"], need: "exp", note: "One-second standard deviation of P&L from the current position: |position| x volatility.", chart: () => { const r = R(), v = D.session.vol, y = r.prisk ||= Float64Array.from(r.e_pos, (p, i) => Math.abs(p) * (v[Math.min(v.length - 1, i)] || 0) * q.tick); return { x: { kind: "time" }, y: { label: "USD per \u221as", zero: true }, marks: [{ type: "area", x: r.e_t, y, color: C.neg }, { type: "line", name: "Risk", x: r.e_t, y, color: C.neg, w: 1.1 }] }; } };

  // ------------------------------------------------------------ performance
  const PARTS = [["Spread capture", "p_spread"], ["Slippage", "p_slip"], ["Inventory", "p_inventory"], ["Adverse selection", "p_adverse"], ["Fees or rebates", "p_fee"], ["Market impact", "p_impact"]];
  const totals = ids => PARTS.map(([, k]) => sum(ids.map(f => R()[k][f])));
  const fall = (cats, v, label = "USD") => { const y0 = [], y = []; let at = 0; v.forEach(d => { y0.push(at); at += d; y.push(at); }); const names = [...cats, "Net P&L"], yy = [...y, at], y00 = [...y0, 0], all = [...v, at]; return { x: { kind: "cat", cats: names }, y: { label, pad: 0.13 }, marks: [{ type: "bars", y0: y00, y: yy, color: (i, x) => i === names.length - 1 ? C.ink2 : all[i] >= 0 ? C.pos : C.neg, tag: i => usd(all[i], Math.max(...all.map(Math.abs)) >= 1000 ? 0 : 2), tip: i => `<b>${usd(all[i], 4)}</b> ${names[i]}` }, zero] }; };
  QL.part = 3;
  P.waterfall = { title: "P&L attribution", deps: ["exp", "region", "regime", "part"], need: "exp", note: () => only(S.region ? "Fills inside the selected region, valued to the end of the session." : "The parts add up to the engine's cash accounting exactly. Click a bar to see which fills made it."), chart: () => { const r = R(), ids = range(r.nF).filter(f => (!S.region || (r.f_t[f] >= S.region[0] && r.f_t[f] <= S.region[1])) && QL.inRegime(r.f_t[f])); if (!ids.length) return null; const c = fall(PARTS.map(p => p[0]), totals(ids)); c.marks[0].pick = i => { if (i < PARTS.length) { QL.part = i; touch("part"); } }; return c; }, why: () => S.region || Object.keys(QL.regime).length ? "No fills in the selection" : "No fills in this run" };
  /** The fills behind one bar of the waterfall. */
  P.drill = { title: "Behind the bar", deps: ["exp", "region", "regime", "part", "fill"], need: "exp", note: () => `${PARTS[QL.part][0]}: the fills that contributed most. Select one to investigate it.`, draw(b) { const r = R(), k = PARTS[QL.part][1], ids = range(r.nF).filter(f => (!S.region || (r.f_t[f] >= S.region[0] && r.f_t[f] <= S.region[1])) && QL.inRegime(r.f_t[f]) && r[k][f] !== 0).sort((x, y) => Math.abs(r[k][y]) - Math.abs(r[k][x])), top = ids.slice(0, 60), all = sum(ids.map(f => r[k][f])), ten = sum(ids.slice(0, 10).map(f => r[k][f])); if (!ids.length) { b.innerHTML = `<p class="empty">No fill has this part</p>`; return; } b.innerHTML = `<p class="fine">${ids.length} fills, together ${usd(all, 2)}. The ten largest make ${usd(ten, 2)}.</p>` + QL.htable([["Time", f => clock(r.f_t[f], 3), "l"], ["Side", f => r.f_side[f] > 0 ? "BUY" : "SELL", "c"], [PARTS[QL.part][0], f => usd(r[k][f], 3), "s"], ["Net of the fill", f => usd(worth(f), 3), "s"], ["How", f => REASON[r.f_reason[f]], "l"], ["Mid 1 s later", f => num(r.f_side[f] * (QL.after(f, 1000) * r.f_side[f] + r.f_px[f] - r.f_mid0[f]), 1, true)], ["Position after", f => q.raw(r.f_pos[f])]], top, { pick: 1, on: f => f === S.fill }); b.onclick = e => { const t = e.target.closest("tr[data-i]"); if (t) QL.pickFill(top[+t.dataset.i]); }; } };
  /** Group fills and add up their attribution. */
  const GROUPS = {
    "5 minutes": f => Math.floor(R().f_t[f] / 3e11), "15 minutes": f => Math.floor(R().f_t[f] / 9e11), Hour: f => Math.floor(R().f_t[f] / 36e11), Side: f => R().f_side[f] > 0 ? "Buys" : "Sells", "Fill reason": f => REASON[R().f_reason[f]],
    Volatility: f => regime(f, "vol", ["high", "low"]), Trend: f => regime(f, "trend", ["trending", "mean reverting"]), Liquidity: f => regime(f, "depth", ["high", "low"]), Spread: f => regime(f, "spread", ["wide", "tight"]),
  };
  const regime = (f, k, n) => { const v = D.session["min_" + k][Math.floor(R().f_t[f] / 6e10)], t = D.session.regime_thresholds[k]; return isFinite(v) ? v > t ? n[0] : n[1] : "unlabelled"; };
  P.breakdown = {
    title: "Attribution by", deps: ["exp", "bd"], need: "exp", tools: `<select data-r="bd">${Object.keys(GROUPS).map(k => `<option>${k}</option>`).join("")}</select>`,
    mount(b, api) { api.sel = $("[data-r=bd]", api.root); api.sel.value = "15 minutes"; api.sel.onchange = () => touch("bd"); },
    chart: api => { const r = R(), g = GROUPS[api.sel.value], m = new Map(); for (let f = 0; f < r.nF; f++) { const k = g(f); if (!m.has(k)) m.set(k, []); m.get(k).push(f); } if (!m.size) return null; const w = { "5 minutes": 3e11, "15 minutes": 9e11, Hour: 36e11 }[api.sel.value], keys = w ? range(Math.floor(r.f_t[r.nF - 1] / w) + 1) : [...m.keys()], v = keys.map(k => m.has(k) ? totals(m.get(k)) : PARTS.map(() => 0)), pal = [C.s1, C.ink3, C.s4, C.s2, C.s3, C.s5]; const marks = []; for (const sgn of [1, -1]) { const base = keys.map(() => 0); PARTS.forEach(([name], j) => { const y0 = [...base], y = v.map((x, i) => base[i] += sgn * x[j] > 0 ? x[j] : 0); marks.push({ type: "bars", name, y0, y, color: pal[j], tip: i => v[i][j] === 0 || y[i] === y0[i] ? "" : `<b>${usd(v[i][j], 3)}</b> ${name}` }); }); } const net = v.map(sum); return { x: { kind: "cat", cats: keys.map(k => w ? clock(+k * w, 0).slice(0, 5) : String(k)) }, y: { label: "USD", zero: true }, marks: [...marks, { type: "dots", name: "Net", x: keys.map((_, i) => i), y: net, r: 3.5, color: C.ink, tip: i => `<b>${usd(net[i], 3)}</b> net, ${(m.get(keys[i]) || []).length} fills` }, zero] }; }, why: () => "No fills in this run",
  };
  const tight = v => usd(v, Math.abs(v) >= 100 ? 0 : 2);
  P.attrStrategies = { title: "Attribution by strategy", deps: ["market"], note: "Locked test window, USD.", draw(b) { const F = D.doc.test.families, k = Object.keys(F), c = [["Spread", "pnl_spread_capture"], ["Slippage", "pnl_slippage"], ["Inventory", "pnl_inventory"], ["Adverse", "pnl_adverse_selection"], ["Fees", "pnl_fees"], ["Impact", "pnl_impact"], ["Net", "pnl_net"]]; b.innerHTML = QL.htable([["Strategy", f => QL.name(f), "l"], ...c.map(([n, m]) => [n, f => tight(F[f].metrics[m]), "s"])], k); } };
  P.attrMarkets = { title: "Attribution by instrument", deps: ["market"], note: "The strategy each study chose before the test, locked test session, USD.", draw(b) { const E = D.index.experiments, rows = D.index.datasets.map(d => [d, E.find(e => e.id === d.experiments[d.primary])]).filter(x => x[1]), c = [["Spread", "pnl_spread_capture"], ["Slippage", "pnl_slippage"], ["Inventory", "pnl_inventory"], ["Adverse", "pnl_adverse_selection"], ["Fees", "pnl_fees"], ["Impact", "pnl_impact"], ["Net", "pnl_net"]]; b.innerHTML = QL.htable([["Market", x => QL.studyLabel(x[0].name) + (x[0].demo ? " (demo)" : ""), "l"], ...c.map(([n, m]) => [n, x => tight(x[1].results[m]), "s"])], rows, { on: x => x[0].name === S.meta.study, pick: 1 }); b.onclick = e => { const t = e.target.closest("tr[data-i]"); if (t) QL.open(rows[+t.dataset.i][0].name); }; } };
  P.pnlCurve = { title: "Net P&L", deps: ["view", "exp", "fill"], need: "exp", note: "After fees and modelled impact. Click a drawdown to take every screen there.", chart: () => { const r = R(), g = r.gross ||= Float64Array.from(r.e_net, (v, i) => v + r.cost[r.fills(r.e_t[i])]); return { x: { kind: "time" }, y: { label: "USD", zero: true }, marks: [{ type: "area", x: r.e_t, y: r.e_net, color: r.e_net[r.e_net.length - 1] >= 0 ? C.pos : C.neg, alpha: 0.1 }, { type: "line", name: "Net", x: r.e_t, y: r.e_net, color: C.ink, w: 1.7 }, { type: "line", name: "Before costs", x: r.e_t, y: g, color: C.ink3, w: 1.1 }, zero, ...QL.fillMarks(f => r.e_net[Math.max(0, upper(r.e_t, r.f_t[f]) - 1)])] }; } };
  P.pnlBars = { title: "P&L per minute", deps: ["view", "exp"], need: "exp", chart: () => { const v = R().minute; return { x: { kind: "time" }, y: { label: "USD", zero: true }, marks: [{ type: "bars", name: "Net", x: range(v.length, i => i * 6e10), y: v, width: 5.4e10, left: true, color: (i, x) => x >= 0 ? C.pos : C.neg, tip: i => `<em>${clock(i * 6e10, 0)}</em><b>${usd(v[i], 3)}</b>`, pick: i => QL.seek(i * 6e10) }] }; } };
  const dd = r => r.ddown ||= (() => { let p = 0; return Float64Array.from(r.e_net, v => { p = Math.max(p, v); return v - p; }); })();
  /** Separate drawdowns: from a peak to the next new peak. */
  const episodes = r => r.eps ||= (() => { const d = dd(r), out = []; let a = -1, lo = 0, at = 0; for (let i = 0; i <= d.length; i++) { const v = i < d.length ? d[i] : 0; if (v < -1e-9) { if (a < 0) { a = i - 1; lo = 0; } if (v < lo) { lo = v; at = i; } } else if (a >= 0) { out.push({ a: Math.max(0, a), low: at, b: Math.min(i, d.length - 1), size: lo, open: i === d.length }); a = -1; } } return out.sort((x, y) => x.size - y.size); })();
  P.ddCurve = { title: "Drawdown", deps: ["view", "exp"], need: "exp", note: "Distance below the best P&L so far.", chart: () => ({ x: { kind: "time" }, y: { label: "USD", max: 0 }, marks: [{ type: "area", x: R().e_t, y: dd(R()), color: C.neg, alpha: 0.25 }, { type: "line", name: "Drawdown", x: R().e_t, y: dd(R()), color: C.neg, w: 1.3 }] }) };
  P.ddTable = { title: "Largest drawdowns", deps: ["exp"], need: "exp", note: "Select one to see what the market, the queue and the quotes looked like.", draw(b) { const r = R(), e = episodes(r).slice(0, 14); if (!e.length) { b.innerHTML = `<p class="empty">No drawdown</p>`; return; } b.innerHTML = QL.htable([["Depth", x => usd(x.size), "s"], ["Peak", x => clock(r.e_t[x.a], 0), "l"], ["Low", x => clock(r.e_t[x.low], 0), "l"], ["Recovered", x => x.open ? "never" : clock(r.e_t[x.b], 0), "l"], ["Fills", x => String(r.fills(r.e_t[x.low]) - r.fills(r.e_t[x.a]))], ["Max pos.", x => q.size(Math.max(...r.e_pos.slice(x.a, x.low + 1).map(Math.abs)))]], e, { pick: 1 }); b.onclick = z => { const t = z.target.closest("tr[data-i]"); if (!t) return; const x = e[+t.dataset.i]; set({ region: [r.e_t[x.a], r.e_t[x.low]] }); QL.seek(r.e_t[x.low]); }; } };
  P.perfFacts = { title: "Performance", deps: ["exp"], need: "exp", draw(b) { const m = R().card.results, v = [...R().minute], s = sorted(v), w = v.filter(x => x > 0).length; b.innerHTML = kv([["Net P&L", usd(m.pnl_net), sign(m.pnl_net)], ["Gross P&L", usd(m.pnl_gross), sign(m.pnl_gross)], ["Session Sharpe", num(m.sharpe_session), sign(m.sharpe_session)], ["95% interval", `${num(m.sharpe_lo)} to ${num(m.sharpe_hi)}`], ["p-value, profit above zero", m.sharpe_session > 0 ? num(m.p_value, 3) : "not tested, it lost money"], ["Maximum drawdown", usd(-m.max_drawdown), "dn"], ["Winning minutes", pct(w / v.length)], ["Best minute", usd(s[s.length - 1])], ["Worst minute", usd(s[0])], [`Net per ${q.unit} traded, ticks`, num(m.net_per_unit_ticks, 3, true)], ["Passive fills", num(m.maker_fills, 0)], ["Volume", q.size(m.volume)]]) + `<p class="fine">Session Sharpe is mean over standard deviation of one-minute P&L times the square root of the number of minutes. It describes this session and is not annualized.</p>`; } };
  P.sharpeRoll = { title: "Rolling Sharpe, 20 minutes", deps: ["view", "exp"], need: "exp", note: "Scaled to 20 minutes: values between -2 and 2 are what pure noise produces.", chart: () => { const v = [...R().minute], n = 20, x = [], y = []; for (let i = n; i <= v.length; i++) { const w = v.slice(i - n, i), s = sd(w); x.push(i * 6e10); y.push(s ? mean(w) / s * Math.sqrt(n) : NaN); } return y.some(isFinite) ? { x: { kind: "time" }, y: { label: "Sharpe" }, marks: [{ type: "band", x: [0, q.len()], lo: [-2, -2], hi: [2, 2], color: C.ink3, alpha: 0.12, quiet: true }, { type: "line", name: "Rolling Sharpe", x, y, color: C.s1 }, zero] } : null; }, why: () => "No trading in this run" };
  /** Circular block bootstrap of the session Sharpe, as in metrics.sharpe_stats. */
  const boot = r => r.boot ||= (() => { const v = [...r.minute], m = v.length, s = Math.sqrt(m) / (sd(v) || 1), rnd = QL.rng(11), k = Math.ceil(m / 5); return range(2000, () => { let c = 0; for (let j = 0, n = 0; j < k; j++) { const a = Math.floor(rnd() * m); for (let z = 0; z < 5 && n < m; z++, n++) c += v[(a + z) % m]; } return c / m * s; }); })();
  P.sharpeDist = { title: "How certain is the Sharpe?", deps: ["exp"], need: "exp", note: "2,000 resamples of five-minute blocks of this session.", chart: () => { const m = R().card.results; if (!m.sharpe_session) return null; const v = boot(R()); return hist(v, { label: "session Sharpe", n: 44, colorOf: x => x >= 0 ? C.pos : C.neg, marks: [{ type: "vline", x: [m.sharpe_lo, m.sharpe_session, m.sharpe_hi], tag: i => ["2.5%", "measured", "97.5%"][i], color: C.ink }] }); }, why: () => "No trading in this run" };
  P.sharpeMarkets = { title: "Sharpe on every market", deps: ["market"], note: "Chosen strategy, locked test, 95% interval. An interval that crosses zero is not evidence of an edge.", chart: () => { const d = D.index.datasets.filter(x => !x.demo || S.meta.demo).sort((a, b) => a.sharpe - b.sharpe); return { x: { kind: "num", label: "session Sharpe" }, y: { cats: d.map(x => QL.studyLabel(x.name)), min: -0.5, max: d.length - 0.5 }, fixed: true, marks: [{ type: "rows", v: d.map(x => x.sharpe), lo: d.map(x => x.sharpe_lo), hi: d.map(x => x.sharpe_hi), color: i => d[i].demo ? C.ink3 : d[i].sharpe >= 0 ? C.pos : C.neg, tip: i => `<b>${num(d[i].sharpe)}</b> ${QL.studyLabel(d[i].name)}, ${num(d[i].sharpe_lo)} to ${num(d[i].sharpe_hi)}, ${d[i].fills} fills`, pick: i => QL.open(d[i].name) }, { type: "dots", x: d.flatMap(x => [x.sharpe_lo, x.sharpe_hi]), y: d.flatMap((_, i) => [i, i]), r: 0.01, color: C.ink, tip: () => "" }, { type: "vline", x: [0], color: C.ink3 }] }; } };
  P.minuteHist = { title: "Distribution of one-minute P&L", deps: ["exp"], need: "exp", chart: () => { const v = [...R().minute]; if (!v.some(x => x)) return null; const s = sorted(v), a = quantile(s, 0.05), t = v.filter(x => x <= a); return hist(v, { n: 36, label: "USD per minute", colorOf: x => x >= 0 ? C.pos : C.neg, marks: [{ type: "vline", x: [a, mean(t)], tag: i => ["VaR 95%", "CVaR"][i], color: C.warn }] }); }, why: () => "No trading in this run" };
  P.riskFacts = { title: "Risk", deps: ["exp"], need: "exp", draw(b) { const r = R(), m = r.card.results, v = [...r.minute], s = sorted(v), a = quantile(s, 0.05), c = r.card.config.risk, mc = D.doc.test.monte_carlo, prim = r.card.strategy === D.doc.primary; b.innerHTML = kv([["One-minute VaR, 95%", usd(a)], ["One-minute CVaR, 95%", usd(mean(v.filter(x => x <= a)))], ["Std of one-minute P&L", usd(sd(v), 3, false)], ["Maximum drawdown", usd(-m.max_drawdown), "dn"], ["Drawdown over net P&L", m.pnl_net ? num(m.max_drawdown / Math.abs(m.pnl_net), 1) + "x" : "n/a"], ["Position limit", q.size(c.max_pos / qs())], ["Largest position", q.size(m.inventory_max)], ["Largest exposure", usd(m.inventory_max * q.mid(0) * q.tick, 0, false)], ["Loss limit", c.max_loss ? usd(-c.max_loss) : "off"], ["Emergency flatten at", c.emergency_pos ? q.size(c.emergency_pos / qs()) : "off"], prim && ["Sessions that lose, resampled", pct(mc.trade_sequence.prob_loss, 0)], prim && ["Worst 5% of sessions, average", usd(mc.trade_sequence.cvar95)]]); } };
  P.worst = { title: "Worst minutes", deps: ["exp"], need: "exp", note: "Select a minute to investigate it.", draw(b) { const r = R(), k = [...r.minute.keys()].sort((x, y) => r.minute[x] - r.minute[y]).slice(0, 12).filter(i => r.minute[i] < 0); b.innerHTML = k.length ? QL.htable([["Minute", i => clock(i * 6e10, 0), "l"], ["P&L", i => usd(r.minute[i], 3), "s"], ["Fills", i => String(r.fills((i + 1) * 6e10) - r.fills(i * 6e10))], ["Position", i => q.size(r.position(i * 6e10))], ["Mid change", i => num(q.mid((i + 1) * 6e10) - q.mid(i * 6e10), 1, true)], ["Volatility", i => num(D.session.min_vol[i], 2)]], k, { pick: 1 }) : `<p class="empty">No losing minute</p>`; b.onclick = e => { const t = e.target.closest("tr[data-i]"); if (!t) return; const i = k[+t.dataset.i]; set({ region: [i * 6e10, (i + 1) * 6e10], view: [Math.max(0, i * 6e10 - 3e10), (i + 1) * 6e10 + 3e10] }); QL.seek(i * 6e10); }; } };
  P.execCompare = { title: "Execution quality by strategy", deps: ["meta"], note: "Locked test session.", draw(b) { const F = D.doc.test.families, k = Object.keys(F), M = [["Quotes", "quotes", v => num(v, 0)], ["Passive fills", "maker_fills", v => num(v, 0)], ["Fill rate", "fill_rate", v => pct(v, 2)], ["Rejected", "reject_rate", v => pct(v, 2)], ["Late cancels", "late_cancels", v => num(v, 0)], ["Median time to fill", "time_to_fill_median_s", v => v == null ? "n/a" : span(v * 1e9)], ["Half spread earned, ticks", "half_spread_captured_ticks", v => num(v)], ["Adverse selection, ticks", "adverse_selection_ticks", v => num(v)], ["Realized half spread, ticks", "realized_half_spread_ticks", v => num(v)], ["Net per unit, ticks", "net_per_unit_ticks", v => num(v)], ["Latency cost", "latency_cost", v => usd(-v)], ["Share of market volume", "participation", v => pct(v, 2)], ["Quotes inside the spread", "improving_quote_share", v => pct(v)]]; b.innerHTML = QL.htable([["Measure", m => m[0], "l"], ...k.map(f => [QL.name(f), m => m[2](F[f].metrics[m[1]])])], M); } };

  // ------------------------------------------------ one fill, ten stages
  /** Everything that led to one fill and everything that followed, from recorded values only. Each stage opens the screen that explains it. */
  /** The same ten stages for an order that was never filled. */
  function unfilled(b, i) {
    const r = R(), s = r.o_side[i], t0 = r.o_decide[i], ar = r.o_arrive[i], w = terms(i), tick = n => num(n, 2, true) + " t", there = isFinite(ar) && r.o_status[i] !== 3, end = r.o_end[i], st = (h, big, cls, rows, at) => `<div data-t="${at != null && isFinite(at) ? at : ""}"><h5>${h}<time>${at == null || !isFinite(at) ? "" : at === t0 ? clock(at, 3) : "+" + span(at - t0)}</time></h5><b class="${cls} ${big.length > 13 ? "long" : ""}">${big}</b><dl>${rows.map(([k, x]) => `<div><dt>${k}</dt><dd>${x}</dd></div>`).join("")}</dl></div>`;
    b.innerHTML = `<div class="chain">` + [st("Market state", q.px(r.o_mid[i], 2), "", [["spread", num(r.o_spread[i], 1) + " t"], ["imbalance", num(r.o_imb[i], 2, true)], ["volatility", num(r.o_sigma[i], 2)]], t0), st("Signal", r.contrib.length ? tick(w.signal) : "none used", "", [], t0), st("Decision", "res. " + q.px(r.o_res[i], 1), "", [["inventory", q.raw(r.o_pos[i])], ["shift", tick(w.skew)], ["half spread", num(r.o_half[i], 2) + " t"]], t0),
      st("Quote", `${s > 0 ? "BUY" : "SELL"} ${q.px(r.o_px[i])}`, s > 0 ? "bidtx" : "asktx", [["size", q.raw(r.o_qty[i])], ["on its way", span(ar - t0)]], ar), st("Queue position", there ? q.raw(r.o_ahead0[i]) + " ahead" : "none", "", there ? [["joined", ["behind touch", "at the touch", "new best"][r.o_join[i]]], ["P(fill 10 s)", pct(r.o_pfill[i], 0)]] : [["", "rejected"]], ar), st("Queue depletion", there ? `${q.raw(r.o_ahead1[i])} left` : "none", "", there ? [["traded", q.raw(r.o_exec[i])], ["cancelled", q.raw(r.o_cancel[i])], ["waited", isFinite(end) ? span(end - ar) : "still open"]] : [], end),
      st("Fill", "never", "na", [["how", r.o_status[i] === 3 ? "rejected" : r.o_status[i] === 2 ? "we cancelled" : "still open"]], end), st("Markout", "none", "na", []), st("Inventory", "unchanged", "na", []), st("P&L of this fill", usd(0, 2), "na", [])].join("") + `</div>`;
    b.onclick = e => { const x = e.target.closest("[data-t]"); if (x?.dataset.t) { set({ order: i }); QL.seek(+x.dataset.t); } };
  }
  P.chain = {
    title: "From market state to P&L", deps: ["exp", "fill", "order", "t", "market"], need: "exp", bare: false,
    note: () => { const r = R(), f = focusFill(); return f < 0 ? S.order >= 0 && r ? `Order ${r.o_id[S.order]}, never filled. Click a stage to move the clock there.` : "" : `Fill ${f + 1} of ${r.nF}, order ${r.o_id[r.f_order[f]]}. Click a stage to move the clock there.`; },
    tools: `<button data-f="-1">Previous fill</button><button data-f="1">Next fill</button><button data-f="w">Worst</button><button data-f="b">Best</button>`,
    mount(b, api) { $(".tools", api.root).onclick = e => { const k = e.target.dataset.f, r = R(); if (!k || !r.nF) return; const f = Math.max(0, focusFill()); if (k === "1" || k === "-1") QL.pickFill(Math.max(0, Math.min(r.nF - 1, f + +k))); else { const s = range(r.nF).sort((x, y) => worth(x) - worth(y)); QL.pickFill(k === "w" ? s[0] : s[s.length - 1]); } }; },
    draw(b) {
      const r = R(), f = focusFill(); if (f < 0) { if (S.order < 0) b.innerHTML = `<p class="empty">This run has no fills</p>`; else unfilled(b, S.order); return; }
      const i = r.f_order[f], s = r.f_side[f], t0 = r.o_decide[i], tf = r.f_t[f], mk = !!r.f_maker[f], w = terms(i), after = QL.after(f, 1000), v = worth(f), top = [...w.parts].sort((x, y) => Math.abs(y[1]) - Math.abs(x[1]))[0], tick = n => num(n, 2, true) + " t", own = r.byOrder.get(i), nth = own.indexOf(f), done = sum(own.slice(0, nth + 1).map(x => r.f_qty[x])), qp = mk && D.market?.covers(r.o_arrive[i]) && D.market.covers(tf) ? QL.queuePath(i) : null, end = qp ? qp.ahead[Math.max(0, upper(qp.t, tf - 1) - 1)] : r.o_ahead1[i];
      const st = (h, t, big, cls, rows, at) => `<div data-t="${at ?? ""}" title="Move the clock here"><h5>${h}<time>${t == null || isNaN(t) ? "" : t === t0 ? clock(t, 3) : "+" + span(t - t0)}</time></h5><b class="${cls} ${big.length > 13 ? "long" : ""}">${big}</b><dl>${rows.map(([k, x]) => `<div><dt>${k}</dt><dd>${x}</dd></div>`).join("")}</dl></div>`;
      b.innerHTML = `<div class="chain">` + [
        st("Market state", t0, q.px(r.o_mid[i], 2), "", [["spread", num(r.o_spread[i], 1) + " t"], ["imbalance", num(r.o_imb[i], 2, true)], ["volatility", num(r.o_sigma[i], 2)]], t0),
        st("Signal", t0, r.contrib.length ? tick(w.signal) : "none used", "", r.contrib.length ? [["strongest", FEAT[top[0]]?.split(",")[0] || top[0]], ["adds", tick(top[1])], ["towards us", w.signal * s > 0 ? "yes" : "no"]] : [["strategy", QL.name(r.card.strategy).split(" ")[0]], ["fair value", "mid"]], t0),
        st("Decision", t0, "res. " + q.px(r.o_res[i], 1), "", [["inventory", q.raw(r.o_pos[i])], ["shift", tick(w.skew)], ["half spread", num(r.o_half[i], 2) + " t"]], t0),
        st(mk ? "Quote" : "Order", r.o_arrive[i], `${s > 0 ? "BUY" : "SELL"} ${q.px(r.o_px[i])}`, s > 0 ? "bidtx" : "asktx", [["size", q.raw(r.o_qty[i])], ["on its way", span(r.o_arrive[i] - t0)], ["mid moved", tick(r.o_mid2[i] - r.o_mid[i])]], r.o_arrive[i]),
        mk ? st("Queue position", r.o_arrive[i], q.raw(r.o_ahead0[i]) + " ahead", "", [["joined", ["behind touch", "at the touch", "new best"][r.o_join[i]]], ["P(fill 10 s)", pct(r.o_pfill[i], 0)]], r.o_arrive[i]) : st("Queue position", null, "none", "", [["aggressive", "no queue"]], r.o_arrive[i]),
        mk ? st("Queue depletion", tf - 1, `${q.raw(end)} left`, "", [["traded", q.raw(r.o_exec[i])], ["cancelled", q.raw(r.o_cancel[i])], ["waited", span(r.f_age[f])]], tf - 1) : st("Queue depletion", null, "none", "", [], tf - 1),
        st("Fill", tf, `${q.raw(r.f_qty[f])} at ${q.px(r.f_px[f])}`, "ourtx", [["how", REASON[r.f_reason[f]]], ["filled", `${q.raw(done)} of ${q.raw(r.o_qty[i])}`], ["edge", tick(s * (r.f_mid0[f] - r.f_px[f]))]], tf),
        st("Markout", tf + SEC, tick(after), after < 0 ? "dn" : "up", [["10 ms", tick(QL.after(f, 10))], ["100 ms", tick(QL.after(f, 100))], ["10 s", tick(QL.after(f, 10000))]], tf + SEC),
        st("Inventory", tf, q.raw(r.f_pos[f]), "", [["before", q.raw(r.f_pos[f] - s * r.f_qty[f])], ["change", (s > 0 ? "+" : QL.MINUS) + q.raw(r.f_qty[f])], ["limit used", pct(Math.abs(r.f_pos[f] / qs()) / (r.card.config.risk.max_pos / qs()), 0)]], tf),
        st("P&L of this fill", null, usd(v, 3), sign(v), [["spread", usd(r.p_spread[f] + r.p_slip[f], 3)], ["adverse", usd(r.p_adverse[f], 3)], ["inventory", usd(r.p_inventory[f], 3)], ["fee, impact", usd(r.p_fee[f] + r.p_impact[f], 3)]], tf + 10 * SEC)].join("") + `</div>`;
      b.onclick = e => { const x = e.target.closest("[data-t]"); if (x && x.dataset.t) { set({ fill: f, order: i }); QL.seek(+x.dataset.t); } };
    },
  };
  // ------------------------------------------------- what moved the queue
  P.queueLog = {
    title: "What moved the queue", deps: ["exp", "order", "fill", "t", "market"], need: "events", note: "Every message at our price while we waited, newest first. Select one to move the clock there.",
    tools: `<span class="seg" data-r="ql"><button data-f="ahead" class="on">In front of us</button><button data-f="all">All</button></span>`,
    mount(b, api) {
      api.f = "ahead"; $("[data-r=ql]", api.root).onclick = e => { const f = e.target.dataset.f; if (!f) return; api.f = f; api.key = null; $$("[data-r=ql] button", api.root).forEach(x => x.classList.toggle("on", x === e.target)); api.draw(); };
      api.table = QL.table(b, { name: "queue_log", newest: true, cols: [["Time", x => clock(x.t, 6), "l"], ["After joining", x => span(x.t - x.t0)], ["Event", x => x.what, "l"], ["Size", x => q.raw(x.size)], ["Ahead", x => q.raw(x.ahead)], ["Behind", x => q.raw(x.behind)], ["Through the queue", x => x.start ? pct(1 - Math.min(x.ahead, x.start) / x.start, 0) : "first"]], cls: x => x.cls, pick: x => { if (x.k >= 0) { set({ event: x.k }); QL.seekEvent(x.k + 1); } else QL.seek(x.t); } });
    },
    draw(b, api) {
      const i = QL.focus(), r = R(); if (i < 0 || r.o_aggr[i]) { api.table.show([], 0); return; }
      const key = `${r.card.id}|${r.o_id[i]}|${api.f}|${D.market.info.k}`;
      if (api.key !== key) {
        api.key = key; const p = QL.queuePath(i), rows = []; if (!p) { api.key = ""; api.table.show([], 0); return; }
        const t0 = r.o_arrive[i], add = (t, what, size, a, z, cls, k = -1) => rows.push({ t, t0, what, size, ahead: a, behind: z, cls, k, start: p.ahead[0] });
        add(t0, "JOINED THE QUEUE", r.o_qty[i], p.ahead[0], p.behind[0], "ours");
        for (let j = 1; j < p.t.length; j++) { const da = p.ahead[j - 1] - p.ahead[j], db = p.behind[j] - p.behind[j - 1], tr = p.traded[j] - p.traded[j - 1], front = da > 0; if (!front && api.f === "ahead") continue; add(p.t[j], front ? tr > 0 ? "EXECUTION AHEAD" : "CANCEL AHEAD" : db > 0 ? "ADD BEHIND" : db < 0 ? "CANCEL BEHIND" : "OTHER", front ? da : Math.abs(db), p.ahead[j], p.behind[j], front ? tr > 0 ? "hit" : "cxl" : "off", p.ev[j]); }
        const own = r.byOrder.get(i) || []; let left = r.o_qty[i];
        for (const f of own) { left -= r.f_qty[f]; const j = Math.max(0, upper(p.t, r.f_t[f]) - 1); add(r.f_t[f], left > 0 ? "PARTIAL FILL" : "FULL FILL", r.f_qty[f], p.ahead[j], p.behind[j], "ours"); }
        if (r.o_status[i] === 2) add(r.o_end[i], "WE CANCELLED", left, p.ahead[p.ahead.length - 1], p.behind[p.behind.length - 1], "ours");
        rows.sort((x, y) => x.t - y.t); api.rows = rows; api.at = Float64Array.from(rows, x => x.t);
      }
      api.table.show(api.rows, S.t >= r.o_arrive[i] ? upper(api.at, S.t) : api.rows.length);
    },
  };
  P.execScatter = {
    title: "Does a better place in the queue pay?", deps: ["exp"], need: "exp", note: "Passive fills by the queue they joined: nobody ahead, and up to four equal groups of the others. Bar: average value after 1 s with its 95% interval. Dots: single fills, clipped to the axis.",
    chart: () => { const r = R(), k = makers(r).filter(f => isFinite(QL.after(f, 1000))); if (k.length < 25) return null; const at0 = f => r.o_ahead0[r.f_order[f]], o = [...k].filter(f => at0(f) > 0).sort((a, b) => at0(a) - at0(b)), n = o.length, g = Math.min(4, Math.floor(n / 8)), G = [k.filter(f => !(at0(f) > 0)), ...range(g, i => o.slice(Math.floor(i * n / g), Math.floor((i + 1) * n / g)))].filter(x => x.length > 2), v = G.map(g => g.map(f => QL.after(f, 1000))), m = v.map(mean), e = v.map(x => 1.96 * sd(x) / Math.sqrt(x.length)), lim = quantile(sorted(v.flat().map(Math.abs)), 0.9) || 1, X = [], Y = [], F = []; G.forEach((g, i) => g.forEach((f, j) => { X.push(i + ((j * 0.618) % 1 - 0.5) * 0.7); Y.push(Math.max(-lim, Math.min(lim, QL.after(f, 1000)))); F.push(f); })); const a = f => q.raw(r.o_ahead0[r.f_order[f]]); return { x: { kind: "cat", cats: G.map(g => at0(g[g.length - 1]) > 0 ? `${a(g[0])} to ${a(g[g.length - 1])}` : "nobody"), label: `size ahead at entry, ${q.unit}s` }, y: { label: "ticks", min: -lim * 1.05, max: lim * 1.05 }, marks: [{ type: "dots", name: "Fills", x: X, y: Y, r: 1.8, alpha: 0.45, color: C.ink3, tip: i => QL.fillTip(F[i]), pick: i => QL.pickFill(F[i]) }, { type: "bars", name: "Average", y: m, lo: m.map((x, i) => x - e[i]), hi: m.map((x, i) => x + e[i]), color: (i, x) => x >= 0 ? C.pos : C.neg, width: 0.42, tip: i => `<b>${num(m[i], 2, true)} ticks</b><span>${v[i].length} fills, plus or minus ${num(e[i], 2)}</span>` }, zero] }; }, why: () => "Fewer than 25 passive fills",
  };
})();
