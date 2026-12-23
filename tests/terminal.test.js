// The terminal in a real browser: every screen on every market, linking, replay, shortcuts, exports, server.
// Needs: python -m quantlob serve --port 8799
// node tests/terminal.test.js [part] [screenshot folder]     part: screens | use | markets | sizes | all (default)
const { chromium } = require("playwright");
const fs = require("fs");
const PART = process.argv[2] || "all", SHOTS = process.argv[3], URL = process.env.QL_URL || "http://127.0.0.1:8799/";
let bad = 0, good = 0;
const ok = (c, m) => { if (c) good++; else bad++; if (!c || !process.env.QUIET) console.log(c ? "ok  " : "FAIL", m); };

async function open(b, hash = "overview", size = { width: 1920, height: 1080 }, more = {}) {
  const c = await b.newContext({ viewport: size, acceptDownloads: true, ...more }), p = await c.newPage(), errs = [];
  p.on("pageerror", e => errs.push(e.message));
  p.on("console", m => m.type() === "error" && !/ERR_|fonts|net::/.test(m.text()) && errs.push(m.text().slice(0, 200)));
  await p.goto(URL + "#" + hash);
  await p.waitForFunction(() => document.body.dataset.ready === "1", null, { timeout: 30000 });
  return { c, p, errs };
}
/** What is wrong with the visible screen, as a list of short texts. */
const inspect = () => {
  const out = [], t = document.querySelector("#main").innerText, m = t.match(/.{0,30}(undefined(?!-behavior)|NaN|\[object|Infinity).{0,20}/);
  if (m) out.push("text: " + m[0]);
  for (const e of document.querySelectorAll(".p")) {
    const id = e.dataset.p;
    if (/panel failed/.test(e.innerText)) out.push(id + " failed");
    if (e.scrollWidth > e.clientWidth + 2) out.push(id + " wider than its frame");
    const c = e.querySelector(".plot canvas, .pb > canvas");
    if (c && !c.hidden && c.width > 10 && c.height > 10) { const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4 * 37) if (d[i]) n++; if (n < 5) out.push(id + " drew nothing"); }
  }
  if (document.documentElement.scrollWidth > innerWidth + 1) out.push("page scrolls sideways");
  return out;
};

/** Every screen on every market. Screens about all markets do not change with the market, so they are visited once. */
async function screens(b) {
  const first = await open(b, "center"), names = await first.p.evaluate(() => QL.D.index.datasets.map(d => d.name)), all = await first.p.evaluate(() => Object.entries(QL.views).filter(([, v]) => v[1] !== "LIVE").map(([k, v]) => [k, v[1]]));
  const own = [...all.filter(v => !["UNIVERSE", "CROSS-MARKET"].includes(v[1])).map(v => v[0]), "report"], shared = [...all.filter(v => ["UNIVERSE", "CROSS-MARKET"].includes(v[1])).map(v => v[0]), "home", "architecture"];
  const visit = async (p, views) => { const wrong = []; for (const v of views) { await p.evaluate(v => { location.hash = v; }, v); await p.waitForFunction(v => QL.S.route === v, v); await p.waitForTimeout(110); const w = await p.evaluate(inspect); if (w.length) wrong.push(`${v}: ${w.join(", ")}`); } return wrong; };
  await first.p.evaluate(() => QL.needCross()); await first.p.waitForFunction(() => QL.D.cross || !QL.D.index.has_cross);
  const w0 = await visit(first.p, shared); ok(!w0.length, `${shared.length} screens about all markets without a fault${w0.length ? " | " + w0.join(" | ") : ""}`);
  const todo = [...names], errs = first.errs, work = async ({ p }) => {
    for (let n; (n = todo.shift());) {
      await p.evaluate(n => QL.open(n), n);
      await p.waitForFunction(n => QL.S.meta?.name === n && QL.D.market && QL.D.exp?.card.dataset.startsWith(n) && QL.D.exp.window, n, { timeout: 30000 });
      const wrong = await visit(p, own);
      ok(!wrong.length, `${n}: ${own.length} screens without a fault${wrong.length ? " | " + wrong.join(" | ") : ""}`);
    }
  };
  const more = await Promise.all([0, 1, 2].map(() => open(b, "center"))); await Promise.all([first, ...more].map(work)); for (const m of more) errs.push(...m.errs);
  ok(!errs.length, "no script errors on any screen " + [...new Set(errs)].slice(0, 4).join(" | "));
  for (const m of [first, ...more]) await m.c.close();
}

async function use(b) {
  const { p, errs } = await open(b, "home");
  const S = k => p.evaluate(k => QL.S[k], k), text = s => p.textContent(s);
  ok(/QUANTLOB/.test(await text(".hero h1")) && (await p.$$(".find tbody tr")).length === await p.evaluate(() => QL.D.index.datasets.length), "landing page lists every market");
  await p.click("[data-g=center]"); await p.waitForFunction(() => QL.S.route === "center"); await p.keyboard.press("m"); await p.waitForFunction(() => QL.S.route === "overview" && document.querySelector(".ladder tbody tr"));
  // --- replay by event, by button, by key
  const k0 = await S("k");
  await p.click("[data-step='1']"); ok(await S("k") === k0 + 1, "one event forward");
  await p.keyboard.press("ArrowRight"); await p.keyboard.press("Shift+ArrowRight"); ok(await S("k") === k0 + 102, "arrow keys: 1 and 100 events");
  await p.keyboard.press("Alt+ArrowLeft"); await p.keyboard.press("ArrowLeft"); ok(await S("k") === k0 + 91, "back 10 and 1");
  await p.selectOption("#speed", "20"); const t0 = await S("t"); await p.keyboard.press("Space"); await p.waitForTimeout(700); const mid = await S("playing"); await p.keyboard.press("Space"); const t1 = await S("t"); await p.waitForTimeout(150);
  ok(mid && t1 - t0 > 5e9 && await S("t") === t1, `space plays and pauses (${((t1 - t0) / 1e9).toFixed(1)} s of market in 0.7 s)`);
  await p.fill("#jump", "14:30:00.5"); await p.press("#jump", "Enter"); await p.waitForTimeout(80); ok((await text("#h-clock")).startsWith("14:30:00.500"), "jump to a time"); await p.waitForFunction(() => QL.D.market.covers(QL.S.t) || QL.lost); ok(true, "the messages of that moment are loaded, or the page says that they are not on disk");
  const box = await (await p.$("#mini")).boundingBox(); await p.mouse.click(box.x + box.width * 0.75, box.y + 10); ok(Math.abs(await S("t") / await p.evaluate(() => QL.panels && (QL.S.meta.t1 - QL.S.meta.t0)) - 0.75) < 0.01, "click on the session strip");
  // --- linking: a fill moves every screen
  await p.keyboard.press("."); for (let i = 0; i < 40 && !(await p.evaluate(() => QL.D.exp.f_maker[QL.S.fill])); i++) await p.keyboard.press("."); await p.waitForFunction(() => QL.D.market.covers(QL.S.t)); const f = await S("fill"), ft = await p.evaluate(f => QL.D.exp.f_t[f], f); ok(f >= 0 && await S("t") === ft && await S("order") === await p.evaluate(f => QL.D.exp.f_order[f], f), "next fill selects the fill, its order and its time");
  await p.evaluate(() => { location.hash = "fills"; }); await p.waitForTimeout(200); const tr = await text(".chain"); ok(["Market state", "Signal", "Decision", "Quote", "Queue position", "Queue depletion", "Fill", "Markout", "Inventory", "P&L of this fill"].every(x => tr.includes(x)) && !/undefined|NaN/.test(tr), "life of the fill in ten stages, market state to P&L");
  const whole = await p.evaluate(() => { const r = QL.D.exp, f = QL.S.fill, v = r.p_spread[f] + r.p_slip[f] + r.p_adverse[f] + r.p_inventory[f] + r.p_fee[f] + r.p_impact[f]; return [document.querySelector(".chain > div:last-child b").textContent, QL.usd(v, 3)]; }); ok(whole[0] === whole[1], `the last stage is the sum of the recorded parts (${whole[0]})`);
  await p.keyboard.press("q"); await p.waitForTimeout(200); ok(await S("route") === "queue" && /Queue when we joined/.test(await text("[data-p=queueFacts]")), "Q opens the queue of the same order");
  await p.evaluate(() => { location.hash = "drawdown"; }); await p.waitForTimeout(200); await p.click("[data-p=ddTable] tr[data-i='0']"); const g = await S("region"); ok(g && await S("t") === g[1] && !/n\/a/.test(await text("[data-p=region] dl")), "a drawdown sets region and clock, and the region statistics follow");
  await p.evaluate(() => { location.hash = "micro"; }); await p.waitForTimeout(250);
  const plot = await (await p.$("[data-p=ofi] .over")).boundingBox(); await p.mouse.move(plot.x + 200, plot.y + 40); await p.mouse.down(); await p.mouse.move(plot.x + 330, plot.y + 45, { steps: 4 }); await p.mouse.up(); const r2 = await S("region"); ok(r2 && r2[1] > r2[0] && r2[0] !== g[0], "drag on a chart selects a region");
  const v0 = await S("view"); await p.mouse.move(plot.x + 250, plot.y + 40); await p.mouse.wheel(0, -400); await p.waitForTimeout(80); const v1 = await S("view"); ok(v1[1] - v1[0] < v0[1] - v0[0], "wheel zooms all time charts"); await p.keyboard.press("r"); ok(await S("view") === null && await S("region") === null, "R resets zoom and selection");
  // --- inspector
  await p.evaluate(() => { location.hash = "book"; }); await p.waitForTimeout(150); await p.evaluate(() => QL.seekEvent(QL.D.market.ev.lead + 5000)); await p.waitForTimeout(100); await p.click("[data-p=eventLog] tr[data-i='3']"); await p.waitForTimeout(100);
  const ins = await text("#inspect"); ok(["Time", "Type", "Order number", "Price", "Size", "Best bid", "Inventory", "Net P&L", "Reservation price", "Latency"].every(x => ins.includes(x)), "event inspector shows event, book, strategy, position and P&L"); await p.keyboard.press("Escape");
  // --- event log and replay agree with the engine at a jump backwards
  const same = await p.evaluate(async () => { const c = QL.D.exp.checks, pick = QL.range(Math.min(14, c.length), i => c[Math.floor((c.length - 1) * (1 - i / 13))]).filter(Boolean); let n = 0, m = 0; for (const x of pick) { QL.seek(x[0]); for (let i = 0; i < 100 && !(QL.D.market.covers(x[0]) || QL.lost); i++) await new Promise(r => setTimeout(r, 100)); if (!QL.D.market.covers(x[0])) continue; QL.seek(x[0]); const b = QL.D.market.main, d = [0, 1].map(s => b.depth(s, 5).map(l => [l.px, l.qty])); m++; n += JSON.stringify(d) === JSON.stringify([x[1], x[2]]); } return [n, m]; }); ok(same[0] === same[1] && same[1] > (await p.evaluate(() => QL.health) ? 7 : 1), `book equals C++ at ${same[0]}/${same[1]} moments across the day, jumping backwards from window to window`);
  // --- experiments, comparison, header
  await p.keyboard.press("e"); await p.waitForTimeout(200); for (const i of [1, 2]) await p.click(`[data-p=expTable] tr[data-i='${i}'] td:first-child`); await p.waitForTimeout(60); ok((await S("compare")).length === 2 && (await p.$$("[data-p=cmpMatrix] thead th")).length === 3, "two experiments side by side");
  const other = await p.evaluate(() => QL.S.meta.experiments.fixed); await p.selectOption("#exp", other); await p.waitForFunction(o => QL.S.exp === o && QL.D.exp.card.id === o, other); ok(await p.waitForFunction(() => document.querySelector("#h-strat").textContent.startsWith("Fixed spread"), null, { timeout: 5000 }).then(() => true, () => false), "switching the experiment changes orders, fills and header");
  const race = await p.evaluate(async () => {  // the orders of one run arrive late, after another run was chosen
    const need = QL.need, x = QL.S.meta.experiments, k = QL.D.market.info.k, wait = ms => new Promise(r => setTimeout(r, ms)), slow = `orders/${x.signal}/${k}`;
    QL.need = n => n === slow ? wait(400).then(() => need(n)) : need(n);
    const a = QL.openExp(x.signal); await wait(120); await QL.openExp(x.fixed); const n = QL.D.exp.nO, id = QL.D.exp.card.id; await a; await wait(50); QL.need = need;
    return QL.S.exp === x.fixed && QL.D.exp.card.id === id && id === x.fixed && QL.D.exp.nO === n && n > 0 && QL.D.orders?.o_id.length === (await need(`orders/${x.fixed}/${k}`)).o_id.length;
  });
  ok(race, "orders that arrive late never land in another run");
  const rep = await p.evaluate(() => { const d = QL.reportDoc(), n = QL.card(QL.S.exp).results.maker_fills, t = JSON.stringify(d.blocks), bad = (t.match(/Only (\d+) maker fills/) || [])[1]; return { n, bad, mc: t.includes("mcFan") || t.includes("FLAG"), rob: QL.rob }; });
  ok((rep.bad == null || +rep.bad === rep.n) && !rep.mc && rep.rob === null, "a report on another strategy carries that strategy's limitations, not the chosen one's");
  // --- files
  const save = async (go, test, name) => { await p.waitForTimeout(130);  /* Chromium drops more than ten downloads in one second */ const [d] = await Promise.all([p.waitForEvent("download"), go()]); const buf = fs.readFileSync(await d.path()); ok(test(buf), `${name}: ${d.suggestedFilename()} (${buf.length} bytes)`); if (SHOTS && /pdf$/.test(d.suggestedFilename())) fs.writeFileSync(`${SHOTS}/${d.suggestedFilename()}`, buf); return buf; };
  await p.evaluate(() => { location.hash = "pnl"; }); await p.waitForTimeout(200);
  for (const [x, t] of [["png", z => z.slice(1, 4).toString() === "PNG"], ["svg", z => /^<svg/.test(z) && !/NaN/.test(z)], ["csv", z => z.toString().split("\n").length > 100]]) { await p.hover("[data-p=pnlCurve]"); await save(() => p.click(`[data-p=pnlCurve] [data-x=${x}]`), t, "chart export"); }
  const n = await p.evaluate(() => QL.exports.length); for (let i = 0; i < n; i++) { const label = await p.evaluate(i => QL.exports[i][0], i), test = { PDF: z => z.slice(0, 5).toString() === "%PDF-" && z.slice(-6).toString().includes("EOF") && z.length > 50000, HTML: z => /<svg/.test(z) && !/undefined|NaN/.test(z), Markdown: z => /## Reproducibility/.test(z) && !/undefined|NaN/.test(z), JSON: z => !!JSON.parse(z), CSV: z => z.toString().split("\n").length > 5 }[label.split(", ")[1]]; await save(async () => { await p.click("#b-export"); await p.click(`#menu button[data-i='${i}']`); }, test, label); }
  // --- server: engine runs on development data only
  if (await p.evaluate(() => !!QL.health)) {
    const before = errs.length;
    const m = await p.evaluate(() => QL.S.meta.name), sim = await p.evaluate(m => { const c = QL.D.exp.card.config; return QL.api("simulate", { dataset: m, kind: 0, base_half_spread: 0.5, gamma: 1, spread_mult: 1, inv_penalty: 1, signal_x: 1, quote_qty: 100, max_pos: 1000, latency_ms: 1, queue: 0 }); }, m);
    ok(sim.window === "validation" && sim.metrics.maker_fills > 0, `engine on demand: ${sim.metrics?.maker_fills} fills in ${sim.ms?.toFixed(0)} ms, validation window`);
    ok(/must be between/.test((await p.evaluate(m => QL.api("simulate", { dataset: m, kind: 9 }), m)).error || ""), "bad input is refused with a reason");
    const id = await p.evaluate(() => QL.S.exp), rep = await p.evaluate(id => QL.api("reproduce", { id }), id); ok(rep.identical === true, `${id} reproduces, every fill identical`);
    const et = await p.evaluate(m => QL.api("enginetest", { dataset: m }), m); ok(et.identical && et.tape_ms < et.book_ms, `both engine paths identical (${et.book_ms.toFixed(1)} ms live book, ${et.tape_ms.toFixed(1)} ms tape)`);
    const st = await p.evaluate(async () => [(await fetch("../python/quantlob/sim.py")).status, (await fetch("%2e%2e/Makefile")).status, (await fetch("api/nothing", { method: "POST", body: "{}" })).status]); ok(st.every(x => x === 404 || x === 403), "the server serves nothing outside the terminal folder");
    errs.splice(before, 9, ...errs.slice(before).filter(e => !/status of 40[034]/.test(e)));  // the browser logs the refusals provoked above
    await p.evaluate(() => { location.hash = "lab"; }); await p.waitForTimeout(200); await p.click("[data-p=labRun] .go"); await p.waitForSelector("[data-p=labTrials] tbody tr"); ok(true, "strategy lab runs a trial from the form");
  }
  // --- demo mode, small screens
  await p.click("#b-demo"); await p.waitForFunction(() => QL.S.meta.demo && QL.S.playing, null, { timeout: 15000 }); ok(await p.isVisible("#demo"), "demo mode plays and is labelled DEMO DATA"); const s0 = await S("t"); await p.waitForTimeout(400); ok(await S("t") > s0, "demo is moving"); await p.evaluate(() => QL.pause());
  ok(!errs.length, "no script errors while using it " + [...new Set(errs)].slice(0, 4).join(" | ")); await p.context().close();
}

async function sizes(b) {
  for (const [w, h, name] of [[390, 844, "phone"], [820, 1180, "tablet"], [1366, 768, "laptop"], [2560, 1440, "wide desktop"]]) {
    const x = await open(b, "overview", { width: w, height: h }), wrong = []; await x.p.waitForTimeout(200);
    for (const v of ["center", "overview", "queue", "fills", "compare", "matrix", "question", "pnl", "verdict", "datacenter", "home", "robustness"]) { await x.p.evaluate(v => { location.hash = v; }, v); await x.p.waitForTimeout(150); const q = await x.p.evaluate(inspect); if (q.length) wrong.push(v + ": " + q.join(", ")); if (SHOTS) await x.p.screenshot({ path: `${SHOTS}/${name.split(" ")[0]}-${v}.png` }); }
    ok(!wrong.length && !x.errs.length, `${name} ${w}x${h} ${wrong.join(" | ")} ${x.errs.slice(0, 2).join(" ")}`); await x.c.close();
  }
}

/** Markets, sessions and the links between them. */
async function markets(b) {
  const { p, errs } = await open(b, "center"), text = s => p.textContent(s), S = k => p.evaluate(k => QL.S[k], k), n = q => p.evaluate(q => document.querySelectorAll(q).length, q), at = r => p.waitForFunction(r => QL.S.route === r, r), go = async r => { await p.evaluate(r => QL.go(r), r); await at(r); await p.waitForTimeout(150); };
  const U = await p.evaluate(() => QL.D.index.universe.markets.map(m => ({ s: m.symbol, v: m.venue, st: m.status, k: QL.mainOf(m) })));
  // --- hierarchical browser
  ok(await n("#tree h2") === new Set(U.map(u => u.v)).size && await n("#tree a.m") === U.length, `market browser: ${U.length} markets under ${await n("#tree h2")} venues`);
  await p.click("#tree h2[data-v=NASDAQ]"); ok(await n("#tree a.m") === U.filter(u => u.v !== "NASDAQ").length, "a venue collapses"); await p.click("#tree h2[data-v=NASDAQ]"); ok(await n("#tree a.m") === U.length, "and opens again");
  await p.fill("#find", "btc"); ok(await n("#tree a.m") === 1, "the filter finds BTCUSD"); await p.press("#find", "Enter"); await p.waitForFunction(() => QL.S.market === "BTCUSD" && QL.D.exp && QL.D.market && QL.S.meta.market === "BTCUSD"); ok(await n("#tree a.m") === U.length && /BTCUSD/.test(await text("#tree a.on")) && (await text("#h-sym")) === "BTCUSD", "Enter opens it: header, list and clock change together");
  const marks = await p.evaluate(() => QL.D.index.universe.markets.every(m => { const a = document.querySelector(`#tree a[data-m="${m.symbol}"] .mk`); return a && a.classList.contains(m.status); })); ok(marks, "every market carries the mark of its data: real, missing or demo");
  // --- keyboard and palette
  const stock = U.filter(u => u.v === "NASDAQ" && u.k)[1]; await p.keyboard.press("/"); await p.fill("#p-in", `${stock.s} QP`); await p.keyboard.press("Enter"); await p.waitForFunction(x => QL.S.route === "queue" && QL.S.market === x && QL.D.exp && QL.D.market, stock.s); ok(true, `palette: "${stock.s} QP" opens the queue of ${stock.s}`);
  await p.keyboard.press("/"); await p.fill("#p-in", "capacity map"); await p.keyboard.press("Enter"); await at("xcapacity"); ok(true, "palette: a screen by its name");
  await p.evaluate(() => document.activeElement.blur()); await p.keyboard.press("m"); await at("overview"); const m0 = await S("market"); await p.keyboard.press("ArrowDown"); await p.waitForFunction(m => QL.S.market !== m && QL.S.meta.market === QL.S.market && QL.D.exp, m0); ok(true, "arrow down opens the next market");
  // --- nothing of one market is left when another is open
  const clean = await p.evaluate(async () => { const out = []; for (const d of QL.D.index.datasets.slice(0, 5)) { await QL.open(d.name); const e = QL.D.exp; out.push(e.card.dataset.startsWith(d.name) && QL.S.fill === -1 && QL.S.region === null && Math.abs(QL.D.session.n * 1e9 - (QL.S.meta.t1 - QL.S.meta.t0)) < 5e9 && QL.D.doc.name === d.name); } return out; }); ok(clean.every(Boolean), `switching through ${clean.length} markets leaves nothing of the last one behind`);
  // --- every overview leads to a market
  await go("center"); const tile = await p.evaluate(() => [...document.querySelectorAll("a.mt")].map(a => a.dataset.m)[2]); await p.click(`a.mt[data-m="${tile}"]`); await p.waitForFunction(m => QL.S.route === "overview" && QL.S.meta.market === m, tile); ok(true, `a tile of the command center opens ${tile}`);
  await go("watch"); await p.click("[data-p=watchTable] th[data-sort='4']"); const w = await p.evaluate(() => [...document.querySelectorAll("[data-p=watchTable] tbody tr:not(.off) td:nth-child(5)")].map(t => parseFloat(t.textContent.replaceAll(",", "").replace("\u2212", "-"))).filter(isFinite)); ok(w.length > 3 && w.every((v, i) => !i || v <= w[i - 1] + 1e-9), "the watchlist sorts by a column");
  await go("compare"); await p.click("[data-p=cmpHeat] th[data-sort='6']"); await p.waitForTimeout(80); ok((await p.inputValue("[data-p=cmpRank] select")) === "vol_1m_bps", "sorting the comparison moves the ranking to the same metric");
  const row = await p.evaluate(() => { const r = [...document.querySelectorAll("[data-p=cmpHeat] tbody tr")].find(r => !r.classList.contains("on")); return r.dataset.n; }); await p.click(`[data-p=cmpHeat] tr[data-n="${row}"] td.l`); await p.waitForFunction(k => QL.S.meta.name === k, row); ok(true, "a row of the comparison opens its market");
  await go("map"); const pre = await p.$$eval("[data-p=mapPlot] [data-r=p] option", o => o.length); await p.selectOption("[data-p=mapPlot] [data-r=p]", "1"); await p.waitForTimeout(100); ok(pre >= 5 && (await p.inputValue("[data-p=mapPlot] [data-r=x]")) === "spread_ticks", "the map has presets and free axes");
  // --- data center, and a market without data
  await go("datacenter"); await p.waitForFunction(() => QL.D.catalog); ok(await n("[data-p=dcTable] tbody tr") >= U.length && /READY/.test(await text("[data-p=dcTable]")), "the data center lists every session"); await p.click("[data-p=dcTable] tbody tr"); await p.waitForTimeout(100); const q = await text("[data-p=dcChecks]"); ok(["Time order", "Duplicate order ids", "Crossed books", "Orphan executions", "Session boundaries"].every(x => q.includes(x)) && /PASS/.test(q), "quality checks with their counts");
  const miss = await p.evaluate(async () => { const u = QL.D.index.universe.markets, m = u.find(x => x.symbol === "NFLX"), keep = { status: m.status, sessions: m.sessions }, sets = QL.D.index.datasets; Object.assign(m, { status: "missing", sessions: [] }); QL.D.index.datasets = sets.filter(d => d.market !== "NFLX"); QL.go("center"); await new Promise(r => setTimeout(r, 200)); const a = document.querySelector("#main").innerText; QL.openMarket("NFLX"); await new Promise(r => setTimeout(r, 250)); const out = [a, QL.S.route, document.querySelector("#main").innerText, QL.S.meta.market]; Object.assign(m, keep); QL.D.index.datasets = sets; return out; });
  ok(/DATA NOT INSTALLED/.test(miss[0]) && miss[1] === "datacenter" && /DATA REQUIRED/.test(miss[2]) && /quantlob\.data\.itch/.test(miss[2]) && miss[3] !== "NFLX", "a market without data says so, shows how to get it, and shows no numbers");
  // --- cross-market screens
  if (await p.evaluate(() => QL.D.index.has_cross)) {
    await go("question"); await p.waitForFunction(() => QL.D.cross); await p.waitForTimeout(150); const a = await text("[data-p=xAnswer]"), h = await p.evaluate(() => [QL.D.cross.answer.headline, QL.D.cross.names.length]); ok(a.includes(h[0]) && a.includes(String(h[1])), `the answer is the stored one: ${h[0].toLowerCase()}, ${h[1]} sessions`);
    ok(await n("[data-p=xBehaviors] tbody tr") === await p.evaluate(() => QL.D.cross.behaviors.length) && await n("[data-p=xBehaviors] tbody tr:first-child .d") === h[1], "every behavior for every market");
    await go("matrix"); const cell = await p.evaluate(() => { const i = QL.D.cross.names.indexOf(QL.D.cross.names.find(n => QL.D.cross.markets[n].baseline.fixed.base.maker_fills >= 20)); return [QL.D.cross.names[i], document.querySelectorAll("[data-p=mxHeat] tbody tr:first-child td")[i + 1].textContent, QL.num(QL.D.cross.markets[QL.D.cross.names[i]].baseline.fixed.base.net_bps, 2, true)]; }); ok(cell[1] === cell[2], `the matrix shows the stored number for ${cell[0]} (${cell[1]} bps)`);
    await p.selectOption("[data-p=mxHeat] select", "fill_rate"); await p.click("[data-p=mxHeat] [data-k=test]"); await p.waitForTimeout(80); ok(/locked test/i.test(await text("[data-p=mxHeat] .fine")), "metric and kind of settings can be chosen, and the table says which it shows");
    const all = await p.evaluate(() => { const d = QL.reportAll(), t = JSON.stringify(d.blocks); return [d.blocks.filter(b => b.h).map(b => b.h), /undefined|NaN|\[object/.test(t), d.blocks.filter(b => b.chart).length]; }); ok(all[0].length === 19 && !all[1] && all[2] >= 15, `multi-market report: ${all[0].length} sections, ${all[2]} figures, no hole in it`);
    ok(["Research question", "Universe", "Data availability", "Data quality", "Market microstructure profiles", "Strategy methodology", "Execution results", "Queue analysis", "Latency analysis", "Adverse selection", "P&L attribution", "Robustness", "Monte Carlo", "Capacity", "Regime analysis", "Cross-market comparison", "Walk-forward", "Limitations", "Final verdict"].every((x, i) => all[0][i] === x), "its sections in the agreed order");
  }
  // --- one cursor and one price for the whole screen
  await go("micro"); await p.waitForTimeout(250); const r0 = await (await p.$("[data-p=ofi] .over")).boundingBox(), ink = q => p.evaluate(q => { const c = document.querySelector(q), d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i]) n++; return n; }, q), quiet = await ink("[data-p=volLine] .over"); await p.mouse.move(r0.x + r0.width * 0.4, r0.y + 30); await p.waitForTimeout(120); ok(await ink("[data-p=volLine] .over") > quiet + 200 && await S("hover") > 0, "the pointer in one chart shows its moment and the values in all others"); await p.mouse.move(5, 5); await p.waitForTimeout(120); ok(await S("hover") === null, "and lets go");
  await go("depth"); await p.waitForTimeout(250); const hm = await (await p.$("[data-p=heatmap] .over")).boundingBox(); await p.mouse.click(hm.x + hm.width * 0.5, hm.y + hm.height * 0.4); await p.waitForTimeout(100); const lv = await p.evaluate(() => QL.level); await go("book"); await p.waitForTimeout(150); ok(Number.isInteger(lv) && await p.evaluate(() => QL.level) === lv, "a click on the heatmap selects time and price for every screen");
  // --- regimes, attribution drill-down, tape
  await p.evaluate(() => QL.open((QL.D.index.datasets.find(d => d.demo) || QL.D.index.datasets[0]).name)); await p.waitForFunction(() => QL.D.exp && QL.D.market); await go("regimes"); const f0 = await p.evaluate(() => document.querySelector("[data-p=rgFilter] tbody").innerText); await p.click("[data-p=rgFilter] [data-k=vol] [data-v='1']"); await p.waitForTimeout(120); const f1 = await p.evaluate(() => [document.querySelector("[data-p=rgFilter] tbody").innerText, QL.regimeText()]); ok(f1[0] !== f0 && f1[1] === "high volatility" && /Selected/.test(f1[0]) && /Rest/.test(f1[0]), "a regime filter splits the session");
  await go("attribution"); const part = await p.evaluate(() => { const r = QL.D.exp; let a = 0, b = 0; for (let f = 0; f < r.nF; f++) { b++; if (QL.inRegime(r.f_t[f])) a++; } return [a, b, document.querySelector("[data-p=waterfall] .say1").textContent]; }); ok(part[0] < part[1] && part[2].startsWith("Only in: high volatility"), `the attribution follows the filter (${part[0]} of ${part[1]} fills) and says so`); await p.evaluate(() => { QL.regime = {}; QL.D.exp.makersAt = null; });
  await p.evaluate(() => { QL.part = 0; QL.touch("part", "regime"); }); await p.waitForTimeout(100); await p.click("[data-p=drill] tbody tr"); const df = await S("fill"); ok(df >= 0 && /Spread capture/.test(await text("[data-p=drill] header")), "a bar of the waterfall opens its fills, and a fill opens the investigation");
  await go("tape"); await p.click("[data-p=tape] [data-f=ours]"); await p.waitForTimeout(80); const own = await p.evaluate(() => [...document.querySelectorAll("[data-p=tape] tbody tr")].every(r => /OURS/.test(r.textContent))); ok(own, "the tape can show our executions only");
  // --- other sessions of a market, made by the server on request
  if (await p.evaluate(() => !!QL.health)) {
    const d = await p.evaluate(() => { const d = QL.D.index.datasets.find(d => d.days?.length > 2 && /QCOM|CSCO|AMAT/.test(d.name)) || QL.D.index.datasets.find(d => d.days?.length > 2); return d && [d.name, d.days[0], d.days.length]; });
    if (d) {
      await p.evaluate(k => QL.open(k), d[0]); await p.waitForFunction(k => QL.S.meta.name === k && QL.D.exp, d[0]); ok((await p.$$("#session option")).length >= d[2], `${d[0]}: all ${d[2]} sessions in the header`);
      const key = `${d[0]}@${d[1]}`; await p.selectOption("#session", key); await p.waitForFunction(k => QL.S.meta.name === k && QL.D.exp && QL.D.market && !QL.lost, key, { timeout: 60000 }); const x = await p.evaluate(() => [new Date(QL.S.meta.t0 / 1e6).toISOString().slice(0, 10), QL.D.market.n, QL.S.meta.windows]); ok(x[0] === d[1] && x[1] > 100, `another day replays: ${x[0]}, ${x[1]} messages in this window, ${x[2]} windows`);
      await go("overview"); await p.evaluate(() => QL.seek((QL.S.meta.t1 - QL.S.meta.t0) * 0.7)); await p.waitForFunction(() => QL.D.market.covers(QL.S.t), null, { timeout: 30000 }); ok(await p.evaluate(() => QL.D.market.info.k > 0 && QL.D.market.main.best(1) > QL.D.market.main.best(0)), "a jump across the day loads the messages of that time, and the book there is sound");
    }
  }
  ok(!errs.length, "no script errors between the markets " + [...new Set(errs)].slice(0, 4).join(" | ")); await p.context().close();
}

(async () => {
  const b = await chromium.launch(), t = Date.now(), parts = { screens, use, markets, sizes };
  await Promise.all(Object.entries(parts).filter(([k]) => PART === "all" || PART === k).map(([, f]) => f(b)));
  await b.close();
  console.log(`${good} passed, ${bad} failed, ${((Date.now() - t) / 1000).toFixed(1)} s`);
  process.exit(bad ? 1 : 0);
})().catch(e => { console.log("FAIL", e.message.split("\n")[0]); process.exit(1); });
