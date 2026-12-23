// @ts-check
"use strict";
// The recorded market in the browser: an order-by-order book that can stand at any event of the session.
// Same price-time rules as cpp/src/order_book.cpp. tests/terminal.test.js compares both at many moments.

QL.Market = (() => {
  const ADD = 1, CANCEL = 2, MODIFY = 3, EXECUTE = 4, TRADE = 5, CLEAR = 6, NAMES = ["", "ADD", "CANCEL", "MODIFY", "EXECUTE", "TRADE", "CLEAR"];
  const EVERY = 16384;  // events between checkpoints

  /** Event columns, decoded once and shared by all cursors. @param {any} p */
  function decode(p) {
    const n = p.kind.length, t = new Float64Array(n), type = new Uint8Array(n), side = new Int8Array(n), ok = new Uint8Array(n), ref = new Uint32Array(n), px = new Float64Array(n), late = new Map();
    let now = p.start, seen = 0;
    for (let i = 0; i < n; i++) {
      const k = p.kind[i], y = k & 7;
      t[i] = now += p.dt[i]; type[i] = y; side[i] = k & 8 ? 1 : -1; ok[i] = k & 64 ? 1 : 0;
      if (y === ADD && ok[i]) ref[i] = seen++; else if (ok[i] && y !== TRADE && y !== CLEAR && y !== ADD) ref[i] = seen - 1 - p.age[i];
      px[i] = y === ADD || y === MODIFY || y === TRADE ? (p.px[i] + p.base) * p.unit : NaN;
    }
    p.late_event.forEach((e, j) => late.set(e, p.late_place[j]));
    return { n, t, type, side, ok, ref, px, qty: p.qty, late, orders: p.orders, room: p.room || p.orders, lead: p.lead, kind: p.kind };
  }

  /** Place of price `p` in a sorted price list whose best price stands last: the first index that is not worse. @param {number[]} a @param {number} p @param {number} key */
  function seat(a, p, key) {
    let lo = 0, hi = a.length;
    if (hi && (a[hi - 1] - p) * key < 0) return hi;  // a new best price, the usual case
    while (lo < hi) { const m = (lo + hi) >> 1; if ((a[m] - p) * key < 0) lo = m + 1; else hi = m; }
    return lo;
  }

  /** Book state after the first `k` events. */
  class Cursor {
    constructor(ev, points) {
      this.ev = ev; this.points = points; this.k = 0;
      const N = ev.room;
      this.opx = new Float64Array(N); this.oq = new Float64Array(N); this.seq = new Float64Array(N); this.next = new Int32Array(N); this.prev = new Int32Array(N); this.os = new Int8Array(N);
      this.reset();
    }
    reset() { this.k = 0; this.lv = [new Map(), new Map()]; this.px = [[], []]; }  // px: sorted, best price last
    level(s, p) {
      let l = this.lv[s].get(p);
      if (!l) {
        l = { px: p, qty: 0, n: 0, head: -1, tail: -1 };
        this.lv[s].set(p, l);
        const a = this.px[s], i = seat(a, p, s ? -1 : 1);
        if (i === a.length) a.push(p); else a.splice(i, 0, p);
      }
      return l;
    }
    link(r, s, p, q, seq, place) {
      const l = this.level(s, p);
      let before = -1;
      if (place != null) { before = l.head; for (let i = 0; i < place && before >= 0; i++) before = this.next[before]; }
      const after = before < 0 ? l.tail : this.prev[before];
      // a late order stands right behind its predecessor, or right before the first order when it has none
      if (place != null && l.head >= 0) seq = after < 0 ? this.seq[before] - 16 : this.seq[after] + 1;
      this.opx[r] = p; this.oq[r] = q; this.os[r] = s; this.seq[r] = seq; this.prev[r] = after; this.next[r] = before;
      if (after >= 0) this.next[after] = r; else l.head = r;
      if (before >= 0) this.prev[before] = r; else l.tail = r;
      l.qty += q; l.n++;
    }
    take(r, q) {
      const s = this.os[r], p = this.opx[r], l = this.lv[s].get(p);
      if (!l) return;
      this.oq[r] -= q; l.qty -= q;
      if (this.oq[r] > 0) return;
      const a = this.prev[r], b = this.next[r];
      if (a >= 0) this.next[a] = b; else l.head = b;
      if (b >= 0) this.prev[b] = a; else l.tail = a;
      if (--l.n === 0) { this.lv[s].delete(p); const v = this.px[s], i = seat(v, p, s ? -1 : 1); if (i === v.length - 1) v.pop(); else v.splice(i, 1); }
    }
    step() {
      const e = this.ev, i = this.k++;
      if (!e.ok[i]) return;
      const y = e.type[i], r = e.ref[i], q = e.qty[i];
      if (y === ADD) this.link(r, e.side[i] > 0 ? 0 : 1, e.px[i], q, (i + 1) * 1024, e.late.get(i));
      else if (y === CANCEL || y === EXECUTE) this.take(r, q);
      else if (y === MODIFY) {
        const s = this.os[r], was = this.oq[r];
        if (e.px[i] === this.opx[r] && q <= was && q > 0) this.take(r, was - q);
        else { this.take(r, was); if (q > 0) this.link(r, s, e.px[i], q, (i + 1) * 1024, undefined); }
      } else if (y === CLEAR) { this.lv = [new Map(), new Map()]; this.px = [[], []]; }
    }
    save() {  // orders in queue order, level by level
      const ref = [], qty = [], seq = [];
      for (const s of [0, 1]) for (const p of this.px[s]) for (let r = this.lv[s].get(p).head; r >= 0; r = this.next[r]) { ref.push(r); qty.push(this.oq[r]); seq.push(this.seq[r]); }
      const u = Uint32Array.from(ref);
      return { k: this.k, ref: u, qty: Float64Array.from(qty), seq: Float64Array.from(seq), px: Float64Array.from(ref, r => this.opx[r]), side: Uint8Array.from(ref, r => this.os[r]) };
    }
    load(c) {
      this.reset(); this.k = c.k;
      let l = null, last = null;
      for (let i = 0; i < c.ref.length; i++) {
        const r = c.ref[i], s = c.side[i], p = c.px[i];
        if (!l || last !== s || l.px !== p) { l = { px: p, qty: 0, n: 0, head: -1, tail: -1 }; this.lv[s].set(p, l); this.px[s].push(p); last = s; }
        this.opx[r] = p; this.oq[r] = c.qty[i]; this.os[r] = s; this.seq[r] = c.seq[i]; this.prev[r] = l.tail; this.next[r] = -1;
        if (l.tail >= 0) this.next[l.tail] = r; else l.head = r;
        l.tail = r; l.qty += c.qty[i]; l.n++;
      }
    }
    /** Stand after the first `k` events: go on from here, or restore the nearest earlier checkpoint. */
    go(k) {
      k = Math.max(0, Math.min(k, this.ev.n));
      const c = this.points[Math.min(Math.floor(k / EVERY), this.points.length - 1)];
      if (k < this.k || (c && c.k > this.k + 512)) { if (c) this.load(c); else this.reset(); }
      while (this.k < k) { this.step(); if (this.k === this.points.length * EVERY) this.points.push(this.save()); }
      return this;
    }
    best(s) { const a = this.px[s]; return a.length ? a[a.length - 1] : NaN; }
    size(s, p) { return this.lv[s].get(p)?.qty || 0; }
    bestSize(s) { return this.size(s, this.best(s)); }
    get mid() { return (this.best(0) + this.best(1)) / 2; }
    /** Best `n` levels, best first. */
    depth(s, n) { const a = this.px[s], out = []; for (let i = a.length - 1; i >= 0 && out.length < n; i--) out.push(this.lv[s].get(a[i])); return out; }
    /** Orders at one price, first in line first. */
    queue(s, p) { const out = [], l = this.lv[s].get(p); if (l) for (let r = l.head; r >= 0; r = this.next[r]) out.push({ ref: r, qty: this.oq[r], seq: this.seq[r] }); return out; }
  }

  class Market {
    /** @type {any} */ _tape;
    /** @param {any} pack */
    constructor(pack) {
      this.info = { a: pack.a, b: pack.b, k: pack.k || 0, first: pack.first || 0, total: pack.total || pack.dt.length };
      this.ev = decode(pack);
      this.points = [];
      this.points.push(new Cursor(this.ev, []).save());
      this.main = new Cursor(this.ev, this.points);
      this.side = null;  // second cursor for windows around the main one, so drawing never disturbs the replay
      this.cache = new Map();
    }
    get n() { return this.ev.n; }
    get cursor() { return this.side ||= new Cursor(this.ev, this.points); }
    newCursor() { return new Cursor(this.ev, this.points); }
    /** Number of events stamped <= t. */
    at(t) { return QL.upper(this.ev.t, t); }
    covers(t) { return t >= this.info.a - 1e9 && t <= this.info.b; }
    /** Build the remaining checkpoints in short slices so the page stays responsive. */
    async prepare() {
      const c = new Cursor(this.ev, this.points);
      while (this.points.length * EVERY < this.n) {
        const stop = performance.now() + 10;
        do { c.go(this.points.length * EVERY); } while (performance.now() < stop && this.points.length * EVERY < this.n);
        await new Promise(r => setTimeout(r));
      }
    }
    /** Our order's place in the recorded queue: who arrived before it is ahead. `joined` = events processed when it arrived. */
    place(c, s, p, joined) {
      const mine = joined * 1024 + 512, q = c.queue(s, p);
      let ahead = 0, behind = 0;
      for (const o of q) if (o.seq < mine) ahead += o.qty; else behind += o.qty;
      return { ahead, behind, queue: q, mine };
    }
    /** Events processed when our order `i` joined its queue. An order older than the loaded events takes its place from the engine:
     *  behind the size that was ahead of it when they begin. @param {any} run @param {number} i */
    joined(run, i) {
      const ahead = run.o_arrive[i] < this.info.a ? run.rest?.find(x => x[0] === i)?.[1] : null;
      if (ahead == null) return this.at(run.o_arrive[i]);
      const known = (run.restAt ||= new Map());
      if (!known.has(i)) {
        const k = this.cursor.k;
        let sum = 0, at = 0;
        for (const o of this.cursor.go(this.ev.lead).queue(run.o_side[i] > 0 ? 0 : 1, run.o_px[i])) { if (sum >= ahead - 1e-9) break; sum += o.qty; at = Math.round(o.seq / 1024); }
        this.cursor.go(k); known.set(i, at);
      }
      return known.get(i);
    }
    /** Best prices and sizes after every change between two times: the event-level price path. */
    path(a, b) {
      const key = `p${a}|${b}`;
      if (this.cache.has(key)) return this.cache.get(key);
      const c = this.cursor.go(this.at(a)), end = this.at(b), t = [], bid = [], ask = [], bq = [], aq = [], e = this.ev;
      const put = x => { t.push(x); bid.push(c.best(0)); ask.push(c.best(1)); bq.push(c.bestSize(0)); aq.push(c.bestSize(1)); };
      put(a);
      while (c.k < end) {
        const now = e.t[c.k];
        while (c.k < end && e.t[c.k] === now) c.step();
        const j = t.length - 1, x0 = c.best(0), x1 = c.best(1);
        if (x0 !== bid[j] || x1 !== ask[j] || c.bestSize(0) !== bq[j] || c.bestSize(1) !== aq[j]) put(now);
      }
      put(b);
      const out = { t: Float64Array.from(t), bid: Float64Array.from(bid), ask: Float64Array.from(ask), bq: Float64Array.from(bq), aq: Float64Array.from(aq) };
      this.keep(key, out);
      return out;
    }
    keep(key, v) { if (this.cache.size > 12) this.cache.delete(this.cache.keys().next().value); this.cache.set(key, v); }
    /** Depth layers on a small time window, computed from the events. Same meaning as depth_grid in C++. */
    grid(a, b, cols, lo, bin, rows) {
      const key = `g${a}|${b}|${cols}|${lo}|${bin}|${rows}`;
      if (this.cache.has(key)) return this.cache.get(key);
      const L = QL.range(5, () => new Float64Array(cols * rows)), c = this.cursor.go(this.at(a)), end = this.at(b), e = this.ev, w = (b - a) / cols;
      const now = [new Float64Array(rows), new Float64Array(rows)], row = p => { const r = Math.floor((p - lo) / bin + 1e-9); return r >= 0 && r < rows ? r : -1; };
      for (const s of [0, 1]) for (const [p, l] of c.lv[s]) { const r = row(p); if (r >= 0) now[s][r] += l.qty; }
      let col = 0;
      const store = () => { for (const s of [0, 1]) L[s].set(now[s], col * rows); };
      while (c.k < end) {
        const i = c.k, x = Math.min(cols - 1, Math.floor((e.t[i] - a) / w));
        while (col < x) { store(); col++; }
        if (!e.ok[i]) { c.step(); continue; }
        const y = e.type[i], r0 = e.ref[i], own = y !== ADD && y !== TRADE && y !== CLEAR, s0 = own ? c.os[r0] : e.side[i] > 0 ? 0 : 1, p0 = own ? c.opx[r0] : e.px[i], was = own ? c.oq[r0] : 0;
        c.step();
        const r = row(p0);
        if (y === TRADE) { if (r >= 0) L[4][col * rows + r] += e.qty[i]; }
        else if (y === ADD) { if (r >= 0) { now[s0][r] += e.qty[i]; L[2][col * rows + r] += e.qty[i]; } }
        else if (y === MODIFY) {
          const q = row(e.px[i]);
          if (r >= 0) { now[s0][r] -= was; if (q !== r || e.qty[i] < was) L[3][col * rows + r] += q !== r ? was : was - e.qty[i]; }
          if (q >= 0 && e.qty[i] > 0) { now[s0][q] += e.qty[i]; if (q !== r || e.qty[i] > was) L[2][col * rows + q] += q !== r ? e.qty[i] : e.qty[i] - was; }
        } else if (own && r >= 0) { now[s0][r] -= e.qty[i]; L[y === EXECUTE ? 4 : 3][col * rows + r] += e.qty[i]; }
        else if (y === CLEAR) { now[0].fill(0); now[1].fill(0); }
      }
      while (col < cols) { store(); col++; }
      const out = { L, cols, rows, lo, bin, a, b };
      this.keep(key, out);
      return out;
    }
    /** Trades between two event numbers, newest last. One aggressive order that hits several resting orders stays split, as on the feed. */
    trades(from, to) {
      const e = this.ev, out = [], c = this.cursor.go(from);
      while (c.k < to) {
        const i = c.k, y = e.type[i], isTrade = e.ok[i] && (y === EXECUTE || y === TRADE);
        const m0 = isTrade ? c.mid : 0, p = isTrade ? (y === EXECUTE ? c.opx[e.ref[i]] : e.px[i]) : 0, s = isTrade ? (y === EXECUTE ? c.os[e.ref[i]] : e.side[i] > 0 ? 0 : 1) : 0;
        c.step();
        if (isTrade) out.push({ i, t: e.t[i], px: p, qty: e.qty[i], buy: s === 1, hidden: y === TRADE, mid0: m0, mid1: c.mid });
      }
      return out;
    }
    /** All trades of the session (once): the tape can then jump anywhere without replaying. */
    get tape() { return this._tape ||= this.trades(this.ev.lead, this.n); }
  }
  return Object.assign(Market, { NAMES, ADD, CANCEL, MODIFY, EXECUTE, TRADE, CLEAR, EVERY });
})();

/** A market that is still running: the same book, fed with new events as they arrive. */
QL.LiveBook = class LiveBook extends QL.Market {
  /** @param {any} pack @param {number} more events for which there is room */
  constructor(pack, more = 260_000) {
    super({ ...pack, room: pack.orders + more });
    const e = this.ev, cap = e.n + more;
    this.local = new Map();  // number of an order at the server -> its number here
    pack.number.forEach((g, i) => { if (g !== 0xffffffff) this.local.set(g, i); });
    this.buf = { t: new Float64Array(cap), type: new Uint8Array(cap), side: new Int8Array(cap), ok: new Uint8Array(cap), ref: new Uint32Array(cap), px: new Float64Array(cap), qty: new Float64Array(cap), kind: new Uint8Array(cap) };
    for (const k in this.buf) this.buf[k].set(e[k]);
    this.view();
    this.tail = this.newCursor();  // stands at the end and collects trades and mids on its way
    this._tape = []; this._mids = { t: /** @type {number[]} */ ([]), v: /** @type {number[]} */ ([]) };
    this.follow();
  }
  /** The present moves on while a chart is drawn. */
  covers(t) { return t >= this.info.a - 1e9 && t <= this.info.b + 1e10; }
  /** The server knows the place of our resting orders exactly, or as an estimate of the chosen queue model. */
  place(c, s, p, joined) {
    const w = super.place(c, s, p, joined), qs = QL.S.meta.instrument.qty_scale, o = c === this.main && QL.S.playing ? QL.live.accounts[QL.live.account]?.resting.find(o => (o.side > 0 ? 0 : 1) === s && o.price === p) : null;
    return o ? { ...w, ahead: o.ahead * qs, behind: o.behind * qs } : w;
  }
  view() { const e = this.ev; for (const k in this.buf) e[k] = this.buf[k].subarray(0, e.n); }
  /** @param {{n: number, t: Float64Array, kind: Uint8Array, ref: Uint32Array, px: Float64Array, qty: Float64Array}} x */
  append(x) {
    const e = this.ev, b = this.buf;
    if (e.n + x.n > b.t.length || e.orders + x.n > e.room) return false;
    for (let i = 0, j = e.n; i < x.n; i++, j++) {
      const k = x.kind[i], y = k & 7; let ok = k & 64 ? 1 : 0, r = 0;
      if (y === 6) this.local.clear();
      else if (ok && y === 1) { r = e.orders++; this.local.set(x.ref[i], r); }
      else if (ok && y !== 5) { const l = this.local.get(x.ref[i]); if (l === undefined) ok = 0; else r = l; }
      b.t[j] = x.t[i]; b.type[j] = y; b.side[j] = k & 8 ? 1 : -1; b.ok[j] = ok; b.ref[j] = r; b.kind[j] = k; b.qty[j] = x.qty[i];
      b.px[j] = y === 1 || y === 3 || y === 5 ? x.px[i] : NaN;
    }
    e.n += x.n; this.view(); this.info.total += x.n;
    this.follow();
    return true;
  }
  follow() {
    const c = this.tail, e = this.ev, T = /** @type {any[]} */ (this._tape), M = this._mids, n0 = T.length;
    while (c.k < e.n) {
      const i = c.k, y = e.type[i], hit = e.ok[i] && (y === 4 || y === 5) && i >= e.lead, m0 = hit ? c.mid : 0, p = hit ? (y === 4 ? c.opx[e.ref[i]] : e.px[i]) : 0, s = hit ? (y === 4 ? c.os[e.ref[i]] : e.side[i] > 0 ? 0 : 1) : 0;
      c.step();
      if (c.k === this.points.length * QL.Market.EVERY) this.points.push(c.save());
      const m = c.mid;
      if (hit) T.push({ i, t: e.t[i], px: p, qty: e.qty[i], buy: s === 1, hidden: y === 5, mid0: m0, mid1: m });
      if (isFinite(m) && (c.k === e.n || e.t[c.k] !== e.t[i]) && m !== M.v[M.v.length - 1]) { M.t.push(e.t[i]); M.v.push(m); }
    }
    if (T.length > n0) { /** @type {any} */ (this).tapeT = null; }
    /** @type {any} */ (this).tapeRows = null;
    this.cache.clear();
  }
};

/** One experiment: our orders, fills and P&L path, with exact lookups by time. */
QL.Run = class Run {
  // orders (o_), reductions (r_), fills (f_) and P&L path (e_) as the exporter packs them, see terminal/export.py
  /** @type {any} */ o_decide; /** @type {any} */ o_arrive; /** @type {any} */ o_end; /** @type {any} */ o_qty; /** @type {any} */ o_aggr; /** @type {any} */ o_status;
  /** @type {any} */ o_id; /** @type {any} */ f_side; /** @type {any} */ f_px; /** @type {any} */ p_fee; /** @type {any} */ p_impact;
  /** @type {any} */ r_t; /** @type {any} */ r_qty; /** @type {any} */ f_t; /** @type {any} */ f_qty; /** @type {any} */ f_pos;
  /** @param {any} p @param {any} card @param {any} ins */
  constructor(p, card, ins) {
    Object.assign(this, p);
    this.pack = p; this.card = card; this.ins = ins; this.nF = p.f_t.length; this.minutes = null;
    this.attach(null);
  }
  /** Add the orders that lived in the loaded event window to those that traded during the day. Everything is kept in the order of
   *  the session, so searches by time work, and `o_id` names an order whatever window is loaded. @param {any} w */
  attach(w) {
    const p = this.pack, A = p.o_id, B = w ? w.o_id : new Uint32Array(0), n = A.length + B.length, from = new Int32Array(n), here = new Int32Array(A.length), there = new Int32Array(B.length);
    for (let i = 0, a = 0, b = 0; i < n; i++) if (b >= B.length || (a < A.length && A[a] < B[b])) { from[i] = a; here[a++] = i; } else { from[i] = ~b; there[b++] = i; }
    for (const key in p) if (/^[ow]_/.test(key) && p[key].length !== undefined) {
      const x = p[key], y = w?.[key]; if (!w) { this[key] = x; continue; } const m = A.length ? x.length / A.length : B.length && y ? y.length / B.length : 1, out = new x.constructor(n * m);
      if (m === 1) for (let i = 0; i < n; i++) { const f = from[i]; out[i] = f >= 0 ? x[f] : y[~f]; }
      else for (let i = 0; i < n; i++) { const f = from[i], src = f >= 0 ? x : y, at = (f >= 0 ? f : ~f) * m; for (let j = 0; j < m; j++) out[i * m + j] = src[at + j]; }
      this[key] = out;
    }
    const join = (x, y, f, g) => { const out = new x.constructor(x.length + y.length); x.forEach((v, i) => { out[i] = f(v); }); y.forEach((v, i) => { out[x.length + i] = g(v); }); return out; }, same = v => v, none = [];
    this.r_t = join(p.r_t, w?.r_t || none, same, same); this.r_qty = join(p.r_qty, w?.r_qty || none, same, same); this.r_order = join(p.r_order, w?.r_order || none, i => here[i], i => there[i]);
    this.f_order = p.f_order.map(i => here[i]); this.rest = w?.rest.map(([id, q]) => [this.index(id), q]) || []; this.restAt = null; this.contrib = p.contrib.length ? p.contrib : w?.contrib || [];
    this.nO = n; this.quoted = null; this.paths = null; this.window = w ? [w.a, w.b] : null;
    this.link();
  }
  /** Position of order number `id` among the loaded ones, -1 when it is not loaded. */
  index(id) { const i = QL.upper(this.o_id, id) - 1; return i >= 0 && this.o_id[i] === id ? i : -1; }
  link() {
    const p = this, ins = this.ins, q = ins.qty_scale, tick = ins.tick;
    this.byOrder = new Map();
    let cash = 0, fee = 0, imp = 0;
    this.cash = new Float64Array(this.nF + 1); this.cost = new Float64Array(this.nF + 1);
    for (let i = 0; i < this.nF; i++) {
      const o = p.f_order[i];
      if (!this.byOrder.has(o)) this.byOrder.set(o, []);
      this.byOrder.get(o).push(i);
      cash -= p.f_side[i] * p.f_qty[i] / q * p.f_px[i] * tick; fee -= p.p_fee[i]; imp -= p.p_impact[i];
      this.cash[i + 1] = cash; this.cost[i + 1] = fee + imp;
    }
    this.shrunk = new Map();  // sizes taken off in place, which keeps the place in line
    p.r_order.forEach((o, i) => { if (!this.shrunk.has(o)) this.shrunk.set(o, []); this.shrunk.get(o).push(i); });
    // orders reach the exchange in the order they were sent
    this.arrive = Float64Array.from(p.o_arrive, (x, i, a) => isNaN(x) ? (i ? NaN : -Infinity) : x);
    for (let i = 0, last = -Infinity; i < this.nO; i++) { if (isNaN(this.arrive[i])) this.arrive[i] = last; last = this.arrive[i]; }
    this.taken = null;
  }
  /** Fills up to time t. */
  fills(t) { return QL.upper(this.f_t, t); }
  position(t) { const n = this.fills(t); return n ? this.f_pos[n - 1] / this.ins.qty_scale : 0; }
  net(t, mid) { const n = this.fills(t); return this.cash[n] + this.position(t) * mid * this.ins.tick - this.cost[n]; }
  /** Passive orders resting at time t. */
  live(t) {
    const out = [];
    for (let i = QL.upper(this.arrive, t) - 1, seen = 0; i >= 0 && seen < 400; i--, seen++)
      if (!this.o_aggr[i] && this.o_status[i] !== 3 && this.o_status[i] !== 5 && this.o_arrive[i] < t && !(this.o_end[i] <= t)) out.push(i);
    return out;
  }
  left(i, t) { let q = this.o_qty[i]; for (const f of this.byOrder.get(i) || []) if (this.f_t[f] <= t) q -= this.f_qty[f]; for (const s of this.shrunk.get(i) || []) if (this.r_t[s] <= t) q -= this.r_qty[s]; return q; }
  /** Last decision at or before t. */
  decision(t) { return QL.upper(this.o_decide, t) - 1; }
  static STATUS = ["live", "filled", "cancelled", "rejected", "aggressive", "in flight"];
  static REASON = ["queue", "trade-through", "crossing order", "hidden volume", "aggressive"];
};

/** Mid price after every change over the whole session: exact lookups at any time. */
Object.defineProperty(QL.Market.prototype, "mids", {
  get() {
    if (this._mids) return this._mids;
    const c = this.cursor.go(this.ev.lead), t = [], v = [], e = this.ev;
    while (c.k < e.n) { const now = e.t[c.k]; while (c.k < e.n && e.t[c.k] === now) c.step(); const m = c.mid; if (isFinite(m) && m !== v[v.length - 1]) { t.push(now); v.push(m); } }
    return this._mids = { t: Float64Array.from(t), v: Float64Array.from(v) };
  },
});
