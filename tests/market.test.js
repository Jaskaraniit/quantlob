// The browser's replay engine against the C++ engine: book, place in the queue, position, at many moments.
// node tests/market.test.js [site folder]
const fs = require("fs"), path = require("path"), vm = require("vm");
const site = process.argv[2] || path.join(__dirname, "../terminal"), S = path.join(__dirname, "../python/quantlob/terminal/static");
let bad = 0;
const ok = (c, m) => { if (!c) bad++; console.log(c ? "ok  " : "FAIL", m); };
const W = { performance, setTimeout, Blob, Response, DecompressionStream, atob, console, requestAnimationFrame: f => setTimeout(f) };
W.window = W;
W.document = { createElement: () => ({ remove() {} }), head: { append(s) { try { vm.runInContext(fs.readFileSync(path.join(site, s.src), "utf8"), ctx); s.onload(); } catch (e) { s.onerror(e); } } } };
const ctx = vm.createContext(W);
for (const f of ["core.js", "market.js"]) vm.runInContext(fs.readFileSync(path.join(S, f), "utf8") + `\n//# sourceURL=${f}`, ctx);
const near = (a, b) => Math.abs(a - b) <= 1e-6 * Math.max(1, Math.abs(b));
(async () => {
  const QL = W.QL, keys = fs.readdirSync(path.join(site, "data/market"));
  const index = fs.existsSync(path.join(site, "data/index.js")) ? await QL.need("index") : null;
  for (const name of keys) {
    const doc = await QL.need(`doc/${name}`), id = doc.test.experiments[doc.primary], i0 = doc.dataset.instrument, run = new QL.Run(await QL.need(`exp/${id}`), {}, { ...i0, tick: i0.tick / i0.price_scale });
    const files = fs.readdirSync(path.join(site, "data/market", name)).map(f => +f.replace(".js", "")).sort((a, b) => a - b);
    let books = 0, queues = 0, ours = 0, pos = 0, n = 0, seen = 0, events = 0, decoded = 0; const T = [];
    for (const k of files) {  // every event window that was written
      const t0 = performance.now(), m = new QL.Market(await QL.need(`market/${name}/${k}`)); decoded += performance.now() - t0; events += m.n;
      run.attach(await QL.need(`orders/${id}/${k}`));
      const list = run.checks.filter(c => m.covers(c[0]) && c[0] >= m.info.a), order = [...list.keys()].sort((a, b) => (a * 7) % 24 - (b * 7) % 24);  // jump around, also backwards
      for (const j of order) {
        const [t, bids, asks, mine, p] = list[j], c = m.main.go(m.at(t));
        n++;
        const side = (s, want) => { const d = c.depth(s, 5); return d.length === want.length && d.every((l, i) => near(l.px, want[i][0]) && near(l.qty, want[i][1])); };
        books += side(0, bids) && side(1, asks);
        const live = run.live(t + 1);
        ours += live.length === mine.length;
        for (const [sd, px, rem, ahead, behind] of mine) {
          seen++;
          const i = live.find(i => run.o_side[i] === sd && near(run.o_px[i], px)), q = i == null ? null : m.place(c, sd > 0 ? 0 : 1, px, m.joined(run, i));
          queues += !!q && near(q.ahead, ahead) && near(q.behind, behind) && near(run.left(i, t), rem);
        }
        pos += near(run.position(t) * i0.qty_scale, p);
      }
      for (let i = 0; i < 40 / files.length; i++) { const x = performance.now(); m.main.go((i * 7919 * 31) % m.n); T.push(performance.now() - x); }
      QL.forget(`market/${name}/${k}`);
    }
    ok(n > 0 && books === n, `${name}: book equals C++ at ${books}/${n} moments (${files.length} windows, ${events} events, decoded in ${decoded.toFixed(0)} ms)`);
    ok(ours === n && queues === seen, `${name}: our live orders ${ours}/${n}, queue ahead, behind and size left ${queues}/${seen}`);
    ok(pos === n, `${name}: position ${pos}/${n}`);
    const last = run.f_t.length ? run.net(Infinity, run.e_mid[run.e_mid.length - 1]) : 0, net = doc.test.families[doc.primary].metrics.pnl_net;
    ok(near(last, net), `${name}: P&L rebuilt from fills ${last.toFixed(4)} equals the recorded ${net.toFixed(4)}`);
    T.sort((a, b) => a - b);
    console.log(`     random jump p50 ${T[T.length >> 1].toFixed(1)} ms p95 ${T[Math.floor(T.length * 0.95)].toFixed(1)} ms`);
    if (index) ok(index.datasets.some(d => d.name === name), `${name} is in the index`);
  }
  process.exit(bad ? 1 : 0);
})();
