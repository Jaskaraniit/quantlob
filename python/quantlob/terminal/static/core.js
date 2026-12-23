// @ts-check
"use strict";
// QUANTLOB TERMINAL, core: data packs, number formats, shared state.
// Plain scripts on purpose: the terminal opens from disk, from the local server and as a published page, without a build step.

/** The one global. Each file adds its part, in the order in which index.html loads them. @type {Record<string, any>} */
const QL = /** @type {any} */ (window).QL = (() => {
  // ------------------------------------------------------------- data files
  const raw = new Map(), ready = new Map(), KIND = { u8: Uint8Array, u16: Uint16Array, u32: Uint32Array, i32: Int32Array, f32: Float32Array, f64: Float64Array };

  /** @param {string} b64 */
  async function inflate(b64) {
    const A = /** @type {any} */ (Uint8Array);
    let bin = A.fromBase64?.(b64);
    if (!bin) { const t = atob(b64); bin = new Uint8Array(t.length); for (let i = 0; i < t.length; i++) bin[i] = t.charCodeAt(i); }
    const s = new Blob([bin]).stream().pipeThrough(new DecompressionStream("gzip"));
    return new Uint8Array(await new Response(s).arrayBuffer());
  }
  /** Arrays are stored as byte planes, see terminal/pack.py. @param {any} head @param {Uint8Array} src */
  function unpack(head, src) {
    const out = { ...head };
    for (const [name, kind, n, at] of head.arrays) {
      const T = KIND[kind], w = T.BYTES_PER_ELEMENT;
      if (w === 1) { out[name] = src.slice(at, at + n); continue; }
      if (w === 2) { const u = new Uint16Array(n); for (let i = 0, a = at, b = at + n; i < n; i++) u[i] = src[a++] | src[b++] << 8; out[name] = u; continue; }
      const words = w / 4, u = new Uint32Array(n * words);  // whole 32-bit words: several times faster than byte by byte
      for (let k = 0; k < words; k++) for (let i = 0, j = k, a = at + 4 * k * n, b = a + n, c = b + n, d = c + n; i < n; i++, j += words) u[j] = src[a++] | src[b++] << 8 | src[c++] << 16 | src[d++] << 24;
      out[name] = new T(u.buffer);
    }
    return out;
  }
  /** A pack that came in a message instead of a file. @param {{head: any, b64: string}} o */
  const unpacked = async o => unpack(o.head, await inflate(o.b64));
  /** Plain little-endian numbers in base64. @param {string} b64 @param {string} kind */
  const numbers = (b64, kind) => { const t = atob(b64), u = new Uint8Array(t.length); for (let i = 0; i < t.length; i++) u[i] = t.charCodeAt(i); return new KIND[kind](u.buffer); };
  const doc = (name, d) => { raw.set(name, d); };
  const pack = (name, head, b64) => { raw.set(name, { head, b64 }); };

  /** Load a data file once. @param {string} name @returns {Promise<any>} */
  function need(name) {
    let p = ready.get(name);
    if (!p) {
      p = new Promise((ok, no) => {
        const s = document.createElement("script");
        s.src = `data/${name}.js`;
        s.onload = async () => {
          const d = raw.get(name);
          raw.delete(name); s.remove();
          const t = performance.now();
          try { const x = d?.b64 ? unpack(d.head, await inflate(d.b64)) : d; if (d?.b64) x.ms = performance.now() - t; ok(x); } catch (e) { no(e); }
        };
        s.onerror = () => { ready.delete(name); s.remove(); no(new Error(`data file ${name} is missing`)); };
        document.head.append(s);
      });
      ready.set(name, p);
    }
    return p;
  }
  /** Keep memory bounded when many markets are opened. @param {string} name */
  const forget = name => ready.delete(name);

  // ---------------------------------------------------------------- formats
  const MINUS = "\u2212", nf = new Map();
  const fixed = (x, d) => { let f = nf.get(d); if (!f) nf.set(d, f = new Intl.NumberFormat("en-US", { minimumFractionDigits: d, maximumFractionDigits: d })); return f.format(x); };
  /** @param {number|null|undefined} x */
  const num = (x, d = 2, plus = false) => x == null || !isFinite(x) ? "n/a" : (Math.abs(x) < 0.5 * 10 ** -d ? fixed(0, d) : (x < 0 ? MINUS : plus ? "+" : "") + fixed(Math.abs(x), d));
  const usd = (x, d = 2, plus = true) => x == null || !isFinite(x) ? "n/a" : (x < 0 ? MINUS : plus && x > 0 ? "+" : "") + "$" + fixed(Math.abs(x), d);
  const pct = (x, d = 1) => x == null || !isFinite(x) ? "n/a" : num(100 * x, d) + "%";
  /** Three significant digits with k/M suffix, for axes and sizes. @param {number} x */
  const short = x => { if (x == null || !isFinite(x)) return "n/a"; const a = Math.abs(x), s = x < 0 ? MINUS : ""; if (a === 0) return "0"; const [v, u] = a >= 1e9 ? [a / 1e9, "B"] : a >= 1e6 ? [a / 1e6, "M"] : a >= 1e4 ? [a / 1e3, "k"] : [a, ""]; return s + (v >= 100 ? fixed(v, 0) : v >= 1 ? String(+v.toPrecision(3)) : String(+v.toPrecision(2))) + u; };
  /** Duration in ns as the most readable unit. @param {number} ns */
  const span = ns => { const a = Math.abs(ns); return !isFinite(ns) ? "n/a" : a < 1e3 ? num(ns, 0) + " ns" : a < 1e6 ? num(ns / 1e3, 1) + " \u00b5s" : a < 1e9 ? num(ns / 1e6, a < 1e7 ? 2 : 0) + " ms" : a < 6e10 ? num(ns / 1e9, 1) + " s" : num(ns / 6e10, 1) + " min"; };
  /** Typographic minus in texts that come from Python. */
  const minus = s => String(s).replace(/(^|[\s(])-(?=\d)/g, "$1" + MINUS);
  const esc = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] || c);
  const sign = x => x > 0 ? "up" : x < 0 ? "dn" : "";

  /** Clock text for `t` ns after the start of the test session. */
  function clock(t, digits = 3) {
    const d = S.meta;
    if (!d || t == null || !isFinite(t)) return "--:--:--";
    let s = d.t0 / 1e9 + t / 1e9;
    s %= 86400;
    const ms = Math.floor(s * 10 ** digits + 1e-6), p = (x, n = 2) => String(x).padStart(n, "0"), q = 10 ** digits, w = Math.floor(ms / q);
    return `${p(Math.floor(w / 3600))}:${p(Math.floor(w / 60) % 60)}:${p(w % 60)}` + (digits ? "." + p(ms % q, digits) : "");
  }
  /** Inverse of clock(). @param {string} s */
  function parseClock(s) {
    const m = s.trim().match(/^(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d+)?))?$/), d = S.meta;
    if (!m || !d) return null;
    let v = +m[1] * 3600 + +m[2] * 60 + +(m[3] || 0), base = d.t0 / 1e9;
    base %= 86400;
    if (!d.day_clock && v < base - 43200) v += 86400;
    return (v - base) * 1e9;
  }

  // ----------------------------------------------------------- shared state
  // Every screen reads from S and changes it with set(). One animation frame later the panels that depend on a changed
  // key redraw. This is what links the screens: a click anywhere moves the same clock, order, fill or region.
  const S = {
    route: "", mode: "REPLAY", meta: null, exp: "", t: 0, k: 0, playing: false, speed: 1,
    view: /** @type {null|number[]} */ (null), region: /** @type {null|number[]} */ (null),
    order: -1, fill: -1, event: -1, market: "", hover: /** @type {null|number} */ (null), compare: /** @type {string[]} */ ([]),
  };
  /** Loaded objects of the current dataset and experiment. */
  const D = { index: null, doc: null, session: null, market: null, exp: null, runs: {}, cards: {}, views: {}, watch: null, cross: null, catalog: null };
  const listeners = [], dirty = new Set();
  let queued = false;
  const on = (keys, fn) => { const l = { keys: new Set(keys), fn }; listeners.push(l); return () => { const i = listeners.indexOf(l); if (i >= 0) listeners.splice(i, 1); }; };
  function flush() {
    queued = false;
    const c = new Set(dirty);
    dirty.clear();
    for (const l of [...listeners]) for (const k of l.keys) if (c.has(k)) { l.fn(c); break; }
  }
  const touch = (...keys) => { keys.forEach(k => dirty.add(k)); if (!queued) { queued = true; requestAnimationFrame(flush); } };
  function set(patch) { for (const k in patch) if (S[k] !== patch[k]) { S[k] = patch[k]; touch(k); } }

  // ----------------------------------------------------------- small helpers
  /** Number of values <= x in a sorted array. */
  const upper = (a, x) => { let lo = 0, hi = a.length; while (lo < hi) { const m = (lo + hi) >> 1; a[m] <= x ? lo = m + 1 : hi = m; } return lo; };
  const sum = a => { let s = 0; for (const x of a) s += x; return s; };
  const mean = a => a.length ? sum(a) / a.length : NaN;
  const sd = a => { if (a.length < 2) return 0; const m = mean(a); let s = 0; for (const x of a) s += (x - m) ** 2; return Math.sqrt(s / (a.length - 1)); };
  const sorted = a => Float64Array.from(a).sort();
  const quantile = (s, q) => { if (!s.length) return NaN; const i = q * (s.length - 1), j = Math.floor(i); return s[j] + (s[Math.min(j + 1, s.length - 1)] - s[j]) * (i - j); };
  const range = (n, f = i => i) => Array.from({ length: n }, (_, i) => f(i));
  /** Small seeded generator (mulberry32): bootstraps in the browser give the same picture every time. */
  const rng = seed => () => { seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  const $ = (s, el = document) => /** @type {any} */ (el.querySelector(s)), $$ = (s, el = document) => /** @type {any[]} */ ([...el.querySelectorAll(s)]);

  /** Markets with a study on real data: the data are here, or only the published statistics. @param {any} m */
  const studied = m => m.status === "real" || m.status === "published";

  return { studied, doc, pack, unpacked, numbers, need, forget, minus, num, usd, pct, short, span, esc, sign, clock, parseClock, S, D, on, set, touch, flush, upper, sum, mean, sd, sorted, quantile, range, rng, $, $$, MINUS };
})();
