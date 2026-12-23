// The browser's book of a running market against the engine's, message by message. node tests/live.test.js <messages.json>
const fs = require("fs"), path = require("path"), vm = require("vm"), assert = require("assert");
const dir = path.join(__dirname, "..", "python", "quantlob", "terminal", "static");
const ctx = { window: {}, document: { querySelector: () => null, querySelectorAll: () => [], createElement: () => ({}), head: { append() {} } }, performance, setTimeout, clearTimeout, requestAnimationFrame: () => 0, atob, Blob, Response, DecompressionStream, Uint8Array, console, location: { protocol: "http:" } };
ctx.window = ctx; vm.createContext(ctx);
for (const f of ["core.js", "market.js"]) vm.runInContext(fs.readFileSync(path.join(dir, f), "utf8") + (f === "core.js" ? "\nwindow.QL = QL;" : ""), ctx, { filename: f });
const QL = ctx.QL;
(async () => {
  const { messages, checks } = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  const h = messages[0]; QL.S.meta = { instrument: h.meta.instrument, t0: h.meta.t0 }; QL.live = { accounts: {}, account: "" };
  const m = new QL.LiveBook(await QL.unpacked(h.market)); let done = 0, runs = 0;
  const tick = h.meta.instrument.tick * 100, trades0 = null;
  for (let i = 0, j = 0; i < messages.length; i++) {
    const x = messages[i];
    if (x.ev) { const e = x.ev, n = QL.numbers; assert(m.append({ n: e.n, t: n(e.t, "f64"), kind: n(e.kind, "u8"), ref: n(e.ref, "u32"), px: n(e.px, "f64"), qty: n(e.qty, "f64") })); }
    if (x.run) {
      const e = await QL.unpacked(x.run.exp), o = await QL.unpacked(x.run.orders), num = QL.numbers(x.run.number, "u32"); o.rest ||= [];
      e.o_id = e.o_id.map(k => num[k]); o.o_id = o.o_id.map(k => num[k]);
      const r = new QL.Run(e, x.run.card, h.meta.instrument); r.attach(o); runs++;
      const a = x.accounts.fixed, now = x.now; assert.equal(r.nF, a.fills); assert(Math.abs(r.position(now + 1e12) - a.position) < 1e-9, "position");
      const alive = [...Array(r.nO).keys()].filter(k => !r.o_aggr[k] && r.o_status[k] === 0).map(k => r.o_id[k]).sort((p, q) => p - q), want = a.resting.map(z => z.id).sort((p, q) => p - q);
      assert.deepEqual(alive, want, "resting paper orders");
    }
    while (j < checks.length && checks[j].at === i) {
      const c = checks[j++]; m.main.go(m.n); assert.equal(m.info.total, c.count);
      for (const [s, k] of [[0, "1"], [1, "-1"]]) assert.deepEqual(m.main.depth(s, 12).map(l => [l.px * tick, l.qty, l.n]), c.book[k], `side ${k} at message ${i}`);
      assert.deepEqual(m.main.queue(0, c.book["1"][0][0] / tick).map(o => o.qty).slice(0, 40), c.queue);
      if (j % 40 === 0) { const at = Math.max(m.ev.lead, m.n - 3000); m.main.go(at); const b0 = JSON.stringify(m.main.depth(0, 5)); m.main.go(m.n); m.main.go(at); assert.equal(JSON.stringify(m.main.depth(0, 5)), b0, "going back and forth"); }
      done++;
    }
  }
  const t = m.tape; assert(t.every((x, i) => !i || x.t >= t[i - 1].t)); assert(m.mids.t.length > 50 && runs > 10);
  console.log(`${done} checks, ${runs} paper runs, ${m.n} events, ${t.length} trades`);
})().catch(e => { console.error(e); process.exit(1); });
