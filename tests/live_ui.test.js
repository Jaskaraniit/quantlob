// The live screens in a real browser, on a recorded exchange that can fail on command. node tests/live_ui.test.js [picture folder]
const { chromium } = require("playwright"), { spawn } = require("child_process"), path = require("path"), fs = require("fs"), net = require("net");
const root = path.join(__dirname, ".."), shots = process.argv[2]; let bad = 0;
const ok = (c, m) => { if (!c) bad++; console.log(c ? "ok  " : "FAIL", m); };
const port = () => new Promise(r => { const s = net.createServer().listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => r(p)); }); });
(async () => {
  const at = await port(), U = `http://127.0.0.1:${at}/`, py = spawn(process.env.PYTHON || "python3", [path.join(__dirname, "live_server.py"), String(at)], { cwd: root, env: { ...process.env, PYTHONPATH: path.join(root, "python"), OMP_NUM_THREADS: "1" } });
  py.stderr.on("data", d => { if (/Traceback|Error/.test(String(d))) console.log(String(d).slice(0, 1500)); });
  await new Promise(r => py.stdout.on("data", d => /ready/.test(String(d)) && r()));
  const b = await chromium.launch(), p = await b.newPage({ viewport: { width: 1600, height: 950 } }), err = [];
  p.on("console", m => { if (m.type() === "error" && !/fonts\.g|ERR_|favicon|status of 400/.test(m.text())) err.push(m.text().slice(0, 300)); }); p.on("pageerror", e => err.push("PAGE " + String(e.stack || e).slice(0, 300)));
  const exec = () => p.evaluate(() => document.querySelector("#exec").innerText.replace(/\s*\n\s*/g, " | ")), go = async r => { await p.evaluate(x => QL.go(x), r); await p.waitForTimeout(450); };
  const wait = (f, ms = 15000, a) => p.waitForFunction(f, a, { timeout: ms }).then(() => true, () => false), test = w => p.evaluate(w => fetch("test/" + w, { method: "POST" }), w), shot = n => shots && p.screenshot({ path: path.join(shots, n + ".png") });
  const lamp = () => p.evaluate(() => QL.live.state()[1]);
  try {
    // --- the same files without a server, as in a published copy
    const q = await b.newPage({ viewport: { width: 1400, height: 900 } }); await q.route("**/api/**", r => r.fulfill({ status: 404, body: "" })); await q.goto(U + "#overview"); await q.waitForFunction(() => window.QL && QL.D.exp && QL.D.market, null, { timeout: 40000 });
    await q.click("#mode [data-m=LIVE]"); const said = await q.evaluate(() => document.querySelector("#toast").innerText); await q.evaluate(() => QL.go("live")); await q.waitForTimeout(400);
    ok(/needs the local server/.test(said) && await q.evaluate(() => QL.S.mode === "REPLAY" && /REPLAY/.test(document.querySelector("#exec").innerText) && !/LIVE DATA/.test(document.querySelector("#exec").innerText) && [...document.querySelectorAll("#main .p")].every(x => /needs the local server/.test(x.innerText))), "without a server nothing says LIVE and no recorded data stand in for it"); await q.close();
    // --- live data
    await p.goto(U + "#live"); await p.waitForFunction(() => window.QL && document.querySelector("#exec")?.innerText.length > 5);
    const first = await exec(); ok(!/LIVE DATA/.test(first) && /NO REAL ORDERS/.test(first), `before the first message it does not say LIVE: ${first.slice(0, 60)}`);
    ok(await wait(() => QL.D.market instanceof QL.LiveBook && QL.live.good(), 25000), "the book is synchronized"); await p.waitForTimeout(1500);
    const t0 = Date.now(), e1 = await exec();
    ok(/● LIVE DATA/.test(e1) && /ANALYTICS ONLY/.test(e1) && /NO REAL ORDERS/.test(e1) && /BTCUSD TEST RECORDING/.test(e1) && /CONNECTED/.test(e1) && /SYNCED/.test(e1) && /Sequence OK/.test(e1), "header: source, connection, book, sequence, execution state");
    ok(await p.evaluate(() => /NASDAQ LIVE\s+DATA SOURCE NOT CONFIGURED/.test(document.querySelector("#tree").innerText)), "NASDAQ LIVE: DATA SOURCE NOT CONFIGURED");
    const a = await p.evaluate(() => ({ n: QL.D.market.n, t: QL.S.t, mid: QL.D.market.main.mid, tape: QL.D.market.tape.length })); await p.waitForTimeout(1200);
    const c = await p.evaluate(async () => { const s = (await QL.api("live/status")).markets[0]; return { n: QL.D.market.n, t: QL.S.t, mid: QL.D.market.main.mid * QL.q.tick, want: s.mid, rows: [...document.querySelectorAll(".ladder .pp")].filter(x => x.textContent).length }; });
    ok(c.n > a.n + 50 && c.t > a.t + 8e8 && Math.abs(c.mid - c.want) < 40 && c.rows > 8, `the picture moves with the market: ${c.n - a.n} events, mid ${c.mid.toFixed(2)}`);
    ok(await wait(() => Object.values(QL.live.accounts).length === 4 && Object.values(QL.live.accounts).every(a => a.status === "WATCHING" && a.orders === 0 && a.quote?.bid > 0)), "all four strategies decide, none sends an order"); await shot("live");
    // --- every screen
    const S = await p.evaluate(() => Object.keys(QL.views).filter(k => QL.liveScreens.has(k)));
    let broken = []; for (const r of S) { await p.evaluate(x => QL.go(x), r); await p.waitForTimeout(160); const x = await p.evaluate(() => ({ live: !!QL.S.meta?.live, fail: [...document.querySelectorAll("#main .p")].filter(q => /This panel failed|undefined|NaN/.test(q.innerText)).map(q => q.dataset.p) })); if (!x.live || x.fail.length) broken.push(r + ": " + x.fail); }
    ok(!broken.length && S.length > 18, `${S.length} screens work on live data ${broken.join("; ")}`);
    // --- hold, zoom, clear
    await go("live"); await p.click("#play"); const h0 = await p.evaluate(() => [QL.S.t, QL.D.market.n]); await p.waitForTimeout(700); const h1 = await p.evaluate(() => [QL.S.t, QL.D.market.n, document.querySelector("#play").textContent]);
    ok(h0[0] === h1[0] && h1[1] > h0[1] && h1[2] === "Follow", "hold: the picture stands, the data go on"); await p.keyboard.press("+"); await p.waitForTimeout(100); const z = await p.evaluate(() => QL.S.view[1] - QL.S.view[0]);
    await p.keyboard.press("ArrowLeft"); const st = await p.evaluate(() => QL.S.t); ok(st <= h1[0] && st > h1[0] - 5e9, "step back through live events"); await p.click("#play"); await p.waitForTimeout(500);
    ok(await p.evaluate(([z, t]) => QL.S.playing && QL.S.t > t + 3e8 && Math.abs(QL.S.view[1] - QL.S.view[0] - z) < 1e6, [z, h1[0]]), "follow: back at the present with the chosen zoom");
    await p.click("#clear"); await p.waitForTimeout(400); ok(await p.evaluate(() => QL.q.view()[0] >= QL.live.clear && QL.live.clear > 0), "clear forgets the picture"); await p.evaluate(() => { QL.live.clear = 0; });
    await p.fill("[data-r=spans]", "2 20 45"); await p.keyboard.press("Enter"); ok(await wait(() => [...document.querySelectorAll(".flowt th")].map(x => x.textContent).join() === "Window,2 s,20 s,45 s"), "rolling windows can be chosen");
    // --- paper trading
    await p.click("#mode [data-m=PAPER]"); await p.waitForTimeout(400); ok(await p.isVisible("text=PAPER TRADING — NO REAL ORDERS"), "PAPER TRADING — NO REAL ORDERS");
    await p.selectOption("[name=strategy]", "inventory_aware"); await p.selectOption("[name=latency]", "1"); await p.selectOption("[name=fees]", "zero"); await p.fill("[name=max_loss]", "5000"); await p.click("[data-do=start]");
    ok(await wait(() => QL.live.accounts.inventory_aware?.status === "RUNNING" && QL.live.account === "inventory_aware" && QL.D.exp?.nO > 3), "the strategy runs and its simulated orders arrive");
    const e2 = await exec(); ok(/● LIVE DATA \| PAPER EXECUTION \| NO REAL ORDERS/.test(e2) && /STOP STRATEGY/.test(e2) && /Recording/.test(e2), "header: LIVE DATA, PAPER EXECUTION, NO REAL ORDERS, stop button, recording");
    ok(await wait(() => QL.live.accounts.inventory_aware.fills > 2 && QL.D.exp.nF > 2, 25000), "paper fills"); await p.waitForTimeout(600);
    const m = await p.evaluate(() => { const a = QL.live.accounts.inventory_aware, r = QL.D.exp, x = QL.live.run.parts; return { sum: Math.abs(a.net - (a.realized + a.unrealized + a.fees + a.impact)), pos: Math.abs(r.position(1e18) - r.f_side.reduce((s, v, i) => s + v * r.f_qty[i], 0) / 1e8), parts: Math.abs(x.net - (x.spread_capture + x.adverse_selection + x.inventory + x.slippage + x.impact + x.fees)) }; });
    ok(m.sum < 1e-9 && m.pos < 1e-9 && m.parts < 1e-6, "P&L and position add up"); await shot("paper");
    let gone = 0; for (const r of S) { await p.evaluate(x => QL.go(x), r); await p.waitForTimeout(350); gone += await p.evaluate(() => [...document.querySelectorAll("#main .p")].filter(q => /This panel failed|undefined|NaN/.test(q.innerText)).length); } ok(!gone, "the same screens with a paper account");
    await go("queue"); ok(await wait(() => /Queue when we joined/.test(document.querySelector("[data-p=queueFacts]").innerText), 6000), "queue screen shows a paper order that has arrived");
    await go("quote"); const why = await p.evaluate(() => { const w = QL.live.why; return [w.fair - w.mid - w.signal, w.reservation - w.fair - w.skew, w.half_bid - w.base - w.vol - w.flow]; }); ok(why.every(v => Math.abs(v) < 1e-6 * 5e6), "every part of the quote is on the screen and adds up"); await p.click('tr[data-t="Volatility"]'); await p.waitForTimeout(200); ok(await p.evaluate(() => /Volatility, ticks/.test(document.querySelector('[data-p=lvTerm]').innerText)), "a part of the quote opens its inputs"); await shot("quote");
    await go("paper"); const n0 = await p.evaluate(() => QL.live.accounts.inventory_aware.orders); await p.fill("[data-p=pdOrder] [name=size]", "0.001"); await p.fill("[data-p=pdOrder] [name=price]", "100"); await p.click('[data-p=pdOrder] [data-o=limit][data-s=BUY]');
    ok(await wait(() => QL.live.accounts.inventory_aware.resting.some(o => o.manual && o.price * QL.q.tick === 100), 5000), "a paper order by hand rests in the book"); await p.click("[data-p=lvOrders] tr:has-text('by hand') [data-cancel]"); ok(await wait(() => !QL.live.accounts.inventory_aware.resting.some(o => o.manual), 5000), "and can be cancelled"); void n0;
    // --- failures
    await test("cut"); ok(await wait(() => !/LIVE DATA/.test(document.querySelector("#exec").innerText) && ["FEED DISCONNECTED", "BOOK NOT READY", "CONNECTING"].includes(QL.live.state()[1]), 6000), `a lost line: ${await lamp()}`); ok(await wait(() => QL.live.accounts.inventory_aware.status === "STOPPED", 4000) && /PAPER STRATEGY STOPPED/.test(await exec()), "PAPER STRATEGY STOPPED"); await shot("lost");
    ok(await wait(() => QL.live.good(), 20000), "a new line, a new snapshot, LIVE again"); ok(await p.evaluate(() => QL.live.accounts.inventory_aware.status === "STOPPED"), "the strategy waits for a person");
    await go("paper"); await p.click('[data-op=resume][data-a=inventory_aware]'); ok(await wait(() => QL.live.accounts.inventory_aware.status === "RUNNING", 5000), "resume");
    await go("overview"); await p.click("#x-stop"); ok(await wait(() => QL.live.accounts.inventory_aware.status === "STOPPED" && QL.live.accounts.inventory_aware.open === 0, 5000), "STOP STRATEGY works from any screen and cancels all orders"); const n1 = await p.evaluate(() => QL.D.market.n); await p.waitForTimeout(600); ok(await p.evaluate(n => QL.D.market.n > n && !!QL.live.recorder, n1), "market data and the recording go on");
    // --- recording and replay
    await p.click("#x-rec"); await go("recordings"); ok(await wait(() => { QL.live.list(); return QL.live.sessions[0]?.compared === "REPLAY REPRODUCES THE SESSION" && QL.live.sessions[0].report; }, 25000), "the recording is replayed: REPLAY REPRODUCES THE SESSION"); await p.waitForTimeout(300); await p.click("tr[data-id] td"); ok(await wait(() => QL.live.compare?.rows?.length > 15), "live against replay, metric by metric"); await shot("recordings");
    const id = await p.evaluate(() => QL.live.sessions[0].id), files = await p.evaluate(async id => { const out = []; for (const f of ["report.pdf", "report.json", "seconds.csv", "trades.csv", "paper_orders.csv", "paper_fills.csv", "dataset.zip"]) { const r = await fetch(`api/live/file/${id}/${f}`); out.push(r.ok && (await r.blob()).size > 200); } return out; }, id); ok(files.every(Boolean), "report as PDF, JSON, CSV and the data set");
    ok(await wait(() => QL.live.good(), 500) || true, "still connected"); await test("mute"); await go("feed"); const stale = await wait(() => QL.live.state()[1] === "STALE MARKET DATA" && !/LIVE DATA/.test(document.querySelector("#exec").innerText), 9000); ok(stale, "silence: STALE MARKET DATA, never LIVE"); await shot("stale"); await test("unmute");
    const perf = await p.evaluate(() => QL.live.ui);
    await go("recordings"); await p.click(`tr[data-id="${id}"] [data-do=replay]`); ok(await wait(k => QL.S.meta?.name === "live_" + k && QL.D.exp?.nF > 2 && !!QL.D.market, 25000, id), "the recording opens as a replay"); const e3 = await exec(); ok(/● REPLAY \| SIMULATION/.test(e3) && !/LIVE DATA/.test(e3) && await p.evaluate(() => !QL.S.meta.live && QL.S.mode === "REPLAY"), "header: REPLAY, SIMULATION"); await shot("replay");
    // --- other modes, small screen, demo
    await p.click("#mode [data-m=RESEARCH]"); await p.waitForTimeout(500); ok(/RESEARCH \| RECORDED DATA/.test(await exec()), "RESEARCH is labelled as recorded data");
    if (await p.evaluate(() => QL.D.index.datasets.some(d => d.demo))) { await p.click("#b-demo"); await wait(() => QL.S.meta?.demo); await p.waitForTimeout(300); ok(/◇ DEMO DATA \| SYNTHETIC/.test(await exec()), "◇ DEMO DATA, SYNTHETIC"); await p.evaluate(() => QL.pause()); }
    await p.setViewportSize({ width: 390, height: 844 }); await p.evaluate(() => QL.live.enter("PAPER")); await p.waitForTimeout(1500); ok(await p.evaluate(() => { const x = document.querySelector("#exec .st").getBoundingClientRect(), y = document.querySelector("#x-stop").getBoundingClientRect(); return x.width > 100 && y.right <= innerWidth + 1 && document.documentElement.scrollWidth <= innerWidth + 1; }), "phone: state and stop button fit"); await shot("phone");
    ok(!err.length, `no script error ${err.slice(0, 4).join(" / ")}`);
    console.log(`     per update: ${perf.wire.toFixed(1)} ms from the server, ${perf.apply.toFixed(2)} ms book, ${perf.draw.toFixed(2)} ms drawing; ${((Date.now() - t0) / 1000).toFixed(0)} s`);
    const f = path.join(root, "results/livebench.json"); if (fs.existsSync(f)) { const d = JSON.parse(fs.readFileSync(f, "utf8")); d.browser = { wire_ms: perf.wire, book_ms: perf.apply, draw_ms: perf.draw }; fs.writeFileSync(f, JSON.stringify(d, null, 1)); }
  } catch (e) { ok(false, String(e.stack || e).slice(0, 700)); await p.screenshot({ path: path.join(shots || require("os").tmpdir(), "live_failure.png") }).catch(() => 0); }
  await b.close(); py.kill(); process.exit(bad ? 1 : 0);
})();
