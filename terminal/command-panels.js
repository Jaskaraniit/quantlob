// @ts-check
"use strict";
// Command center, market state, event time line, strategy state, order inspector, model validation, provenance.

(() => {
  const { S, D, C, num, short, pct, usd, clock, esc, span, set, touch, $, $$, range, upper, sign, kv, mean, MINUS } = QL;
  const P = QL.panels, q = QL.q, SEC = 1e9, MS = 1e6, L = QL.live, FONT = QL.FONT;
  const tone = { ok: "pos", warn: "warn", bad: "neg", bidtx: "bid", asktx: "ask", up: "pos", dn: "neg", ourtx: "ours", na: "line2", "": "ink3" };
  const last = () => Math.max(0, Math.min(D.session.n - 1, Math.floor(S.t / SEC) - 1));  // the last second that is complete at the clock
  const ago = t => t == null ? "n/a" : span(Math.max(0, S.t - t)) + " ago";

  // ------------------------------------------------------------------ lanes
  /** Several strips above one time axis. A lane is {name, note, items: [{t, u, color|tone, tip, pick, y}]} (blocks when `u` is given,
   *  else ticks) or {name, line: {t, v, color, zero, step}, fmt}. A click moves the one clock; on an item it also selects it.
   *  @param {any} o title, deps, need, lanes(), view(), at(), note, tools, mount, seek */
  QL.lanes = o => ({
    ...o, canvasless: true,
    mount(b, api) {
      b.classList.add("lanes"); b.innerHTML = `<canvas></canvas><div class="tip" hidden></div>`; o.mount?.(b, api);
      const c = $("canvas", b), tip = $(".tip", b), W = 92;
      const find = e => { const f = api.f; if (!f || e.offsetX < W) return null; const t = f.a + (e.offsetX - W) / f.w * (f.b - f.a), i = f.lanes.findIndex(l => e.offsetY >= l.y0 && e.offsetY < l.y0 + l.h), l = f.lanes[i]; if (!l) return { t }; let best = null, d = 7 / f.w * (f.b - f.a); for (const x of l.items || []) { if (x.u != null) { if (t >= x.t && t < x.u) { best = x; break; } } else if (Math.abs(x.t - t) < d) { d = Math.abs(x.t - t); best = x; } } return { t, l, x: best }; };
      c.onpointermove = e => { const h = find(e); if (!h) { tip.hidden = true; return; } let text = h.x ? (typeof h.x.tip === "function" ? h.x.tip() : h.x.tip) : ""; const ln = h.l?.line; if (!text && ln) { const i = upper(ln.t, h.t) - 1; if (i >= 0 && isFinite(ln.v[i])) text = `<b>${esc(h.l.fmt ? h.l.fmt(ln.v[i]) : num(ln.v[i], 2))}</b><span>${esc(h.l.name)}</span>`; } tip.hidden = !text; if (text) { tip.innerHTML = `<em>${clock(h.x ? h.x.t : h.t, 3)}</em><div>${text}</div>`; tip.style.left = Math.min(innerWidth - 300, e.clientX + 14) + "px"; tip.style.top = Math.min(innerHeight - 70, e.clientY + 14) + "px"; } };
      c.onpointerleave = () => { tip.hidden = true; };
      c.onclick = e => { const h = find(e); if (!h || o.seek === false) return; if (h.x?.pick) h.x.pick(); else QL.seek(h.x ? h.x.t : h.t); };
      c.addEventListener("wheel", e => { const f = api.f; if (!f || o.view || !S.meta || (!S.view && !S.meta.live && f.b - f.a >= q.len())) return; e.preventDefault(); const k = Math.exp(e.deltaY * 0.0015), w = Math.max(2e8, Math.min(q.len(), (f.b - f.a) * k)), at = f.a + Math.max(0, e.offsetX - W) / f.w * (f.b - f.a), s = Math.max(0, at - (at - f.a) / (f.b - f.a) * w); set({ view: [s, s + w] }); }, { passive: false });
      new ResizeObserver(() => api.draw()).observe(b);
    },
    draw(b, api) {
      const c = $("canvas", b), w0 = b.clientWidth - 12, h0 = b.clientHeight - 4, r = devicePixelRatio || 1; if (w0 < 160 || h0 < 30) return;
      const lanes = o.lanes(), [a, z] = o.view ? o.view() : q.view(); if (!lanes) { api.f = null; c.hidden = true; let e = $(".empty", b); if (!e) { e = document.createElement("p"); e.className = "empty"; b.append(e); } e.textContent = o.why?.() || "Nothing to show here"; return; }
      c.hidden = false; $(".empty", b)?.remove();
      c.width = w0 * r; c.height = h0 * r; c.style.width = w0 + "px"; c.style.height = h0 + "px";
      const g = c.getContext("2d"), W = 92, w = w0 - W - 4, X = t => W + (t - a) / (z - a || 1) * w, sumH = lanes.reduce((s, l) => s + (l.h || 1), 0), H = h0 - 15; g.setTransform(r, 0, 0, r, 0, 0); g.clearRect(0, 0, w0, h0);
      let y = 0; const place = [];
      for (const l of lanes) {
        const h = H * (l.h || 1) / sumH, y0 = y, m = Math.min(4, h * 0.14); y += h; place.push({ ...l, y0, h });
        g.fillStyle = C.grid; g.fillRect(0, y0 + h - 1, w0, 1); g.fillStyle = C.ink2; g.font = FONT(10.5); g.textAlign = "left"; g.fillText(l.name, 2, y0 + h / 2 + (l.now ? -2 : 4)); if (l.now) { g.fillStyle = C.ink3; g.font = FONT(9.5); g.fillText(l.now, 2, y0 + h / 2 + 10); }
        g.save(); g.beginPath(); g.rect(W, y0, w, h); g.clip();
        if (l.line) { const { t, v, color, zero, step } = l.line, i0 = Math.max(0, upper(t, a) - 1), i1 = Math.min(t.length, upper(t, z) + 1); let lo = Infinity, hi = -Infinity; for (let i = i0; i < i1; i++) if (isFinite(v[i])) { lo = Math.min(lo, v[i]); hi = Math.max(hi, v[i]); } if (zero) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); } if (hi === lo) { hi += 1; lo -= zero ? 0 : 1; } const Y = x => y0 + h - m - 1 - (x - lo) / (hi - lo) * (h - 2 * m - 2); if (zero && lo < 0) { g.fillStyle = C.line2; g.fillRect(W, Y(0), w, 1); } if (l.limit != null && l.limit <= hi) { g.fillStyle = C.warn; g.globalAlpha = 0.6; g.fillRect(W, Y(l.limit), w, 1); g.globalAlpha = 1; } g.strokeStyle = C[color || "s1"]; g.lineWidth = 1.2; g.beginPath(); let pen = false, py = 0; for (let i = i0; i < i1; i++) { if (!isFinite(v[i])) { pen = false; continue; } const px = X(t[i]), yy = Y(v[i]); if (!pen) g.moveTo(px, yy); else { if (step) g.lineTo(px, py); g.lineTo(px, yy); } py = yy; pen = true; } g.stroke(); }
        for (const x of l.items || []) {
          if ((x.u ?? x.t) < a || x.t > z) continue; const col = x.color || C[tone[x.tone || ""] || "ink3"]; g.fillStyle = col; g.globalAlpha = x.alpha ?? 1;
          if (x.u != null) { const x0 = Math.max(W, X(x.t)), x1 = Math.min(W + w, X(x.u)), yy = y0 + m + (x.row != null ? x.row * (h - 2 * m) / 2 : 0), hh = (h - 2 * m) / (x.row != null ? 2 : 1) - 1; g.globalAlpha = x.alpha ?? 0.34; g.fillRect(x0, yy, Math.max(1, x1 - x0 - 1), hh); g.globalAlpha = 1; g.fillRect(x0, yy, Math.min(2, x1 - x0), hh); if (x.text && x1 - x0 > x.text.length * 6.2 + 9) { g.fillStyle = C.ink; g.font = FONT(10); g.fillText(x.text, x0 + 6, yy + hh / 2 + 3.5); } }
          else { const s = x.size != null ? Math.max(0.12, Math.min(1, x.size)) : 1, hh = (h - 2 * m) * s; g.fillRect(X(x.t) - 0.75, y0 + h - m - hh, x.w || 1.5, hh); }
          if (x.on) { g.globalAlpha = 1; g.strokeStyle = C.brass; g.lineWidth = 1; g.strokeRect(X(x.t) - 3.5, y0 + 1.5, x.u != null ? Math.max(6, X(x.u) - X(x.t) + 5) : 7, h - 4); }
        }
        g.globalAlpha = 1; g.restore();
      }
      const T = QL.ticks(a / SEC, z / SEC, Math.max(2, Math.floor(w / 110))); g.fillStyle = C.ink3; g.font = FONT(10); g.textAlign = "center"; for (const t of T) { const x = X(t * SEC); if (x < W + 26 || x > w0 - 30) continue; g.fillText(clock(t * SEC, z - a < 5 * SEC ? 3 : 0), x, h0 - 3); g.fillRect(x, H, 1, 3); }
      const now = o.at ? o.at() : S.t; if (now >= a && now <= z) { g.fillStyle = C.cursor; g.fillRect(X(now) - 0.5, 0, 1, H); }
      api.f = { a, b: z, w, lanes: place }; api.rows = place;
    },
    csv() { const l = o.lanes() || []; return "lane,from,to,what,value\n" + l.flatMap(x => (x.items || []).map(i => `"${x.name}",${i.t},${i.u ?? ""},"${i.state || i.text || ""}","${String(i.value ?? i.size ?? "").replaceAll(MINUS, "-")}"`).concat(x.line ? range(x.line.t.length, i => `"${x.name}",${x.line.t[i]},,,${x.line.v[i]}`) : [])).join("\n"); },
  });

  // ----------------------------------------------------------- market state
  P.msBar = {
    title: "Market state", deps: ["t", "live", "meta"], bare: true,
    mount(b) { b.className += " msbar"; b.onclick = () => { if (S.route !== "state") QL.go("state"); }; },
    draw(b) { if (!D.session) { b.innerHTML = ""; return; } const i = last(); if (b.dataset.i === `${i}|${S.k}`) return; b.dataset.i = `${i}|${S.k}`; b.innerHTML = QL.marketState(i).map(x => `<div title="${esc(x.why)}"><span>${x.label}</span><b class="${x.tone}">${esc(x.state)}</b><small>${esc(x.value)}</small></div>`).join(""); },
  };
  P.msTable = {
    title: "Why the market is classified this way", deps: ["t", "live"], note: "Each word follows from one rule, applied to the seconds before the clock. No rule was fitted, and no strategy reads these words.",
    draw(b) { const i = last(); b.innerHTML = QL.htable([["Dimension", x => x.label, "l"], ["State", x => x.state, x => x.tone], ["Value", x => x.value], ["Why", x => x.why, "l wrap"]], QL.marketState(i)); },
  };
  P.msLanes = QL.lanes({
    title: "State through time", deps: ["view", "t", "market", "live1"], note: "Every change of a state in the visible window. Click to move the clock there.", why: () => "Needs two minutes of data",
    lanes() { const [a, z] = q.view(), key = `${S.meta.name}|${a}|${z}|${D.session.n}`; if (this.key !== key) { this.key = key; this.kept = QL.stateLanes(a, z).map(l => ({ ...l, items: l.items.map(x => ({ ...x, text: x.state, alpha: x.tone ? 0.42 : 0.12, tip: `<b class="${x.tone}">${esc(x.state)}</b><span>${esc(x.value)}</span>` })) })); } const s = D.session; return [{ name: "Mid", h: 1.6, line: { t: this.t = this.t?.length === s.n ? this.t : Float64Array.from(range(s.n, i => i * SEC)), v: s.mid, color: "ink2" }, fmt: v => q.px(v + s.mid_base, 1) }, ...this.kept]; },
  });
  const watch = P.anomalies = {
    title: "Unusual events", deps: ["t", "live1", "meta"], note: "Diagnostic, not a trading signal: plain rules against the recent past. Newest first, last 30 minutes before the clock.",
    mount(b) { b.onclick = e => { const t = e.target.closest("tr[data-i]"); if (t) QL.seek(watch.rows[+t.dataset.i].t); }; }, rows: /** @type {any[]} */ ([]), key: "",
    draw(b) {
      const i = last(), key = `${S.meta.name}|${i}`; if (watch.key === key && b.firstChild) return; watch.key = key; watch.rows = QL.anomalies(i - 1800, i).reverse().slice(0, 60);
      b.innerHTML = watch.rows.length ? QL.htable([["Time", x => clock(x.t, 0), "l"], ["What", x => x.name, "l"], ["Observed", x => x.text, "l"], ["Lasted", x => `${x.last - x.i + 1} s`]], watch.rows, { pick: 1 }) : `<p class="empty">Nothing unusual in the last 30 minutes. Watched: ${Object.values(QL.ANOMALY).map(x => x[0].toLowerCase()).join(", ")}.</p>`;
    },
  };

  // --------------------------------------------------------- command center
  const row = (k, v, c = "", t = "") => `<div${t ? ` title="${esc(t)}"` : ""}><dt>${k}</dt><dd class="${c}">${v}</dd></div>`;
  P.ccStrategy = {
    title: "Strategy", deps: ["t", "exp", "live", "order", "fill"], note: () => { const e = QL.card(S.exp); return S.meta.live ? L.account ? `${QL.name(L.account)}, paper account` : "no paper account chosen" : e ? `${QL.name(e.strategy)}${e.baseline ? ", baseline" : ""}, simulated` : ""; },
    mount(b) { b.onclick = e => { const g = e.target.closest("[data-go]"); if (g) QL.go(g.dataset.go); }; },
    draw(b) {
      const live = S.meta.live, a = live ? L.accounts[L.account] : null, r = D.exp, x = QL.stateNow(), c = QL.cur(), n = r ? r.fills(S.t) : 0, pos = a && S.playing ? a.position : r ? r.position(S.t) : 0, net = a && S.playing ? a.net : r ? r.net(S.t, c.mid) : NaN, rest = r ? r.live(S.t + 1) : [];
      const adv = r ? range(r.nF).filter(f => r.f_maker[f] && r.f_t[f] <= S.t - SEC).slice(-50).map(f => QL.after(f, 1000) - r.f_side[f] * (r.f_mid0[f] - r.f_px[f])).filter(isFinite) : [], lat = live ? L.about[L.account]?.latency_ms : QL.card(S.exp)?.latency_ms, lim = r ? r.card.config.risk.max_pos / r.ins.qty_scale : 0;
      b.innerHTML = `<div class="state"><b class="${QL.STATES[x?.state]?.[0] || ""}" data-go="states">${x?.state || "n/a"}</b><p>${esc(x?.why || "")}${x?.t != null ? `, ${ago(x.t)}` : ""}${x?.from ? `. Before: ${x.from}` : ""}</p></div><dl class="kv two">` +
        row("Position", `${q.size(pos)}${lim ? `, ${pct(Math.abs(pos) / lim, 0)} of limit` : ""}`, Math.abs(pos) > 0.9 * lim && lim ? "warn" : "") + row(live ? "Paper P&L, net" : "P&L at the clock, net", usd(net), sign(net)) +
        row("Orders in the book", rest.length ? rest.slice(0, 2).map(i => `${r.o_side[i] > 0 ? "bid" : "ask"} ${q.px(r.o_px[i])}`).join(", ") : "none") + row("Fills so far", num(a ? a.fills : n, 0)) +
        row("Adverse selection", adv.length ? `${num(mean(adv), 2, true)} ticks` : "no fill yet", adv.length ? sign(mean(adv)) : "", "Move of the mid within one second after our passive fills, seen from our side, last 50") + row("Order delay", lat != null ? `${num(lat, 1)} ms, MODELED` : "n/a") + `</dl><p class="links"><a data-go="${live ? "quote" : "quotes"}">Why this quote</a><a data-go="fills">Inspect an order</a><a data-go="timeline">Time line</a>${live ? `<a data-go="riskmon">Risk</a>` : ""}</p>`;
    },
  };
  P.ccHealth = {
    title: "Is anything wrong?", deps: ["live1", "t", "health", "meta", "model"], note: () => S.meta.live ? "Feed, book, clock and models of this market" : "Recorded data: what the checks found before this study",
    mount(b) { b.onclick = e => { const g = e.target.closest("[data-go]"); if (g) QL.go(g.dataset.go); }; },
    draw(b) {
      const Q = [], add = (ok, name, text, go) => Q.push(`<tr data-go="${go}"><td class="l"><i class="lamp ${ok}"></i></td><td class="l">${name}</td><td class="l wrap">${text}</td></tr>`);
      if (S.meta.live) {
        const u = L.quality, [t, s] = L.state(), h = L.hist[L.hist.length - 1]; add(t, "Feed", `${s}${L.row?.age_ms != null ? `, newest message ${num(L.row.age_ms, 0)} ms old` : ""}`, "feed");
        if (u) { const bad = u.gaps + u.trade_gaps; add(bad ? "warn" : "ok", "Sequence", bad ? `${bad} gaps, ${u.resyncs} books taken again` : `no gap in ${short(u.messages)} messages`, "feed"); const A = u.audits.filter(a => a.different != null), z = A[A.length - 1]; add(z ? z.different ? "bad" : "ok" : "warn", "Book against exchange", z ? `${num(z.total - z.different, 0)} of ${num(z.total, 0)} ${z.what} identical` : "first audit after 30 s", "feed"); add(h?.total > 50 ? "warn" : "ok", "Processing", h ? `${num(h.total, 2)} ms from receipt to done` : "n/a", "delays"); }
        const f = L.model?.metrics?.fill; add(!f?.enough ? "warn" : f.bias_lo > 0 || f.bias_hi < 0 ? "warn" : "ok", "Fill model", f?.enough ? `says ${pct(f.predicted, 0)}, observed ${pct(f.observed, 0)}` : S.meta.level === "L2" ? "cannot be checked on sizes per price" : "first check after four minutes", "validation");
        const n = L.alerts.filter(a => !a.until), w = n.some(a => a.severity === "CRITICAL"); add(n.length ? w ? "bad" : "warn" : "ok", "Alerts", n.length ? n.map(a => a.title).join(", ") : "none open", "observatory");
      } else {
        const m = S.meta, bh = QL.bookHealth(last()), t = D.index.tests?.suites, tot = t && [t.reduce((a, x) => a + x.passed, 0), t.reduce((a, x) => a + x.failed, 0)];
        add(bh.tone || "ok", "Book", `${bh.state}, ${bh.value}`, "book"); add(m.demo ? "warn" : "ok", "Data", m.demo ? "synthetic order flow, not a market" : `${short(m.events || 0)} recorded messages, checks passed`, "data");
        const c = QL.card(S.exp), v = QL.validationOf(m.study)?.metrics?.fill; add(c?.id.includes("~") ? "warn" : "ok", "Result", c?.id.includes("~") ? "display run, not registered" : "reproduced from its record, byte for byte", "provenance");
        add(!v ? "warn" : v.bias_lo > 0 || v.bias_hi < 0 ? "warn" : "ok", "Fill model", v ? `said ${pct(v.predicted, 0)}, observed ${pct(v.observed, 0)} on the validation day` : "not checked for this market", "validation"); if (tot) add(tot[1] ? "bad" : "ok", "Checks", tot[1] ? `${tot[1]} failed` : `${num(tot[0], 0)} passed, 0 failed`, "tests");
        const e = m.headline || ""; if (e) add(e.startsWith("ROBUST") ? "ok" : "warn", "Conclusion", esc(e.toLowerCase()), "verdict");
      }
      b.innerHTML = `<table class="t rows"><tbody>${Q.join("")}</tbody></table>`;
    },
  };

  // -------------------------------------------------------- event time line
  const hidden = new Set(); let slow = 0;
  P.tlLanes = QL.lanes({
    title: "What happened, and in which order", deps: ["view", "t", "market", "exp", "order", "fill"], need: "events", note: () => q.fine(300 * SEC) ? "Click anything: clock, order and all other panels follow. Wheel: zoom." : "Zoom in to five minutes or less",
    why: () => "The window is longer than five minutes. Zoom in with the wheel or the + key.",
    lanes() {
      if (!q.fine(300 * SEC)) return null; const [a, z] = q.view(), r = D.exp, R = QL.happened(a, z), p = D.market.path(a, z), s = D.session, of = k => R.filter(x => x.stage === k), big = Math.max(1e-9, ...of(0).map(x => x.size)), st = QL.strategyStates(), xs = P.msLanes.t?.length === s.n ? P.msLanes.t : (P.msLanes.t = Float64Array.from(range(s.n, i => i * SEC)));
      const pick = x => () => { if (x.fill != null && x.fill >= 0) QL.pickFill(x.fill); else if (x.order != null && x.order >= 0) { set({ order: x.order, fill: -1 }); QL.seek(x.t); } else QL.seek(x.t); }, item = (x, m = {}) => ({ t: x.t, tone: x.tone, tip: `<b>${esc(x.what)}</b><span>${esc(x.value)}</span>`, pick: pick(x), on: x.fill != null && x.fill === S.fill || (x.order === S.order && x.order >= 0 && x.stage === 4), text: x.what, value: x.value, ...m });
      const mark = Math.max(1e-9, ...of(8).map(x => Math.abs(x.v)));
      const out = /** @type {any[]} */ ([{ name: "Market", h: 1.5, line: { t: p.t, v: p.bid.map((b, i) => (b + p.ask[i]) / 2), step: true, color: "ink2" }, fmt: v => q.px(v, 1), items: of(0).map(x => item(x, { size: 0.15 + 0.6 * Math.sqrt(x.size / big), alpha: 0.7 })) }, { name: "Book change", h: 0.6, items: of(1).map(x => item(x, { alpha: 0.75 })) }, { name: "Order flow", h: 0.9, line: { t: xs, v: s.ofi, zero: true, color: "bid" }, fmt: v => `OFI ${num(v, 2, true)}`, items: of(2).map(x => item(x, { w: 2.5 })) }]);
      if (r) {
        const O = []; for (let i = 0; i < r.nO; i++) if (r.o_arrive[i] <= z && !(r.o_end[i] < a) && r.o_status[i] !== 3 && !r.o_aggr[i]) O.push({ t: r.o_arrive[i], u: isFinite(r.o_end[i]) && r.o_end[i] > 0 ? r.o_end[i] : z, row: r.o_side[i] > 0 ? 1 : 0, color: C[r.o_side[i] > 0 ? "bid" : "ask"], alpha: 0.3, on: i === S.order, tip: `<b>${r.o_side[i] > 0 ? "Bid" : "Ask"} ${q.px(r.o_px[i])}</b><span>order ${r.o_id[i]}, ${q.raw(r.o_ahead0[i])} ahead at arrival</span>`, pick: () => { set({ order: i, fill: -1 }); QL.seek(r.o_arrive[i] + 1); } });
        out.push({ name: "Signal", h: 0.8, line: { t: r.o_decide, v: r.w_signal, step: true, zero: true, color: "model" }, fmt: v => `${num(v, 2, true)} ticks` }, { name: "Decision", h: 0.5, items: of(4).map(x => item(x, { color: C.ink2, alpha: 0.8 })) }, { name: "Our order", h: 1.1, items: O });
        if (st) out.push({ name: "Strategy", h: 0.7, items: st.list.map((x, i) => ({ t: x.t, u: st.list[i + 1]?.t ?? st.b, state: x.state, tone: QL.STATES[x.state][0], alpha: 0.35, text: x.state, tip: `<b>${x.state}</b><span>${esc(x.why)}</span>`, pick: () => { if (x.order >= 0) set({ order: x.order, fill: -1 }); QL.seek(x.t); } })) });
        out.push({ name: "Fill", h: 0.6, items: of(7).map(x => item(x, { w: 3, color: C.ours })) }, { name: "Markout, 1 s", h: 0.7, items: of(8).map(x => item(x, { size: 0.25 + 0.75 * Math.abs(x.v) / mark, w: 3 })) }, { name: "Net P&L", h: 1, line: { t: r.e_t, v: r.e_net, color: "ours" }, fmt: v => usd(v) });
      }
      return out;
    },
  });
  P.tlTable = {
    title: "Event list", deps: ["view", "t", "market", "exp", "order"], need: "events", note: () => { const s = S.order >= 0 && only ? "selected order only" : `${num(api0?.n || 0, 0)} events`; return `${s}, newest first. Select one to move everything there.`; },
    tools: `<label><input type="checkbox" data-r="only"> this order only</label><span class="seg" data-r="st"></span>`,
    mount(b, api) {
      api0 = api; $("[data-r=only]", api.root).onchange = e => { only = e.target.checked; api.key = ""; api.draw(); }; const st = $("[data-r=st]", api.root); st.innerHTML = QL.STAGES.map((s, i) => `<button data-i="${i}" class="${hidden.has(i) ? "" : "on"}">${s}</button>`).join(""); st.onclick = e => { const i = +e.target.dataset.i; if (!e.target.dataset.i) return; hidden.has(i) ? hidden.delete(i) : hidden.add(i); e.target.classList.toggle("on"); api.key = ""; api.draw(); };
      api.table = QL.table(b, { name: "timeline", newest: true, cols: [["Time", x => clock(x.t, 6), "l"], ["Before the clock", x => span(S.t - x.t)], ["Stage", x => QL.STAGES[x.stage], "l"], ["What", x => x.what, "l"], ["Value", x => x.value], ["Order", x => x.order != null ? D.exp?.o_id[x.order] ?? "" : ""]], cls: x => `${x.fill != null ? "ours" : ""}${x.order != null && x.order === S.order ? " on" : ""}`, pick: x => { if (x.fill != null) QL.pickFill(x.fill); else { if (x.order != null) set({ order: x.order, fill: -1 }); QL.seek(x.t); } } });
    },
    draw(b, api) {
      if (!q.fine(300 * SEC)) { api.table.show([], 0); return; } const [a, z] = q.view(), key = `${a}|${z}|${D.market.info.k}|${D.exp?.card.id}|${D.exp?.nO}|${D.market.n}|${only ? S.order : ""}|${[...hidden]}`;
      if (api.key !== key) { const now = performance.now(); if (S.meta.live && S.playing && now - slow < 400) return; slow = now; api.key = key; api.all = QL.happened(a, z).filter(x => !hidden.has(x.stage) && (!only || S.order < 0 || x.order === S.order)); api.at = Float64Array.from(api.all, x => x.t); }
      api.n = upper(api.at, S.t); api.table.show(api.all, api.n);
    },
  };
  let only = false, api0 = /** @type {any} */ (null);

  // --------------------------------------------------------- strategy state
  P.stNow = {
    title: "Strategy state", deps: ["t", "exp", "live"], need: "exp", note: "The state follows from the orders, their places in the queue and the best prices.",
    draw(b) {
      const x = QL.stateNow(); if (!x) { b.innerHTML = `<p class="empty">The events at this moment are not loaded</p>`; return; }
      const path = ["IDLE", "SIGNAL", "QUOTING", "WAITING", "QUEUE", "PARTIAL FILL", "FILLED", "EXITING", "HALTED"], now = x.t != null && Math.abs(S.t - x.t) < 60 * SEC ? QL.marketState(Math.max(0, Math.floor(x.t / SEC) - 1)) : null;
      b.innerHTML = `<div class="machine">${path.map(s => `<span class="${s === x.state ? "now " + QL.STATES[s][0] : s === x.from ? "was" : ""}" title="${esc(QL.STATES[s][1])}">${s}</span>`).join("")}</div>` + kv([["Current state", x.state], ["Meaning", QL.STATES[x.state][1]], ["Previous state", x.from || "n/a"], ["Since", x.t != null ? `${clock(x.t, 6)}, ${ago(x.t)}` : "n/a"], ["Reason", esc(x.why)]]) + (now ? `<h4>Market when it changed</h4>` + kv(now.map(m => [m.label, `${m.state}, ${m.value}`])) : "");
    },
  };
  P.stLog = {
    title: "Transitions", deps: ["t", "view", "exp", "market"], need: "events", note: "Select one: the clock goes there, and book, order and market state show that moment.",
    mount(b, api) { b.onclick = e => { const t = e.target.closest("tr[data-i]"); if (!t) return; const x = api.rows[+t.dataset.i]; if (x.fill >= 0) QL.pickFill(x.fill); else { if (x.order >= 0) set({ order: x.order, fill: -1 }); QL.seek(x.t); } }; },
    draw(b, api) { const s = QL.strategyStates(); if (!s) { b.innerHTML = `<p class="empty">No order of ours in this window</p>`; return; } const l = s.list.filter(x => x.t <= S.t).slice(-160); api.rows = l.map((x, i) => ({ ...x, d: (l[i + 1]?.t ?? S.t) - x.t })).reverse(); b.innerHTML = api.rows.length ? QL.htable([["Time", x => clock(x.t, 6), "l"], ["From", x => x.from || "", "l"], ["To", x => x.state, x => "l " + QL.STATES[x.state][0]], ["Lasted", x => span(x.d)], ["Reason", x => x.why, "l"]], api.rows, { pick: 1 }) : `<p class="empty">Nothing before the clock in this window</p>`; },
  };
  P.stShare = {
    title: "Time in each state", deps: ["view", "exp", "market"], need: "events", note: "Visible window, up to five minutes.",
    chart: () => { const s = QL.strategyStates(); if (!s || !s.list.length) return null; const T = {}; s.list.forEach((x, i) => { T[x.state] = (T[x.state] || 0) + (s.list[i + 1]?.t ?? s.b) - x.t; }); const k = Object.keys(T).sort((a, b) => T[a] - T[b]), tot = k.reduce((a, x) => a + T[x], 0); return { x: { kind: "num", min: 0, fmt: v => pct(v, 0) }, y: { cats: k, min: -0.5, max: k.length - 0.5 }, fixed: true, marks: [{ type: "rows", v: k.map(x => T[x] / tot), color: i => C[tone[QL.STATES[k[i]][0]] || "ink3"], tag: i => pct(T[k[i]] / tot), tip: i => `<b>${span(T[k[i]])}</b> ${k[i]}` }] }; },
  };

  // --------------------------------------------------------- order inspector
  P.orderLife = {
    title: "Life of one order", deps: ["t", "order", "fill", "exp", "market"], need: "exp",
    note: () => { const i = QL.focus(), r = D.exp; return i < 0 ? "" : `Order ${r.o_id[i]}. Select a line to move the clock there.`; },
    tools: `<button data-o="-1">Previous</button><button data-o="1">Next</button><button data-o="now">At the clock</button><label>Order <input data-r="id" size="7" inputmode="numeric" aria-label="Order number"></label>`,
    mount(b, api) {
      const go = i => { if (i >= 0 && i < D.exp.nO) QL.pickOrder(i); };
      $(".tools", api.root).onclick = e => { const k = e.target.dataset.o; if (!k) return; if (k === "now") { set({ order: -1, fill: -1 }); return; } go(QL.focus() + +k); };
      $("[data-r=id]", api.root).onkeydown = e => { if (e.key !== "Enter") return; const i = D.exp.index(+e.target.value); if (i < 0) QL.toast("This order is not in the loaded window"); else go(i); e.target.blur(); };
      b.onclick = e => { const t = e.target.closest("tr[data-t]"); if (t && t.dataset.t) { set({ order: QL.focus() }); QL.seek(+t.dataset.t); } };
    },
    draw(b) {
      const i = QL.focus(), r = D.exp; if (i < 0) { b.innerHTML = `<p class="empty">No order yet</p>`; return; }
      const buy = r.o_side[i] > 0, dt = r.o_decide[i], ar = r.o_arrive[i], end = r.o_end[i], st = r.o_status[i], own = r.byOrder.get(i) || [], lat = r.card.config.latency || {}, p = !r.o_aggr[i] && st !== 3 && D.market?.covers(ar) ? QL.queuePath(i) : null, rows = [], u = q.raw;
      const add = (stage, t, what, value, c = "") => rows.push(`<tr data-t="${t != null && isFinite(t) ? t : ""}" class="${t != null && t <= S.t ? "" : "off"}"><td class="l">${stage}</td><td>${t != null && isFinite(t) ? clock(t, 6) : ""}</td><td>${t != null && isFinite(t) ? "+" + span(t - dt) : ""}</td><td class="l">${what}</td><td class="${c}">${value}</td></tr>`);
      add("Created", dt, `market ${q.px(r.o_mid[i], 1)}, spread ${num(r.o_spread[i], 1)} ticks, imbalance ${num(r.o_imb[i], 2, true)}`, `inventory ${u(r.o_pos[i])}`);
      add("Signal", dt, r.contrib.length ? "sum of the weighted signals" : "this strategy uses none", r.contrib.length ? `${num(r.w_signal[i], 2, true)} ticks` : "none");
      add("Decision", dt, `reservation ${q.px(r.o_res[i], 2)}, half spread ${num(r.o_half[i], 2)} ticks`, `${buy ? "BUY" : "SELL"} ${u(r.o_qty[i])} at ${q.px(r.o_px[i])}`, buy ? "bidtx" : "asktx");
      add("Latency", isFinite(ar) ? ar : null, `decision ${span(lat.decision_ns || 0)}, network ${span(lat.network_ns || 0)}, exchange ${span(lat.exchange_ns || 0)}${lat.jitter ? ", with jitter" : ""}`, isFinite(ar) ? span(ar - dt) : "on its way");
      if (st === 3) add("Rejected", ar, "it would have traded at once, and quotes are passive only", "rejected", "warn");
      else if (isFinite(ar)) {
        add("Arrival", ar, `mid had moved ${num(r.o_mid2[i] - r.o_mid[i], 1, true)} ticks`, r.o_aggr[i] ? "market order" : ["behind the best price", "at the best price", "new best price"][r.o_join[i]]);
        if (!r.o_aggr[i]) {
          add("Queue position", ar, `forecast: ${pct(r.o_pfill[i], 0)} chance of a fill within 10 s`, `${u(r.o_ahead0[i])} ahead`);
          if (p) { const j = Math.max(0, upper(p.t, S.t) - 1), now = S.t >= ar && (!isFinite(end) || S.t <= end); add("Queue changes", p.t[now ? j : p.t.length - 1], `traded ahead ${u(p.traded[now ? j : p.t.length - 1])}, cancelled ahead ${u(p.gone[now ? j : p.t.length - 1])}, ${num(now ? j : p.t.length - 1, 0)} changes`, `${u(p.ahead[now ? j : p.t.length - 1])} ahead, ${u(p.behind[now ? j : p.t.length - 1])} behind`); }
          else add("Queue changes", isFinite(end) ? end : null, `traded ahead ${u(r.o_exec[i])}, cancelled ahead ${u(r.o_cancel[i])}`, `${u(r.o_ahead1[i])} ahead at the end`);
        }
        for (const s of r.shrunk.get(i) || []) add("Reduced", r.r_t[s], "made smaller in place, which keeps the place in line", u(r.r_qty[s]));
        let done = 0; own.forEach((f, n) => { done += r.f_qty[f]; const whole = st !== 2 && n === own.length - 1 && r.left(i, r.f_t[f]) <= 0; add(whole ? "Full fill" : "Partial fill", r.f_t[f], `${QL.Run.REASON[r.f_reason[f]]}, after ${span(r.f_age[f])} in the book, fee ${usd(r.p_fee[f], 4)}`, `${u(r.f_qty[f])} at ${q.px(r.f_px[f])}, ${u(done)} of ${u(r.o_qty[i])}`, "ourtx"); });
        if (st === 2) add("Cancelled", end, own.length ? "the rest was cancelled" : "never filled", `${u(r.left(i, end - 1))} taken back`);
        if (st === 0 || (st === 5 && !isFinite(end))) add("Open", null, "still in the book", u(r.left(i, S.t)));
        const w = f => r.p_spread[f] + r.p_slip[f] + r.p_adverse[f] + r.p_inventory[f] + r.p_fee[f] + r.p_impact[f];
        if (own.length) { const v = ms => { let a = 0, n = 0; for (const f of own) { const x = QL.after(f, ms); if (isFinite(x)) { a += x * r.f_qty[f]; n += r.f_qty[f]; } } return n ? a / n : NaN; }; add("Markout", own.length ? r.f_t[own[own.length - 1]] + SEC : null, `10 ms ${num(v(10), 2, true)}, 100 ms ${num(v(100), 2, true)}, 10 s ${num(v(10000), 2, true)} ticks`, `${num(v(1000), 2, true)} ticks after 1 s`, sign(v(1000))); const t = own.reduce((s, f) => s + w(f), 0), g = k => own.reduce((s, f) => s + r[k][f], 0); add("P&L", null, `spread ${usd(g("p_spread") + g("p_slip"), 3)}, adverse ${usd(g("p_adverse"), 3)}, inventory ${usd(g("p_inventory"), 3)}, fee and impact ${usd(g("p_fee") + g("p_impact"), 3)}`, usd(t, 3), sign(t)); }
        else add("P&L", null, "an order without a fill earns and costs nothing", usd(0, 2));
      }
      b.innerHTML = `<table class="t life"><thead><tr><th class="l">Stage</th><th>Time</th><th>After creation</th><th class="l">What happened</th><th>Result</th></tr></thead><tbody>${rows.join("")}</tbody></table>`;
    },
  };

  // ------------------------------------------------------- model validation
  // The forecasts are those the strategies use. Study: fitted on the training session, judged on the validation session. Live: the
  // same models on the last ten minutes. A recorded live session carries its own judgment.
  let all = /** @type {any} */ (null), asked = false, metric = "fill", cut = "all", kind = "passive", recorded = /** @type {any} */ ({});
  const load = () => { if (all || asked) return; asked = true; QL.need("validation").then(d => { all = d.markets; touch("model"); }, () => { all = {}; touch("model"); }); };
  QL.validationOf = name => { load(); return all?.[name] || null; };
  const liveSession = id => { if (!id) return null; if (recorded[id] === undefined) { recorded[id] = null; QL.api(`live/file/${id}/model.json`).then(r => { recorded[id] = r?.error ? null : r; touch("model"); }); } return recorded[id]; };
  /** The judgment that belongs to what is on the screen: [data, where it comes from]. */
  const current = () => { if (S.meta?.live) return [L.model, "live, last ten minutes", "OBSERVED"]; if (S.meta?.live_session) return [liveSession(S.meta.live_session), "recorded live session", "OBSERVED"]; return [QL.validationOf(S.meta?.study), "validation session of the study", "OBSERVED"]; };
  const K = QL.MODELS = {
    fill: ["Fill within 10 s", "probability", v => pct(v, 1), "Logistic model: queue ahead, spread, imbalance, recent trades"], markout: ["Value of a fill after 1 s", "ticks", v => num(v, 2, true), "Linear model: imbalance, queue ahead, spread, volatility"], capture: ["Spread earned at the fill", "ticks", v => num(v, 2, true), "Half the spread when the order was placed"],
    volatility: ["Volatility, next minute", "ticks/\u221as", v => num(v, 2), "The sigma that sets the width of the quotes"], queue: ["Queue ahead that is gone after 10 s", "share", v => pct(v, 1), "Depletion model that sees sizes only, against the real order-by-order queue"], signal_1s: ["Mid move, 1 s", "ticks", v => num(v, 3, true), "Weighted signals"], signal_10s: ["Mid move, 10 s", "ticks", v => num(v, 3, true), "Weighted signals"], spread: ["Spread", "ticks", v => num(v, 2), "Median spread of the training window"],
  };
  const judge = m => !m?.enough ? ["too few", "na"] : m.bias_lo == null ? ["no interval", "na"] : m.bias_lo > 0 ? ["too high", "warn"] : m.bias_hi < 0 ? ["too low", "warn"] : ["unbiased", "ok"];
  const empty = b => { b.innerHTML = `<p class="empty">${S.meta?.live ? S.meta.level === "L2" ? "This exchange publishes sizes per price. Fills and queues cannot be observed there." : "The first judgment comes after about four minutes of live data." : all ? "No judgment for this market." : "Loading"}</p>`; };
  P.mvTable = {
    title: "Models against what happened", deps: ["model", "meta", "live1"], note: () => { const [d, t] = current(); return d ? `${t}, ${num((d.window[1] - d.window[0]) / 6e10, 0)} minutes. Fitted before, applied unchanged. Select a model.` : t; },
    mount(b, api) { b.onclick = e => { const t = e.target.closest("tr[data-i]"); if (t) { metric = api.k[+t.dataset.i]; touch("model"); } }; },
    draw(b, api) {
      const [d] = current(); if (!d?.metrics || !Object.keys(d.metrics).length) return empty(b);
      const k = api.k = Object.keys(K).filter(x => d.metrics[x]), m = x => d.metrics[x], f = x => K[x][2];
      b.innerHTML = QL.htable([["Quantity", x => K[x][0], "l"], ["Unit", x => K[x][1], "l"], ["Predicted", x => m(x).enough ? f(x)(m(x).predicted) : "n/a"], ["Observed", x => m(x).enough ? f(x)(m(x).observed) : "n/a"], ["Bias", x => m(x).enough ? f(x)(m(x).bias) : "n/a"], ["95% interval of the bias", x => m(x).bias_lo != null ? `${f(x)(m(x).bias_lo)} to ${f(x)(m(x).bias_hi)}` : "n/a"], ["RMSE", x => m(x).enough ? num(m(x).rmse, 3) : "n/a"], ["Better than the average alone", x => m(x).skill == null ? "n/a" : num(100 * m(x).skill, 1, true) + "%", "s"], ["Slope", x => m(x).slope == null ? "n/a" : num(m(x).slope, 2)], ["Cases", x => num(m(x).n, 0)], ["Judgment", x => judge(m(x))[0], x => judge(m(x))[1]]], k, { pick: 1, on: x => x === metric }) + (d.note ? `<p class="fine">${esc(d.note)}</p>` : "");
    },
  };
  P.mvCurve = {
    title: "Predicted against observed", deps: ["model", "meta", "live1"], note: () => `${K[metric][0]}. Dots: groups of equal forecast, with 95% intervals. On the line the forecast is right.`, why: () => metric === "spread" ? "One number for all moments: there is no curve" : "No judgment to show",
    chart: () => { const m = current()[0]?.metrics?.[metric]; if (!m?.rows?.length) return null; const R = m.rows, f = K[metric][2], v = R.flatMap(r => [r.predicted, r.observed, r.lo, r.hi]).filter(x => x != null), lo = Math.min(...v), hi = Math.max(...v), big = Math.max(...R.map(r => r.n)); return { x: { kind: "num", label: `predicted, ${K[metric][1]}`, fmt: f }, y: { label: "observed", fmt: f }, marks: [{ type: "line", name: "Forecast is right", x: [lo, hi], y: [lo, hi], color: C.ink3, dash: [4, 3], quiet: true }, ...R.filter(r => r.lo != null).map(r => ({ type: "line", quiet: true, x: [r.predicted, r.predicted], y: [r.lo, r.hi], color: C.ours, w: 1.4 })), { type: "dots", name: "Observed", x: R.map(r => r.predicted), y: R.map(r => r.observed), r: i => 3 + 5 * Math.sqrt(R[i].n / big), color: C.ours, tip: i => `<div><b>${f(R[i].observed)}</b><span>observed</span></div><div><b>${f(R[i].predicted)}</b><span>predicted</span></div><div><b>${num(R[i].n, 0)}</b><span>cases</span></div>` }] }; },
  };
  const markets = () => all ? D.index.datasets.filter(d => !d.demo && all[d.name]?.metrics) : [];
  P.mvMarkets = {
    title: "The same model on every market", deps: ["model", "meta"], note: () => `${K[metric][0]}: each market on its validation session. Yellow line: the difference is more than chance.`, why: () => all ? "No judgment to show" : "Loading",
    chart: () => { load(); const M = markets().filter(d => all[d.name].metrics[metric]?.enough).sort((a, b) => all[a.name].metrics[metric].observed - all[b.name].metrics[metric].observed); if (!M.length) return null; const m = d => all[d.name].metrics[metric], f = K[metric][2], v = M.flatMap(d => [m(d).predicted, m(d).observed]), log = Math.min(...v) > 0 && Math.max(...v) / Math.min(...v) > 60; return { x: { kind: log ? "log" : "num", label: K[metric][1] + (log ? ", logarithmic" : ""), fmt: f }, y: { cats: M.map(d => QL.studyLabel(d.name)), min: -0.5, max: M.length - 0.5 }, fixed: true, marks: [...[["ok", C.ink3], ["warn", C.warn]].map(([k, color]) => ({ type: "whisk", color, items: M.map((d, i) => ({ i, d })).filter(x => (judge(m(x.d))[1] === "ok") === (k === "ok")).map(x => ({ i: x.i, lo: Math.min(m(x.d).predicted, m(x.d).observed), hi: Math.max(m(x.d).predicted, m(x.d).observed) })) })), { type: "dots", name: "Predicted", x: M.map(d => m(d).predicted), y: range(M.length), r: 3.5, color: C.model, tip: i => `<b>${f(m(M[i]).predicted)}</b> predicted, ${QL.studyLabel(M[i].name)}` }, { type: "dots", name: "Observed", x: M.map(d => m(d).observed), y: range(M.length), r: 3.5, color: C.ours, tip: i => `<b>${f(m(M[i]).observed)}</b> observed, ${QL.studyLabel(M[i].name)}` }] }; },
  };
  P.mvAll = {
    title: "Error by market and model", deps: ["model", "meta"], note: "Bias in units of the typical outcome. Yellow: the 95% interval excludes zero. A model can be unbiased and still add little: see the column of the first table.",
    mount(b) { b.onclick = e => { const t = e.target.closest("td[data-m]"); if (t) { metric = t.dataset.m; touch("model"); } }; },
    draw(b) { load(); const M = markets(), k = Object.keys(K); if (!M.length) return empty(b); b.innerHTML = `<table class="t heat"><thead><tr><th class="l">Market</th>${k.map(x => `<th>${K[x][0].replace(/(.{12,}?) /, "$1<br>")}</th>`).join("")}</tr></thead><tbody>${M.map(d => `<tr class="${d.name === S.meta?.study ? "on" : ""}"><td class="l">${esc(QL.studyLabel(d.name))}</td>${k.map(x => { const m = all[d.name].metrics[x], z = judge(m); return `<td data-m="${x}" class="${z[1]}" title="${z[0]}">${m?.enough ? num(m.bias / (m.spread_of_outcomes || 1), 2, true) : "n/a"}</td>`; }).join("")}</tr>`).join("")}</tbody></table>`; },
  };
  P.fcCurve = {
    title: "Fill probability: forecast against outcome", deps: ["model", "meta", "live1"], note: () => { const m = current()[0]?.fill?.all; return m?.enough ? `Brier ${num(m.brier, 3)} against ${num(m.brier_of_the_average, 3)} for the average alone. Calibration error ${pct(m.ece, 1)}.` : ""; }, why: () => S.meta?.level === "L2" ? "Sizes per price only: nobody can say whether an order would have been filled" : "No judgment to show",
    chart: () => { const F = current()[0]?.fill; if (!F?.all?.enough) return null; const R = F.all.rows, ok = R.filter(r => r.lo != null), S2 = Object.entries(F.side).filter(([, m]) => m.enough); return { x: { kind: "num", label: "forecast", min: 0, max: 1, fmt: v => pct(v, 0) }, y: { label: "filled within 10 s", min: 0, max: 1, fmt: v => pct(v, 0) }, marks: [{ type: "line", quiet: true, name: "Perfect", x: [0, 1], y: [0, 1], color: C.ink3, dash: [4, 3] }, ok.length > 1 && { type: "band", name: "95% interval", x: ok.map(r => r.predicted), lo: ok.map(r => r.lo), hi: ok.map(r => r.hi), color: C.ours, alpha: 0.16 }, { type: "line", name: "All orders", x: R.map(r => r.predicted), y: R.map(r => r.observed), color: C.ours, w: 2, points: 3.5 }, ...S2.map(([k, m]) => ({ type: "line", name: k === "buy" ? "Bids" : "Asks", x: m.rows.map(r => r.predicted), y: m.rows.map(r => r.observed), color: k === "buy" ? C.bid : C.ask, w: 1.2, points: 2 }))].filter(Boolean) }; },
  };
  P.fcDeciles = {
    title: "Forecast in ten steps", deps: ["model", "meta", "live1"], note: "How many orders got which forecast, and how many of them were filled.",
    draw(b) { const F = current()[0]?.fill; if (!F?.all?.enough) return empty(b); const R = F.all.rows; b.innerHTML = QL.htable([["Forecast", r => `${10 * r.bucket} to ${10 * r.bucket + 10}%`, "l"], ["Orders", r => num(r.n, 0)], ["Share", r => pct(r.n / F.all.n, 0)], ["Said", r => pct(r.predicted, 1)], ["Filled", r => pct(r.observed, 1)], ["95% interval", r => r.lo != null ? `${pct(r.lo, 0)} to ${pct(r.hi, 0)}` : "too few"], ["Error", r => num(100 * (r.predicted - r.observed), 1, true) + " pt", r => r.lo != null && (r.predicted < r.lo || r.predicted > r.hi) ? "warn" : ""]], R); },
  };
  const QNAME = { fifo: "FIFO, the real queue", probabilistic: "Probabilistic", depletion: "Depletion", conservative: "Conservative" };
  P.fcSplit = {
    title: "Where is the forecast wrong?", deps: ["model", "meta", "live1"], note: "The same forecasts by side, regime, queue model and market. Yellow: the interval of the bias excludes zero.",
    draw(b) {
      load(); const F = current()[0]?.fill, T = m => m?.enough;
      const table = (name, R) => R.length ? QL.htable([[name, x => x[0], "l"], ["Orders", x => num(x[1].n, 0)], ["Said", x => pct(x[1].predicted, 1)], ["Filled", x => pct(x[1].observed, 1)], ["Bias", x => num(100 * x[1].bias, 1, true) + " pt", x => judge(x[1])[1] === "ok" ? "" : "warn"], ["Brier", x => num(x[1].brier, 3)], ["Average alone", x => num(x[1].brier_of_the_average, 3)], ["Calibration error", x => pct(x[1].ece, 1)], ["Judgment", x => judge(x[1])[0], x => judge(x[1])[1]]], R) : "";
      const cuts = F ? table("Side", Object.entries(F.side || {}).filter(([, m]) => T(m)).map(([k, m]) => [k === "buy" ? "bids" : "asks", m])) + table("Regime", Object.entries(F.regime || {}).filter(([, m]) => T(m))) : "";
      const models = F?.queue_model?.fifo ? QL.htable([["Queue model", x => QNAME[x[0]], "l"], ["Fills it gives", x => pct(x[1].share, 1)], ["Real queue", x => pct(x[1].observed, 1)], ["Same outcome", x => pct(x[1].agrees, 1)], ["Fills that did not happen", x => pct(x[1].false_fills, 2)], ["Fills it missed", x => pct(x[1].missed_fills, 2)], ["Queue ahead gone", x => x[1].gone == null ? "n/a" : pct(x[1].gone, 1)]], Object.entries(F.queue_model)) + `<p class="fine">FIFO: every order is visible. The others see sizes only, as on a price-level feed.</p>` : "";
      const m = markets().filter(d => T(all[d.name].metrics.fill)).map(d => [QL.studyLabel(d.name), all[d.name].metrics.fill]); if (!cuts && !m.length) return empty(b);
      b.innerHTML = cuts + (models ? `<h4>Queue models</h4>` + models : "") + (m.length ? `<h4>Every market, validation session of its study</h4>` + table("Market", m) : "");
    },
  };
  const cell = () => current()[0]?.markout?.[kind]?.[cut];
  P.mkCal = {
    title: "Value of a fill: expected and observed", deps: ["model", "meta", "live1"], note: () => `${kind === "passive" ? "Limit orders that were filled" : "Market orders"}, ${cut === "all" ? "both sides" : cut}. Expected: average of the training session.`, why: () => S.meta?.level === "L2" ? "Fills cannot be observed on sizes per price" : "No judgment to show",
    chart: () => { const R = cell(); if (!R) return null; const o = R.filter(r => r.observed != null), e = R.filter(r => r.expected != null), z = o.filter(r => r.lo != null); return { x: { kind: "log", label: "after the fill", fmt: v => span(v * MS) }, y: { label: "ticks", zero: true }, marks: [z.length > 1 && { type: "band", name: "95% interval", x: z.map(r => r.ms), lo: z.map(r => r.lo), hi: z.map(r => r.hi), color: C.ours, alpha: 0.16 }, { type: "line", name: "Expected", x: e.map(r => r.ms), y: e.map(r => r.expected), color: C.model, dash: [5, 3], points: 3, w: 1.6 }, { type: "line", name: "Observed", x: o.map(r => r.ms), y: o.map(r => r.observed), color: C.ours, points: 3.5, w: 2 }, { type: "hline", y: 0, color: C.line2, free: true }].filter(Boolean) }; },
  };
  P.mkTable = {
    title: "By horizon", deps: ["model", "meta", "live1"], tools: `<span class="seg" data-r="kind"><button data-k="passive">Passive</button><button data-k="aggressive">Aggressive</button></span><select data-r="cut" aria-label="Orders"></select>`,
    mount(b, api) { void b; $("[data-r=kind]", api.root).onclick = e => { if (e.target.dataset.k) { kind = e.target.dataset.k; touch("model"); } }; $("[data-r=cut]", api.root).onchange = e => { cut = e.target.value; e.target.blur(); touch("model"); }; },
    draw(b, api) { $$("[data-r=kind] button", api.root).forEach(x => x.classList.toggle("on", x.dataset.k === kind)); const M = current()[0]?.markout?.[kind], s = $("[data-r=cut]", api.root); if (!M) return empty(b); const h = Object.keys(M).map(k => `<option value="${k}">${k === "all" ? "both sides, all regimes" : k}</option>`).join(""); if (s.innerHTML !== h) s.innerHTML = h; if (!M[cut]) cut = "all"; s.value = cut; b.innerHTML = QL.htable([["After", r => span(r.ms * MS), "l"], ["Expected", r => num(r.expected, 2, true)], ["Observed", r => num(r.observed, 2, true)], ["Error", r => num(r.error, 2, true), r => r.lo != null && r.expected != null && (r.expected < r.lo || r.expected > r.hi) ? "warn" : ""], ["95% interval, observed", r => r.lo != null ? `${num(r.lo, 2, true)} to ${num(r.hi, 2, true)}` : "n/a"], ["Fills", r => num(r.n, 0)]], M[cut]) + `<p class="fine">Ticks per fill. Yellow: the expected value lies outside the interval of what was observed.</p>`; },
  };
  P.mkAll = {
    title: "Error after one second, every market", deps: ["model", "meta"], note: () => `Expected minus observed value of a ${kind} fill, in ticks, with the interval of the observed average.`, why: () => all ? "No judgment to show" : "Loading",
    chart: () => { load(); const M = markets().map(d => ({ d, r: all[d.name].markout?.[kind]?.[cut]?.[6] })).filter(x => x.r?.error != null && x.r.lo != null), sc = x => x.d.stats.spread_ticks || 1; if (!M.length) return null; M.sort((a, b) => a.r.error / sc(a) - b.r.error / sc(b)); const far = QL.quantile(QL.sorted(M.map(x => Math.max(Math.abs(x.r.expected - x.r.hi), Math.abs(x.r.expected - x.r.lo)) / sc(x))), 0.85) * 1.6, clip = v => Math.max(-far, Math.min(far, v)); return { x: { kind: "num", label: "expected minus observed, in average spreads; values beyond the axis stand at its end", min: -far * 1.04, max: far * 1.04 }, y: { cats: M.map(x => QL.studyLabel(x.d.name)), min: -0.5, max: M.length - 0.5 }, fixed: true, marks: [{ type: "vline", x: [0], color: C.ink3, free: true }, ...[false, true].map(off => ({ type: "whisk", color: off ? C.warn : C.ink3, items: M.map((x, i) => ({ x, i })).filter(({ x }) => (x.r.expected < x.r.lo || x.r.expected > x.r.hi) === off).map(({ x, i }) => ({ i, lo: clip((x.r.expected - x.r.hi) / sc(x)), hi: clip((x.r.expected - x.r.lo) / sc(x)) })) })), { type: "dots", name: "Error", x: M.map(x => clip(x.r.error / sc(x))), y: range(M.length), r: 4, color: C.ours, tip: i => `<div><b>${num(M[i].r.expected, 2, true)}</b><span>expected, ticks</span></div><div><b>${num(M[i].r.observed, 2, true)}</b><span>observed</span></div>` }] }; },
  };

  // ------------------------------------------------------------ provenance
  /** The chain behind the numbers on the screen. */
  const one = s => { const p = [...new Set(String(s || "n/a").split(";").map(x => x.trim()))]; return p[0] + (p.length > 1 ? `, and ${p.length - 1} more days` : ""); };
  QL.chainOf = () => {
    const m = S.meta, c = QL.card(S.exp), I = D.index, a = L.about?.[L.account];
    if (!m) return [];
    if (m.live) return [["Source", m.title || m.venue, [["Feed", m.level === "L3" ? "public, order by order" : "public, sizes per price"], ["Label", "LIVE DATA"]]], ["Dataset", "in memory", [["Recording", L.recorder ? L.recorder.id : "not recorded"], ["Events", num(D.market?.info.total ?? 0, 0)]]], ["Session", new Date(m.t0 / 1e6).toISOString().slice(0, 19).replace("T", " "), [["Clock", "exchange, UTC"]]], ["Config", a?.config_hash || "no account", [["Study config", a?.deployment?.research_hash || "live calibration"], ["Settings", a?.settings || "n/a"]]], ["Code version", I.engine, [["Live package", a?.deployment?.live_code || "n/a"]]], ["Experiment", L.account ? `paper account ${L.account}` : "none", [["Execution", "PAPER EXECUTION"]]], ["Result", usd(L.accounts[L.account]?.net), [["Paper fills", num(L.accounts[L.account]?.fills, 0)]]]];
    const kindOf = { itch: "Nasdaq TotalView-ITCH 5.0, order by order", lobster: "LOBSTER sample of Nasdaq, order by order", bitstamp: "Bitstamp public feed, order by order", demo: "generated by this program" }[m.source_key] || m.source || m.venue;
    return [["Source", kindOf, [["Venue", m.venue], ["Label", m.demo ? "DEMO DATA" : "REAL DATA"], ["Original", one(m.source)]]], ["Dataset", c?.dataset || m.study || m.name, [["Content hash", c?.sha || m.sha || "n/a"], ["File", `data/normalized/${m.study || m.name}*.npy`], ["Messages", num(m.events, 0)]]], ["Session", new Date(m.t0 / 1e6).toISOString().slice(0, 10), [["From", clock(0, 0)], ["To", clock(q.len(), 0)], ["Role", c?.role || "n/a"]]], ["Config", c?.config_hash || "n/a", [["Strategy", c ? QL.name(c.strategy) : "n/a"], ["Latency", c ? `${num(c.latency_ms, 1)} ms, MODELED` : "n/a"], ["Queue model", c?.queue || "n/a"], ["Fees", c ? QL.feeText(c.config?.fees) : "n/a"], ["Seed", String(c?.seed ?? "n/a")]]], ["Code version", c?.engine || I.engine, [["Engine now", I.engine], ["Results equal", "proven by re-running, see Checks"]]], ["Experiment", c ? c.id.includes("~") ? "display run" : c.id : "n/a", [["Registered", c?.created?.slice(0, 19).replace("T", " ") || "n/a"], ["Record", c && !c.id.includes("~") ? `experiments/${c.id}/experiment.json` : "not registered"]]], ["Result", usd(c?.results?.pnl_net), [["Net P&L of the session", usd(c?.results?.pnl_net)], ["Built", I.built?.slice(0, 16).replace("T", " ")]]]];
  };
  P.pvChain = {
    title: "From the source to the result", deps: ["meta", "exp", "live1"], note: "Every box names what it was made from. The hashes change when a single byte does.",
    draw(b) { const x = QL.chainOf(); b.innerHTML = `<div class="prov">${x.map(([k, v, r]) => `<div><h5>${k}</h5><b>${esc(v)}</b><dl>${r.map(([a, z]) => `<div><dt>${esc(a)}</dt><dd>${esc(z)}</dd></div>`).join("")}</dl></div>`).join("")}</div>`; },
  };
  const WHERE = [["Net P&L", "pnl_net", "sum of all fills and the final position at the mid, minus fees and impact", usd], ["Gross P&L", "pnl_gross", "before fees and impact", usd], ["Spread earned", "pnl_spread_capture", "side \u00d7 (mid before the fill \u2212 fill price) \u00d7 size", usd], ["Adverse selection", "pnl_adverse_selection", "side \u00d7 (mid after 1 s \u2212 mid before the fill) \u00d7 size", usd], ["Inventory", "pnl_inventory", "what the position earned from later mid moves", usd], ["Slippage", "pnl_slippage", "market orders against the mid", usd], ["Impact", "pnl_impact", "MODELED cost of our own size", usd], ["Fees", "pnl_fees", "MODELED fee schedule", usd], ["Sharpe of the session", "sharpe_session", "mean over deviation of the P&L per minute, times \u221aminutes", v => num(v, 2)], ["Largest drawdown", "max_drawdown", "on the P&L path, from its last peak", v => usd(-v)], ["Fill rate", "fill_rate", "share of the quoted orders with a fill", v => pct(v, 2)], ["Value after 1 s", "adverse_selection_ticks", "average mid move after our passive fills", v => `${num(v, 2, true)} ticks`]];
  P.pvResults = {
    title: "Where exactly does this number come from?", deps: ["exp", "meta", "runs"], note: "Recomputed here from the fills, and compared with the record.",
    draw(b) { const c = QL.card(S.exp), r = D.exp; if (!c) { b.innerHTML = `<p class="empty">No experiment is chosen</p>`; return; } const sumOf = k => { let s = 0; for (const v of r[k]) s += v; return s; }, again = r && r.nF ? { pnl_spread_capture: sumOf("p_spread"), pnl_adverse_selection: sumOf("p_adverse"), pnl_inventory: sumOf("p_inventory"), pnl_slippage: sumOf("p_slip"), pnl_impact: sumOf("p_impact"), pnl_fees: sumOf("p_fee") } : {}; const ok = k => { const a = again[k], v = c.results[k]; return a == null || v == null ? "" : Math.abs(a - v) <= 1e-3 * Math.max(1, Math.abs(v)) ? "same" : "differs"; }; b.innerHTML = QL.htable([["Number", x => x[0], "l"], ["Value", x => c.results[x[1]] == null ? "n/a" : x[3](c.results[x[1]])], ["Again from the fills", x => again[x[1]] == null ? "" : usd(again[x[1]])], ["", x => ok(x[1]), x => ({ same: "ok", differs: "bad" })[ok(x[1])] || ""], ["How it is made", x => x[2], "l wrap"], ["Field of the record", x => `results.${x[1]}`, "l"]], WHERE.filter(x => c.results[x[1]] !== undefined)); },
  };
  P.pvFiles = {
    title: "Files and commands", deps: ["meta", "exp"], draw(b) { const c = QL.card(S.exp), m = S.meta; b.innerHTML = kv([["Events", `data/normalized/${m.study || m.name}*.npy`], ["Study", m.study ? `results/${m.study}.json` : "none"], ["Experiment", c && !c.id.includes("~") ? `experiments/${c.id}/experiment.json` : "not registered"], ["Model judgment", "results/validation.json"], ["Engines proven equal", "tests/engines.json"], ["Golden record", "tests/golden.json"]]) + `<h4>Make it again</h4><pre>python -m quantlob prove\npython -m quantlob validate ${esc(m.study || "")}\npython -m quantlob safety</pre><p class="fine">"prove" runs every stored experiment again and compares it with its record, byte for byte. It writes no new result.</p>`; },
  };
})();
