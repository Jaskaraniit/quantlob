// @ts-check
"use strict";
// Charts. A panel describes WHAT to show as a plain object; one routine draws it on a canvas, into an SVG file or into a
// PDF page. Every chart gets hover, zoom, pan, reset, a legend that toggles series, and export of picture and numbers.
//
//   { x: {kind: "time"|"num"|"log"|"cat", label, cats, min, max}, y: {label, min, max, zero, log, fmt}, marks: [...] }
//
// Marks: line, band, bars (vertical), rows (horizontal), whisk (horizontal intervals), dots, box, violin, cells (heatmap), image, hline, vline, span.

(() => {
  const { S, num, short, clock, esc, set, on, $ } = QL;
  const css = getComputedStyle(document.documentElement);
  /** Colors by name, read from style.css once. @type {Record<string, string>} */
  const C = QL.C = new Proxy({}, { get: (o, k) => o[k] ||= css.getPropertyValue("--" + String(k)).trim() || "#888" });
  QL.STRAT = { signal: "s1", inventory_aware: "s2", avellaneda_stoikov: "s3", fixed: "s4" };
  QL.stratColor = f => C[QL.STRAT[f] || "s1"];
  const MONO = "'IBM Plex Mono', ui-monospace, 'SF Mono', Menlo, Consolas, monospace", FONT = QL.FONT = px => `${px}px ${MONO}`;

  // --------------------------------------------------------------- back ends
  /** Records canvas calls as SVG. Implements exactly the calls used below. */
  class Svg {
    fillStyle = "#000"; strokeStyle = "#000"; lineWidth = 1; globalAlpha = 1; font = FONT(11); textAlign = "left"; dash = []; clipId = "";
    constructor(w, h) { this.w = w; this.h = h; this.out = []; this.d = ""; this.defs = ""; this.nclip = 0; this.stack = []; this.m = document.createElement("canvas").getContext("2d"); }
    save() { this.stack.push([this.fillStyle, this.strokeStyle, this.lineWidth, this.globalAlpha, this.font, this.textAlign, this.dash, this.clipId]); }
    restore() { [this.fillStyle, this.strokeStyle, this.lineWidth, this.globalAlpha, this.font, this.textAlign, this.dash, this.clipId] = this.stack.pop(); }
    beginPath() { this.d = ""; }
    moveTo(x, y) { this.d += `M${x.toFixed(2)} ${y.toFixed(2)}`; }
    lineTo(x, y) { this.d += `L${x.toFixed(2)} ${y.toFixed(2)}`; }
    closePath() { this.d += "Z"; }
    rect(x, y, w, h) { this.d += `M${x} ${y}h${w}v${h}h${-w}Z`; }
    arc(x, y, r) { this.d += `M${x + r} ${y}A${r} ${r} 0 1 1 ${x - r} ${y}A${r} ${r} 0 1 1 ${x + r} ${y}`; }
    setLineDash(a) { this.dash = a; }
    clip() { this.defs += `<clipPath id="c${++this.nclip}"><path d="${this.d}"/></clipPath>`; this.clipId = ` clip-path="url(#c${this.nclip})"`; }
    attrs() { return `${this.globalAlpha < 1 ? ` opacity="${this.globalAlpha}"` : ""}${this.clipId}`; }
    fill() { this.out.push(`<path d="${this.d}" fill="${this.fillStyle}"${this.attrs()}/>`); }
    stroke() { this.out.push(`<path d="${this.d}" fill="none" stroke="${this.strokeStyle}" stroke-width="${this.lineWidth}"${this.dash.length ? ` stroke-dasharray="${this.dash}"` : ""}${this.attrs()}/>`); }
    fillRect(x, y, w, h) { if (w > 0 && h > 0) this.out.push(`<rect x="${x.toFixed(2)}" y="${y.toFixed(2)}" width="${w.toFixed(2)}" height="${h.toFixed(2)}" fill="${this.fillStyle}"${this.attrs()}/>`); }
    fillText(t, x, y) { const px = parseFloat(this.font); this.out.push(`<text x="${x.toFixed(1)}" y="${y.toFixed(1)}" font-size="${px}" fill="${this.fillStyle}" text-anchor="${{ left: "start", center: "middle", right: "end" }[this.textAlign]}"${this.attrs()}>${esc(t)}</text>`); }
    measureText(t) { this.m.font = this.font; return this.m.measureText(t); }
    drawImage(c, x, y, w, h) { this.out.push(`<image href="${c.toDataURL()}" x="${x}" y="${y}" width="${w}" height="${h}" preserveAspectRatio="none" style="image-rendering:pixelated"${this.attrs()}/>`); }
    text(bg) { return `<svg xmlns="http://www.w3.org/2000/svg" width="${this.w}" height="${this.h}" viewBox="0 0 ${this.w} ${this.h}" font-family="IBM Plex Mono, ui-monospace, Menlo, Consolas, monospace"><defs>${this.defs}</defs><rect width="100%" height="100%" fill="${bg}"/>${this.out.join("")}</svg>`; }
  }

  // ------------------------------------------------------------------ scales
  /** Round tick values. */
  function ticks(lo, hi, n) {
    const step0 = (hi - lo) / Math.max(1, n), p = 10 ** Math.floor(Math.log10(step0)), f = step0 / p, step = (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * p, out = [];
    if (!(step > 0) || !isFinite(step)) return [lo];
    for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-9; v += step) out.push(Math.abs(v) < step * 1e-9 ? 0 : v);
    return out;
  }
  QL.ticks = ticks;
  function timeTicks(a, b, n) {  // in ns; aligned to the clock, not to the start of the session
    const steps = [1e3, 2e3, 5e3, 1e4, 2e4, 5e4, 1e5, 2e5, 5e5, 1e6, 2e6, 5e6, 1e7, 2e7, 5e7, 1e8, 2e8, 5e8, 1e9, 2e9, 5e9, 1e10, 15e9, 3e10, 6e10, 12e10, 3e11, 6e11, 9e11, 18e11, 36e11, 72e11];
    const st = steps.find(s => (b - a) / s <= n) || 72e11, off = (S.meta?.t0 || 0) % st, out = [];
    for (let v = Math.ceil((a + off) / st) * st - off; v <= b; v += st) out.push(v);
    return { at: out, digits: st >= 1e9 ? 0 : st >= 1e6 ? 3 : 6, sec: st < 6e10 };
  }
  const decimals = v => { const s = Math.abs(v); return s >= 100 ? 0 : s >= 1 ? 2 : 4; };

  // ----------------------------------------------------------------- drawing
  /** Draw `spec` into any back end. Returns the scales and hit areas. */
  function draw(g, W, H, spec, st = {}) {
    const X = spec.x || {}, Y = spec.y || {}, hidden = st.hidden || new Set(), marks = spec.marks.filter(m => m && !hidden.has(m.name)), hits = [], cats = X.cats;
    g.font = FONT(10.5);
    // --- domains
    let x0 = st.x0 ?? X.min, x1 = st.x1 ?? X.max;
    const xs = m => m.x || [];
    if (x0 == null || x1 == null) {
      let a = Infinity, b = -Infinity;
      for (const m of marks) if (!m.free) { if (m.type === "whisk") { for (const w of m.items) { if (w.lo < a) a = w.lo; if (w.hi > b) b = w.hi; } continue; } if (m.type === "rows") for (const v of [0, ...m.v, ...(m.lo || []), ...(m.hi || [])]) if (isFinite(v)) { if (v < a) a = v; if (v > b) b = v; } for (const v of xs(m)) if (isFinite(v)) { if (v < a) a = v; if (v > b) b = v; } if (m.x0 != null) a = Math.min(a, m.x0); if (m.x1 != null) b = Math.max(b, m.x1); }
      if (cats) { a = -0.5; b = cats.length - 0.5; } else if (X.pad !== 0 && X.kind !== "time" && isFinite(a)) { const p = X.kind === "log" ? 0 : (b - a) * 0.03; a -= p; b += p; }
      x0 ??= a; x1 ??= b;
    }
    if (!isFinite(x0) || !isFinite(x1)) { x0 = 0; x1 = 1; }
    if (x0 === x1) { x0 -= 0.5; x1 += 0.5; }
    let y0 = Y.min ?? Infinity, y1 = Y.max ?? -Infinity;
    if (Y.min == null || Y.max == null) {
      let a = Infinity, b = -Infinity;
      const see = v => { if (v != null && isFinite(v)) { if (v < a) a = v; if (v > b) b = v; } };
      for (const m of marks) {
        if (m.free || m.type === "vline" || m.type === "span") continue;
        if (m.type === "hline") { if (!m.soft) see(m.y); continue; }
        const x = m.x, ys = [m.y, m.lo, m.hi, m.type === "bars" ? m.y0 : null].filter(Boolean);
        for (const v of ys) for (let i = 0; i < v.length; i++) if (!x || cats || (x[i] + (m.left && m.width || 0) >= x0 && x[i] <= x1)) see(v[i]);
        if (m.type === "bars" && !m.y0) see(0);
        if (m.type === "box") for (const q of m.q) { see(q[0]); see(q[4]); }
        if (m.type === "violin") for (const v of m.data) for (const z of v) see(z);
        if (m.y0v != null) see(m.y0v); if (m.y1v != null) see(m.y1v);
      }
      if (Y.zero) see(0);
      if (Y.sym) { const z = Math.max(Math.abs(a), Math.abs(b)); a = -z; b = z; }
      if (!isFinite(a)) { a = 0; b = 1; }
      if (a === b && !a && Y.zero) b = 1;
      if (a === b) { const p = Math.abs(a) * 0.05 || 1; a -= p; b += p; }
      if (Y.log) { if (Y.min == null) a /= 1.15; if (Y.max == null) b *= 1.15; }
      const p = Y.log ? 0 : (b - a) * (Y.pad ?? 0.06);
      if (Y.min == null) y0 = Y.zero && a >= 0 ? 0 : a - p;
      if (Y.max == null) y1 = Y.zero && b <= 0 ? 0 : b + p;
    }
    // --- frame
    /** Just enough decimals to tell neighboring ticks apart. */
    const plain = t => { const d = t.length > 1 ? Math.min(6, Math.max(0, Math.ceil(-Math.log10(t[1] - t[0]) - 1e-9))) : 2; return v => Math.abs(v) >= 1e4 ? short(v) : num(v, d); };
    const yt = Y.cats ? Y.cats.map((_, i) => i) : Y.log ? thin(logTicks(y0, y1), H / 24) : ticks(y0, y1, Math.min(9, Math.max(2, Math.floor(H / 46)))).filter(v => !Y.int || Math.abs(v - Math.round(v)) < 1e-6), yf = Y.fmt || plain(yt), yl = yt.map(v => Y.cats ? Y.cats[v] : yf(v));
    // category names that do not fit side by side are broken over two lines before any is dropped
    let two = false, names = cats?.map(String);
    if (cats && !spec.bare) { const slot = (W - 60) / cats.length, wide = t => g.measureText(t).width > slot - 6; if (names.some(wide) && names.some(t => t.includes(" "))) { two = true; names = names.map(t => { const i = [...t].map((c, k) => c === " " ? k : -1).filter(k => k > 0).sort((a, b) => Math.abs(a - t.length / 2) - Math.abs(b - t.length / 2))[0]; return i && wide(t) ? t.slice(0, i) + "\n" + t.slice(i + 1) : t; }); } }
    const L = spec.left ?? Math.ceil(Math.max(26, ...yl.map(t => g.measureText(t).width)) + 10), T = Y.label && !spec.bare ? 18 : 8, R = spec.right ?? (marks.some(m => m.end) ? 54 : 10), B = spec.bare ? 4 : (X.label ? 32 : 20) + (two ? 12 : 0), w = Math.max(10, W - L - R), h = Math.max(10, H - T - B);
    const lx = X.kind === "log", fx = v => lx ? Math.log10(Math.max(v, X.floor || 1e-3)) : v, a = fx(x0), b = fx(x1);
    const px = v => L + (fx(v) - a) / (b - a) * w, ly = Y.log, fy = v => ly ? Math.log10(Math.max(v, 1e-12)) : v, c = fy(y0), d = fy(y1), py = v => T + h - (fy(v) - c) / (d - c) * h;
    g.lineWidth = 1; g.textAlign = "right";
    if (!spec.noY) yt.forEach((v, i) => { const y = Math.round(py(v)) + 0.5; if (y < T - 1 || y > T + h + 1) return; if (!Y.cats) { g.strokeStyle = v === 0 ? C.axis : C.grid; g.beginPath(); g.moveTo(L, y); g.lineTo(L + w, y); g.stroke(); } g.fillStyle = C.ink3; g.fillText(yl[i], L - 6, y + 3.5); });
    g.textAlign = "center"; g.fillStyle = C.ink3;
    const tick = (v, t) => { const x = px(v); if (x >= L - 1 && x <= L + w + 1) { const m = g.measureText(t).width / 2; g.fillText(t, Math.min(Math.max(x, L + m), L + w - m), T + h + 13); } };
    if (!spec.bare) {
      if (X.kind === "time") { const k = timeTicks(x0, x1, Math.max(2, Math.floor(w / 92))); let last = -99; for (const v of k.at) { const t = k.sec ? clock(v, k.digits) : clock(v, 0).slice(0, 5), m = g.measureText(t).width, p = Math.min(Math.max(px(v), L + m / 2), L + w - m / 2); if (p - m / 2 > last + 6) { tick(v, t); last = p + m / 2; } } }
      else if (cats) { const skip = Math.ceil(Math.max(...names.flatMap(t => t.split("\n")).map(t => g.measureText(t).width), 1) * cats.length * 1.08 / w); names.forEach((t, i) => { if (i % skip) return; const [a, b] = t.split("\n"); tick(i, a); if (b) { const m = g.measureText(b).width / 2; g.fillText(b, Math.min(Math.max(px(i), L + m), L + w - m), T + h + 25); } }); }
      else if (lx) { const lt = X.ticks || logTicks(x0, x1); let last = -99; for (const v of lt) { const t = (X.fmt || short)(v), p = px(v), m = g.measureText(t).width; if (p - last > m + 8) { tick(v, t); last = p; } } }
      else { const xt = ticks(x0, x1, Math.max(2, Math.floor(w / 80))), xf = X.fmt || plain(xt); for (const v of xt) tick(v, xf(v)); }
      if (X.label) { g.fillStyle = C.ink3; g.fillText(X.label, L + w / 2, T + h + 27 + (two ? 12 : 0)); }
      if (Y.label) { g.textAlign = "left"; g.fillStyle = C.ink2; g.fillText(Y.label, 4, 11); }
    }
    g.strokeStyle = C.axis; g.beginPath(); g.moveTo(L, T + h + 0.5); g.lineTo(L + w, T + h + 0.5); g.stroke();
    // --- marks
    g.save(); g.beginPath(); g.rect(X.kind === "log" ? L - 6 : L, T, X.kind === "log" ? w + 12 : w, h); g.clip();
    const ctx = { g, px, py, L, T, w, h, x0, x1, y0, y1, cats, hits, zero: py(Math.min(Math.max(0, y0), y1)) };
    for (const m of marks) { g.save(); g.globalAlpha = m.alpha ?? 1; MARK[m.type](ctx, m); g.restore(); }
    g.restore();
    // names at the right end of lines, pushed apart; the emphasised (thickest) line is placed first and never dropped
    const ends = marks.filter(m => m.type === "line" && m.end).map(m => { let i = m.y.length - 1; while (i >= 0 && !(isFinite(m.y[i]) && px(m.x[i]) <= L + w + 1)) i--; return i < 0 ? null : { t: m.end, y: Math.max(T + 5, Math.min(T + h - 2, py(m.y[i]))), c: m.color, w: m.w || 1, a: m.alpha ?? 1 }; }).filter(Boolean).sort((a, b) => b.w - a.w);
    const put = []; g.font = FONT(9.5); g.textAlign = "left";
    for (const e of ends) { let best = null; for (const d of [0, -9, 9, -18, 18, -27, 27]) { const y = e.y + d; if (y > T + 4 && y < T + h + 2 && !put.some(z => Math.abs(z - y) < 9)) { best = y; break; } } if (best == null) continue; put.push(best); g.fillStyle = e.c; g.fillText(e.t.slice(0, 9), L + w + 4, best + 3); }
    for (const m of marks) if (m.type === "hline" && m.tag) { const y = py(m.y); if (y > T && y < T + h) { g.font = FONT(9.5); g.textAlign = "right"; g.fillStyle = m.color || C.ink2; g.fillText(m.tag, L + w - 3, y - 3); } }
    return { ...ctx, W, H, marks, X, Y, yf };
  }
  /** Only powers of ten when 1-2-5 would crowd the axis. */
  const thin = (t, n) => t.length > n ? t.filter(v => Math.abs(Math.log10(v) - Math.round(Math.log10(v))) < 1e-6) : t;
  const logTicks = (a, b) => { const out = []; for (let e = Math.floor(Math.log10(Math.max(a, 1e-9))); 10 ** e <= b * 1.0001; e++) for (const k of [1, 2, 5]) { const v = k * 10 ** e; if (v >= a * 0.999 && v <= b * 1.001) out.push(v); } return out; };

  /** Dark or light text, whichever is easier to read on this fill. */
  const inkOn = c => { const m = c.match(/^rgba?\((.+)\)$/), [r, g, b] = m ? m[1].split(",").map(Number) : hex(c); return 0.299 * r + 0.587 * g + 0.114 * b > 138 ? "#0b0d10" : "#f2f4f6"; };
  const at = (c, i, k) => typeof c === "function" ? c(i, k) : c;
  const MARK = {
    line(c, m) {
      const { g, px, py } = c, { x, y } = m, n = Math.min(x.length, y.length);
      let i0 = 0, i1 = n;
      if (!c.cats && n > 400) { i0 = Math.max(0, QL.upper(x, c.x0) - 2); i1 = Math.min(n, QL.upper(x, c.x1) + 2); }
      g.strokeStyle = m.color || C.s1; g.lineWidth = m.w || 1.4; if (m.dash) g.setLineDash(m.dash);
      g.beginPath();
      const many = i1 - i0 > c.w * 3;
      let pen = false, last = 0;
      if (many) {  // one min/max pair per pixel column keeps every extreme and at most 4 points per pixel
        let col = -1e9, lo = 0, hi = 0, first = 0, end = 0;
        const put = () => { if (col > -1e8) { pen ? g.lineTo(col, py(first)) : g.moveTo(col, py(first)); g.lineTo(col, py(lo)); g.lineTo(col, py(hi)); g.lineTo(col, py(end)); pen = true; } };
        for (let i = i0; i < i1; i++) { const v = y[i]; if (!isFinite(v)) { put(); col = -1e9; pen = false; continue; } const p = Math.round(px(x[i])); if (p !== col) { put(); col = p; lo = hi = first = v; } if (v < lo) lo = v; if (v > hi) hi = v; end = v; }
        put();
      } else for (let i = i0; i < i1; i++) {
        const v = y[i];
        if (v == null || !isFinite(v)) { pen = false; continue; }
        const X = px(x[i]), Y = py(v);
        if (!pen) g.moveTo(X, Y); else { if (m.step) g.lineTo(X, last); g.lineTo(X, Y); }
        pen = true; last = Y;
      }
      g.stroke();
      if (m.points) for (let i = i0; i < i1; i++) if (isFinite(y[i])) { g.fillStyle = at(m.pointColor, i) || m.color || C.s1; g.beginPath(); g.arc(px(x[i]), py(y[i]), m.points, 0, 7); g.fill(); }
    },
    area(c, m) { const { g, px, py } = c; g.fillStyle = m.color; g.globalAlpha = m.alpha ?? 0.18; g.beginPath(); m.x.forEach((x, i) => { const Y = py(isFinite(m.y[i]) ? m.y[i] : 0); if (!i) g.moveTo(px(x), c.zero); else if (m.step) g.lineTo(px(x), py(m.y[i - 1])); g.lineTo(px(x), Y); }); g.lineTo(px(m.x[m.x.length - 1]), c.zero); g.closePath(); g.fill(); },
    band(c, m) { const { g, px, py } = c, k = [...m.x.keys()].filter(i => m.lo[i] != null && isFinite(m.lo[i]) && isFinite(m.hi[i])); if (!k.length) return; g.fillStyle = m.color || C.s1; g.globalAlpha = m.alpha ?? 0.16; g.beginPath(); k.forEach((i, j) => j ? g.lineTo(px(m.x[i]), py(m.hi[i])) : g.moveTo(px(m.x[i]), py(m.hi[i]))); k.reverse().forEach(i => g.lineTo(px(m.x[i]), py(m.lo[i]))); g.closePath(); g.fill(); },
    bars(c, m) {
      const { g, px, py } = c, n = m.y.length, x = m.x || QL.range(n), bw = m.width != null ? Math.abs(px(x[0] + m.width) - px(x[0])) : c.w / (c.cats ? c.cats.length : n) * 0.72, w = Math.max(1, m.group ? bw / m.group[1] : bw);
      for (let i = 0; i < n; i++) {
        if (!isFinite(m.y[i]) || (m.y0 && m.y0[i] === m.y[i] && !m.tag)) continue;
        const X = px(x[i]) - (m.left ? 0 : bw / 2) + (m.group ? m.group[0] * w : 0), a = m.y0 ? py(m.y0[i]) : c.zero, b = py(m.y[i]), top = Math.min(a, b), hh = Math.max(m.y[i] === 0 ? 0 : 1, Math.abs(a - b));
        if (X > c.L + c.w || X + w < c.L) continue;
        g.fillStyle = at(m.color, i, m.y[i]) || C.s1; g.fillRect(X, top, Math.max(1, w - (w > 4 ? 1 : 0)), hh);
        if (m.lo) { g.strokeStyle = C.ink; g.lineWidth = 1; g.beginPath(); g.moveTo(X + w / 2, py(m.lo[i])); g.lineTo(X + w / 2, py(m.hi[i])); g.stroke(); }
        if (m.tag) { g.fillStyle = C.ink; g.textAlign = "center"; g.font = FONT(10); g.fillText(m.tag(i), X + w / 2, m.y[i] >= (m.y0 ? m.y0[i] : 0) ? top - 4 : top + hh + 11); }
        c.hits.push({ m, i, x: X, y: top, w, h: hh });
      }
    },
    rows(c, m) {  // horizontal bars; y categories come from the spec's y.cats
      const { g, px, py } = c, n = m.v.length, rh = c.h / (c.y1 - c.y0), z = px(Math.max(c.x0, Math.min(0, c.x1)));
      for (let i = 0; i < n; i++) {
        const y = py(m.at ? m.at[i] : i), hh = Math.max(2, rh * 0.62), b = px(m.v[i]);
        g.fillStyle = at(m.color, i, m.v[i]) || C.s1; g.fillRect(Math.min(z, b), y - hh / 2, Math.max(1, Math.abs(b - z)), hh);
        if (m.lo && isFinite(m.lo[i])) { g.strokeStyle = C.ink; g.beginPath(); g.moveTo(px(m.lo[i]), y); g.lineTo(px(m.hi[i]), y); g.stroke(); }
        c.hits.push({ m, i, x: c.L, y: y - rh / 2, w: c.w, h: rh });
      }
    },
    dots(c, m) {
      const { g, px, py } = c, n = m.x.length, r = m.r ?? 3;
      for (let i = 0; i < n; i++) {
        const X = px(m.x[i]) + (at(m.dx, i) || 0), Y = py(m.y[i]), q = at(r, i), s = at(m.shape, i);
        if (!isFinite(Y) || X < c.L - 9 || X > c.L + c.w + 9) continue;
        g.fillStyle = at(m.color, i) || C.s1; g.beginPath();
        if (s === "up" || s === "dn") { const k = s === "up" ? 1 : -1; g.moveTo(X, Y - k * q * 1.3); g.lineTo(X - q * 1.15, Y + k * q); g.lineTo(X + q * 1.15, Y + k * q); g.closePath(); } else if (s === "x") { g.strokeStyle = g.fillStyle; g.lineWidth = 1.2; g.moveTo(X - q, Y - q); g.lineTo(X + q, Y + q); g.moveTo(X + q, Y - q); g.lineTo(X - q, Y + q); g.stroke(); } else g.arc(X, Y, q, 0, 7);
        if (s !== "x") g.fill();
        if (m.ring && at(m.ring, i)) { g.strokeStyle = C.ink; g.lineWidth = 1.5; g.beginPath(); g.arc(X, Y, q + 3, 0, 7); g.stroke(); }
        c.hits.push({ m, i, x: X - Math.max(q, 7), y: Y - Math.max(q, 7), w: 2 * Math.max(q, 7), h: 2 * Math.max(q, 7), dot: true, cx: X, cy: Y });
      }
      if (m.label) {  // names beside the points, each on the first free side; a name without room is left to the tooltip
        g.font = FONT(10); const taken = QL.range(n).map(i => [px(m.x[i]) - 5, py(m.y[i]) - 5, 10, 10]);
        for (let i = 0; i < n; i++) { const t = at(m.label, i), X = px(m.x[i]), Y = py(m.y[i]), w = g.measureText(t).width; for (const [x, y] of [[X + 8, Y + 3.5], [X - 8 - w, Y + 3.5], [X - w / 2, Y - 9], [X - w / 2, Y + 17]]) { const b = [x, y - 9, w, 11]; if (x < c.L || x + w > c.L + c.w || y - 9 < c.T || y > c.T + c.h || taken.some(q => b[0] < q[0] + q[2] && b[0] + b[2] > q[0] && b[1] < q[1] + q[3] && b[1] + b[3] > q[1])) continue; g.fillStyle = C.ink2; g.textAlign = "left"; g.fillText(t, x, y); taken.push(b); break; } }
      }
    },
    /** Horizontal intervals, one per category row. */
    whisk(c, m) { const { g, px, py } = c, h = m.w || 1.5; m.items.forEach((w, i) => { g.fillStyle = at(m.color, i) || C.ink3; g.fillRect(px(w.lo), py(w.i) - h / 2, Math.max(1, px(w.hi) - px(w.lo)), h); }); },
    box(c, m) {
      const { g, px, py } = c, w = Math.min(34, c.w / (c.cats?.length || m.q.length) * 0.5);
      m.q.forEach((q, i) => { if (!q.every(isFinite)) return; const X = px(m.x ? m.x[i] : i), k = at(m.color, i) || C.s1; g.strokeStyle = k; g.lineWidth = 1; g.beginPath(); g.moveTo(X, py(q[0])); g.lineTo(X, py(q[1])); g.moveTo(X, py(q[3])); g.lineTo(X, py(q[4])); g.stroke(); g.fillStyle = k; g.globalAlpha = 0.35; g.fillRect(X - w / 2, py(q[3]), w, Math.max(1, py(q[1]) - py(q[3]))); g.globalAlpha = 1; g.fillStyle = C.ink; g.fillRect(X - w / 2, py(q[2]) - 1, w, 2); c.hits.push({ m, i, x: X - w / 2 - 4, y: py(q[4]), w: w + 8, h: py(q[0]) - py(q[4]) }); });
    },
    violin(c, m) {  // mirrored histogram of each sample
      const { g, px, py } = c, W = c.w / m.data.length * 0.44;
      m.data.forEach((v, i) => {
        if (v.length < 3) return;
        const s = QL.sorted(v), lo = QL.quantile(s, 0.01), hi = QL.quantile(s, 0.99), n = 25, b = new Array(n).fill(0), X = px(i), kinds = new Map();
        for (const z of s) kinds.set(z, (kinds.get(z) || 0) + 1);
        c.hits.push({ m, i, x: X - W, y: c.T, w: 2 * W, h: c.h });
        if (kinds.size <= 24) {  // outcomes on a tick grid: one bar per value, as long as the value is frequent
          const top = Math.max(...kinds.values());
          for (const [z, k] of kinds) { g.fillStyle = at(m.color, i) || C.s1; g.globalAlpha = 0.65; g.fillRect(X - k / top * W, py(z) - 3, 2 * k / top * W, 6); }
          g.globalAlpha = 1; g.fillStyle = C.ink; g.fillRect(X - 7, py(QL.quantile(s, 0.5)) - 1, 14, 2); return;
        }
        for (const z of s) if (z >= lo && z <= hi) b[Math.min(n - 1, Math.floor((z - lo) / (hi - lo || 1) * n))]++;
        const sm = b.map((_, j) => ((b[j - 1] || 0) + 2 * b[j] + (b[j + 1] || 0)) / 4), top = Math.max(...sm) || 1, y = j => py(lo + (hi - lo) * (j + 0.5) / n);
        g.fillStyle = at(m.color, i) || C.s1; g.globalAlpha = 0.4; g.beginPath(); sm.forEach((q, j) => j ? g.lineTo(X + q / top * W, y(j)) : g.moveTo(X + q / top * W, y(j))); for (let j = n - 1; j >= 0; j--) g.lineTo(X - sm[j] / top * W, y(j)); g.closePath(); g.fill();
        g.globalAlpha = 1; g.fillStyle = C.ink; g.fillRect(X - 7, py(QL.quantile(s, 0.5)) - 1, 14, 2);
      });
    },
    cells(c, m) {  // grid with one value per cell; m.v(col, row) or m.z[row][col]
      const { g, px, py } = c, nx = m.nx, ny = m.ny, cw = c.w / nx, ch = c.h / ny;
      for (let i = 0; i < nx; i++) for (let j = 0; j < ny; j++) {
        const v = m.z[j][i], X = px(i) - cw / 2, Y = py(j) - ch / 2;
        g.fillStyle = v == null || !isFinite(v) ? C.panel2 : m.color(v); g.fillRect(X + 0.5, Y + 0.5, cw - 1, ch - 1);
        if (m.tag && cw > 34 && ch > 12 && v != null && isFinite(v)) { g.fillStyle = inkOn(m.color(v)); g.textAlign = "center"; g.font = FONT(Math.min(11, ch * 0.6)); g.fillText(m.tag(v, i, j), px(i), py(j) + 4); }
        if (m.ring && m.ring(i, j)) { g.strokeStyle = C.ink; g.lineWidth = 1.5; g.beginPath(); g.rect(X + 1.5, Y + 1.5, cw - 3, ch - 3); g.stroke(); }
        c.hits.push({ m, i: j * nx + i, x: X, y: Y, w: cw, h: ch });
      }
    },
    image(c, m) { const { g, px, py } = c; g.imageSmoothingEnabled = false; const X = px(m.x0), Y = py(m.y1v); g.drawImage(m.canvas, X, Y, px(m.x1) - X, py(m.y0v) - Y); },
    hline(c, m) { const { g, py } = c, y = Math.round(py(m.y)) + 0.5; g.strokeStyle = m.color || C.ink3; g.lineWidth = m.w || 1; g.setLineDash(m.dash || [4, 3]); g.beginPath(); g.moveTo(c.L, y); g.lineTo(c.L + c.w, y); g.stroke(); },
    vline(c, m) { const { g, px } = c; let end = -99, row = 0; (m.x || []).forEach((v, i) => { const x = Math.round(px(v)) + 0.5; g.strokeStyle = at(m.color, i) || C.ink3; g.lineWidth = m.w || 1; if (m.dash) g.setLineDash(m.dash); g.beginPath(); g.moveTo(x, c.T); g.lineTo(x, c.T + c.h); g.stroke(); if (m.tag) { g.fillStyle = at(m.color, i) || C.ink2; g.font = FONT(9.5); const t = String(at(m.tag, i) || ""), wt = g.measureText(t).width, right = x > c.L + c.w * 0.8, x0 = right ? x - 4 - wt : x + 4; row = x0 < end + 4 ? row + 1 : 0; end = x0 + wt; g.textAlign = "left"; g.fillText(t, x0, c.T + 10 + row * 11); } }); },
    span(c, m) { const { g, px } = c; m.from.forEach((a, i) => { const X = px(a), W = px(m.to[i]) - X; g.fillStyle = at(m.color, i) || C.s1; if (m.y0f != null) g.fillRect(X, c.T + c.h * (1 - m.y1f), Math.max(1, W), c.h * (m.y1f - m.y0f)); else g.fillRect(X, c.T, Math.max(1, W), c.h); }); },
  };
  QL.drawChart = draw;
  QL.Svg = Svg;

  // --------------------------------------------------------------- tooltip
  const tip = QL.tip = {
    el: /** @type {any} */ (null),
    show(e, html) { const t = this.el ||= document.body.appendChild(Object.assign(document.createElement("div"), { className: "tip" })); t.innerHTML = html; t.hidden = false; const w = t.offsetWidth, h = t.offsetHeight; t.style.left = Math.max(4, Math.min(innerWidth - w - 6, e.clientX + 14)) + "px"; t.style.top = (e.clientY + h + 18 > innerHeight ? e.clientY - h - 10 : e.clientY + 12) + "px"; },
    hide() { if (this.el) this.el.hidden = true; },
  };
  const key = c => `<i style="background:${c}"></i>`;
  QL.key = key;

  // ------------------------------------------------------------ interaction
  /** A live chart inside `el`. `make()` returns the spec, or null when there is nothing to show (then `why()` says why). */
    /** All charts on the screen, the one under the pointer, and whether a redraw of the others is on its way. */
  const LIVE = new Set(); let lead = /** @type {any} */ (null), asked = false;
QL.Chart = class Chart {
    /** @type {HTMLCanvasElement} */ base; /** @type {HTMLCanvasElement} */ over;
    constructor(el, make, why) {
      LIVE.add(this);
      this.el = el; this.make = make; this.why = why || (() => "No data");
      this.st = { hidden: new Set() };
      el.classList.add("chart");
      el.innerHTML = `<div class="legend"></div><div class="plot"><canvas></canvas><canvas class="over"></canvas><p class="empty" hidden></p></div>`;
      this.plot = $(".plot", el); [this.base, this.over] = [...el.querySelectorAll("canvas")]; this.legend = $(".legend", el);
      this.ro = new ResizeObserver(() => this.draw()); this.ro.observe(this.plot);
      this.off = on(["t", "region"], () => this.overlay());
      this.events();
    }
    destroy() { LIVE.delete(this); this.ro.disconnect(); this.off(); }
    fit(c, w, h) { const r = devicePixelRatio || 1; if (c.width !== Math.round(w * r) || c.height !== Math.round(h * r)) { c.width = Math.round(w * r); c.height = Math.round(h * r); c.style.width = w + "px"; c.style.height = h + "px"; } const g = c.getContext("2d"); g.setTransform(r, 0, 0, r, 0, 0); g.clearRect(0, 0, w, h); return g; }
    draw() {
      const w = this.plot.clientWidth, h = this.plot.clientHeight, empty = $(".empty", this.el);
      if (w < 20 || h < 20) return;
      const spec = this.spec = this.make();
      empty.hidden = !!spec; this.base.hidden = this.over.hidden = !spec;
      if (!spec) { empty.textContent = this.why(); this.legend.innerHTML = ""; this.f = null; return; }
      const t = spec.x?.kind === "time", st = t ? { hidden: this.st.hidden, x0: spec.x.min ?? S.view?.[0] ?? 0, x1: spec.x.max ?? S.view?.[1] ?? (S.meta ? S.meta.t1 - S.meta.t0 : 1) } : this.st;
      this.f = draw(this.fit(this.base, w, h), w, h, spec, st);
      this.legendOf(spec);
      this.overlay();
    }
    legendOf(spec) {
      const named = []; for (const m of spec.marks) if (m && m.name && !named.some(n => n.name === m.name)) named.push(m);
      const html = spec.legend === false || (named.length < 2 && !spec.legend) ? "" : named.map(m => `<button data-n="${esc(m.name)}" class="${this.st.hidden.has(m.name) ? "off" : ""}" title="Show or hide">${key(typeof m.color === "function" ? m.key || C.ink2 : m.color || C.s1)}${esc(m.name)}</button>`).join("");
      if (html !== this.lh) { this.lh = this.legend.innerHTML = html; requestAnimationFrame(() => { if (this.plot.clientHeight !== this.f?.H) this.draw(); }); }
    }
    overlay(ev) {
      const f = this.f;
      if (!f) return;
      const g = this.fit(this.over, f.W, f.H), time = f.X.kind === "time";
      if (time && S.region) { const a = Math.max(f.L, f.px(S.region[0])), b = Math.min(f.L + f.w, f.px(S.region[1])); if (b > a) { g.fillStyle = C.ink; g.globalAlpha = 0.09; g.fillRect(a, f.T, b - a, f.h); g.globalAlpha = 1; } }
      if (time && S.t >= f.x0 && S.t <= f.x1) { const x = Math.round(f.px(S.t)) + 0.5; g.strokeStyle = C.cursor; g.lineWidth = 1; g.beginPath(); g.moveTo(x, f.T); g.lineTo(x, f.T + f.h); g.stroke(); }
      if (this.drag && this.drag.kind === "region") { g.fillStyle = C.ink; g.globalAlpha = 0.14; g.fillRect(Math.min(this.drag.x, this.drag.now), f.T, Math.abs(this.drag.now - this.drag.x), f.h); g.globalAlpha = 1; }
      if (ev) this.hover(ev, g); else if (time && S.hover != null && lead !== this) this.ghost(g, S.hover);
    }
    /** The time under the pointer in another chart, with the values of this one: the state of the whole screen at one moment. */
    ghost(g, t) {
      const f = this.f; if (t < f.x0 || t > f.x1) return;
      const x = Math.round(f.px(t)) + 0.5; g.strokeStyle = C.ink3; g.setLineDash([2, 3]); g.beginPath(); g.moveTo(x, f.T); g.lineTo(x, f.T + f.h); g.stroke(); g.setLineDash([]);
      const v = f.marks.filter(m => m.type === "line" && m.name && !m.quiet && m.x.length).slice(0, 3).map(m => { let i = QL.upper(m.x, t) - 1; if (!m.step && i + 1 < m.x.length && t - m.x[i] > m.x[i + 1] - t) i++; const y = m.y[i]; return i < 0 || y == null || !isFinite(y) ? null : [(m.fmt || f.Y.tip || f.Y.fmt || (z => Math.abs(z) >= 1e4 ? short(z) : num(z, Math.abs(z) < 10 ? 2 : Math.abs(z) < 1000 ? 1 : 0)))(y), typeof m.color === "function" ? C.ink2 : m.color || C.s1]; }).filter(Boolean);
      if (!v.length) return;
      g.font = FONT(10.5); g.textAlign = "left"; const w = v.map(z => g.measureText(z[0]).width + 14), sum = w.reduce((a, b) => a + b, 4), left = x + 5 + sum > f.L + f.w ? x - 5 - sum : x + 5;
      g.fillStyle = C.panel2; g.globalAlpha = 0.92; g.fillRect(left, f.T + 1, sum, 15); g.globalAlpha = 1; let at = left + 4; v.forEach(([t, c], i) => { g.fillStyle = c; g.fillRect(at, f.T + 6, 6, 5); g.fillStyle = C.ink; g.fillText(t, at + 9, f.T + 12); at += w[i]; });
    }
    /** Tell the other time charts where the pointer is. */
    share(t) { S.hover = t; lead = t == null ? null : this; if (asked) return; asked = true; requestAnimationFrame(() => { asked = false; for (const c of LIVE) if (c !== lead && c.f?.X.kind === "time" && c.over.isConnected) c.overlay(); }); }
    near(ev) {
      const f = this.f, r = this.over.getBoundingClientRect(), x = ev.clientX - r.left, y = ev.clientY - r.top;
      let best = null, bd = 1e9;
      for (let i = f.hits.length - 1; i >= 0; i--) { const h = f.hits[i]; if (x < h.x || x > h.x + h.w || y < h.y - 3 || y > h.y + h.h + 3) continue; if (!h.dot) { best ||= h; continue; } const d = Math.hypot(h.cx - x, h.cy - y); if (d < bd) { bd = d; best = h; } }
      return { x, y, hit: best, inside: x >= f.L && x <= f.L + f.w && y >= f.T && y <= f.T + f.h };
    }
    invert(x) { const f = this.f, u = (x - f.L) / f.w; if (f.X.kind === "log") { const lo = Math.log10(Math.max(f.x0, f.X.floor || 1e-3)), hi = Math.log10(f.x1); return 10 ** (lo + u * (hi - lo)); } return f.x0 + u * (f.x1 - f.x0); }
    hover(ev, g) {
      const f = this.f, p = this.near(ev);
      if (f.X.kind === "time") this.share(p.inside ? this.invert(p.x) : null);
      if (!p.inside) return tip.hide();
      if (p.hit) { const m = p.hit.m, i = p.hit.i; g.strokeStyle = C.ink; g.lineWidth = 1; if (p.hit.dot) { g.beginPath(); g.arc(p.hit.cx, p.hit.cy, 6, 0, 7); g.stroke(); } else { g.beginPath(); g.rect(p.hit.x, p.hit.y, p.hit.w, p.hit.h); g.stroke(); } const html = m.tip ? m.tip(i) : `<b>${f.yf((m.v || m.y || [])[i])}</b> ${esc(m.name || f.cats?.[i] || "")}`; if (html) return tip.show(ev, html); }
      const xv = this.invert(p.x), lines = f.marks.filter(m => (m.type === "line" || m.type === "band") && m.x.length && !m.quiet);
      if (!lines.length) return this.spec.tipAt ? tip.show(ev, this.spec.tipAt(xv, f.y0 + (f.T + f.h - p.y) / f.h * (f.y1 - f.y0))) : tip.hide();
      let head = null; const rows = [];
      for (const m of lines) {
        let i;
        if (f.X.kind === "time" || m.x.length > 60) { i = QL.upper(m.x, xv) - 1; if (!m.step && i + 1 < m.x.length && xv - m.x[i] > m.x[i + 1] - xv) i++; } else { i = 0; for (let j = 1; j < m.x.length; j++) if (Math.abs(f.px(m.x[j]) - p.x) < Math.abs(f.px(m.x[i]) - p.x)) i = j; }
        if (i < 0) continue;
        head ??= m.x[i];
        const v = m.type === "band" ? `${f.yf(m.lo[i])} to ${f.yf(m.hi[i])}` : (m.fmt || f.Y.tip || f.yf)(m.y[i]);
        rows.push(`${key(typeof m.color === "function" ? C.ink2 : m.color || C.s1)}<b>${v}</b><span>${esc(m.name || f.Y.label || "")}</span>`);
      }
      if (head == null) return tip.hide();
      const x = Math.round(f.px(head)) + 0.5; g.strokeStyle = C.ink3; g.beginPath(); g.moveTo(x, f.T); g.lineTo(x, f.T + f.h); g.stroke();
      const title = f.X.kind === "time" ? clock(head) : f.cats ? f.cats[Math.round(head)] : `${(f.X.tip || f.X.fmt || (z => num(z, decimals(z))))(head)}${f.X.unit ? " " + f.X.unit : ""}`;
      tip.show(ev, `<em>${esc(title)}</em>` + rows.slice(0, 10).map(r => `<div>${r}</div>`).join(""));
    }
    zoom(x, k) {
      const f = this.f, v = this.invert(x);
      if (f.X.kind === "time") { const full = S.meta.t1 - S.meta.t0, w = Math.max(2e6, Math.min(full, (f.x1 - f.x0) * k)), u = (x - f.L) / f.w, a = Math.max(0, Math.min(full - w, v - u * w)); set({ view: w >= full ? null : [a, a + w] }); return; }
      if (f.cats || this.spec.fixed) return;
      if (f.X.kind === "log") { const lv = Math.log10(v), a = Math.log10(Math.max(f.x0, f.X.floor || 1e-3)), b = Math.log10(f.x1); this.st.x0 = 10 ** (lv - (lv - a) * k); this.st.x1 = 10 ** (lv + (b - lv) * k); } else { this.st.x0 = v - (v - f.x0) * k; this.st.x1 = v + (f.x1 - v) * k; }
      this.draw();
    }
    reset() { this.st = { hidden: this.st.hidden }; if (this.f?.X.kind === "time") set({ view: null, region: null }); this.draw(); }
    events() {
      const o = this.over;
      o.addEventListener("wheel", e => { if (!this.f || (!e.ctrlKey && !e.shiftKey && this.f.X.kind !== "time") || this.f.cats || this.spec.fixed) return; e.preventDefault(); this.zoom(e.offsetX, Math.exp(e.deltaY * 0.0015)); }, { passive: false });
      o.addEventListener("pointerdown", e => { if (!this.f || e.button) return; const time = this.f.X.kind === "time"; this.drag = { x: e.offsetX, now: e.offsetX, x0: this.f.x0, x1: this.f.x1, kind: time && !e.shiftKey ? "region" : "pan", moved: false }; o.setPointerCapture(e.pointerId); });
      o.addEventListener("pointermove", e => {
        const d = this.drag;
        if (!this.f) return;
        if (!d) return this.overlay(e);
        d.now = e.offsetX;
        if (Math.abs(d.now - d.x) > 4) d.moved = true;
        if (d.moved && d.kind === "pan" && !this.f.cats && !this.spec.fixed) {
          const s = (d.x - d.now) / this.f.w * (d.x1 - d.x0);
          if (this.f.X.kind === "time") { const full = S.meta.t1 - S.meta.t0, w = d.x1 - d.x0, a = Math.max(0, Math.min(full - w, d.x0 + s)); set({ view: [a, a + w] }); } else if (this.f.X.kind !== "log") { this.st.x0 = d.x0 + s; this.st.x1 = d.x1 + s; this.draw(); }
        } else this.overlay(e);
      });
      const up = e => {
        const d = this.drag; this.drag = null;
        if (!d || !this.f) return;
        if (d.moved && d.kind === "region") { const a = this.invert(Math.min(d.x, d.now)), b = this.invert(Math.max(d.x, d.now)); set({ region: [Math.max(0, a), b] }); return; }
        if (d.moved) return;
        const p = this.near(e);
        if (p.hit?.m.pick) return p.hit.m.pick(p.hit.i);
        if (this.f.X.kind === "time" && p.inside) { this.spec.pickY?.(this.f.y0 + (this.f.T + this.f.h - p.y) / this.f.h * (this.f.y1 - this.f.y0)); QL.seek(this.invert(p.x)); }
        else if (this.spec.pickAt && p.inside) this.spec.pickAt(this.invert(p.x));
      };
      o.addEventListener("pointerup", up); o.addEventListener("pointercancel", () => { this.drag = null; });
      o.addEventListener("pointerleave", () => { tip.hide(); if (S.hover != null) this.share(null); this.overlay(); });
      o.addEventListener("dblclick", () => this.reset());
      this.legend.addEventListener("click", e => { const b = /** @type {any} */ (e.target).closest("button"); if (!b) return; const n = b.dataset.n; this.st.hidden.has(n) ? this.st.hidden.delete(n) : this.st.hidden.add(n); this.lh = null; this.draw(); });
    }
    // ----- export
    svg(w = this.f.W, h = this.f.H) { const g = new Svg(w, h); draw(g, w, h, this.spec, this.f.X.kind === "time" ? { hidden: this.st.hidden, x0: this.f.x0, x1: this.f.x1 } : this.st); return g.text(C.panel); }
    png(scale = 2) { const c = document.createElement("canvas"); c.width = this.f.W * scale; c.height = this.f.H * scale; const g = /** @type {any} */ (c.getContext("2d")); g.scale(scale, scale); g.fillStyle = C.panel; g.fillRect(0, 0, this.f.W, this.f.H); draw(g, this.f.W, this.f.H, this.spec, this.f.X.kind === "time" ? { hidden: this.st.hidden, x0: this.f.x0, x1: this.f.x1 } : this.st); return new Promise(r => c.toBlob(r)); }
    /** The numbers behind the picture, one block of columns per mark. */
    csv() {
      const cols = [], cats = this.spec.x?.cats, f = this.f;
      for (const m of this.spec.marks) {
        if (!m || m.quiet || ["image", "hline", "vline", "span"].includes(m.type)) continue;
        const n = m.name || m.type;
        if (m.type === "cells") { cols.push([n + " row", QL.range(m.nx * m.ny, i => f.Y.cats?.[Math.floor(i / m.nx)] ?? Math.floor(i / m.nx))], [n + " column", QL.range(m.nx * m.ny, i => cats?.[i % m.nx] ?? i % m.nx)], [n, QL.range(m.nx * m.ny, i => m.z[Math.floor(i / m.nx)][i % m.nx])]); continue; }
        if (m.type === "rows") { cols.push([n + " item", QL.range(m.v.length, i => f.Y.cats?.[m.at ? m.at[i] : i] ?? i)], [n, m.v]); continue; }
        if (m.type === "box") { cols.push([n + " x", QL.range(m.q.length, i => cats?.[i] ?? i)]); ["p5", "p25", "p50", "p75", "p95"].forEach((q, j) => cols.push([`${n} ${q}`, m.q.map(v => v[j])])); continue; }
        if (m.type === "violin") { m.data.forEach((v, i) => cols.push([`${n} ${cats?.[i] ?? i}`, v])); continue; }
        cols.push([n + (f.X.kind === "time" ? " ns since session start" : " x"), m.x ? (cats ? Array.from(m.x, v => cats[v]) : m.x) : QL.range((m.y || m.lo).length, i => cats?.[i] ?? i)]);
        for (const k of ["y", "lo", "hi"]) if (m[k]) cols.push([`${n} ${k === "y" ? "value" : k}`, m[k]]);
      }
      const n = Math.max(0, ...cols.map(c => c[1].length)), q = v => v == null || (typeof v === "number" && !isFinite(v)) ? "" : typeof v === "string" ? `"${v.replace(/"/g, '""')}"` : v;
      return cols.map(c => q(c[0])).join(",") + "\n" + QL.range(n, i => cols.map(c => i < c[1].length ? q(c[1][i]) : "").join(",")).join("\n") + "\n";
    }
  };

  // ------------------------------------------------------------ color ramps
  const hex = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)), mix = (a, b, f) => a.map((v, i) => Math.round(v + (b[i] - v) * f)), rgb = c => `rgb(${c.join()})`;
  QL.rgbOf = hex; QL.mix = mix;
  /** One hue from panel to full: magnitude. */
  QL.ramp = (color, lo, hi) => { const a = hex(C.panel2), b = hex(color); return v => rgb(mix(a, b, Math.max(0, Math.min(1, (v - lo) / (hi - lo || 1))) * 0.9 + 0.06)); };
  /** Red through neutral to green around zero: loss and profit. */
  QL.diverge = (lo, hi, neg = C.neg, pos = C.pos) => { const z = Math.max(Math.abs(lo), Math.abs(hi)) || 1, n = hex(C.panel2), p = hex(pos), m = hex(neg); return v => rgb(mix(n, v >= 0 ? p : m, Math.min(1, Math.abs(v) / z) * 0.85)); };
})();
