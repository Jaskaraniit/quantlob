// @ts-check
"use strict";
// The frame around the screens: market browser, screen tabs, header, status line, command palette, keyboard, start-up.

(() => {
  const { S, D, C, num, short, pct, usd, clock, esc, set, touch, on, $, $$, sign, q } = QL;
  const SEC = 1e9, V = QL.views;
  const MARK = { real: ["\u25cf", "real data"], missing: ["\u25cb", "data not installed"], published: ["\u25d0", "statistics only, the market data may not be passed on"], demo: ["\u25c7", "demo"] };
  QL.mark = s => `<i class="mk ${s}" title="${MARK[s][1]}">${MARK[s][0]}</i>`;
  const store = { get(k) { try { return JSON.parse(localStorage.getItem("quantlob." + k) || "null"); } catch { return null; } }, set(k, v) { try { localStorage.setItem("quantlob." + k, JSON.stringify(v)); } catch { /* private window */ } } };

  // -------------------------------------------------------- market browser
  const shut = new Set(store.get("shut") || []);
  let filter = "", treeWas = /** @type {string|null} */ (null);
  /** The study day a market opens with: the newest studied source. @param {any} m */
  const mainOf = QL.mainOf = m => D.index.datasets.find(d => d.market === m.symbol)?.name;
  function tree() {
    if (S.meta?.live) { const h = QL.live.tree(filter); if (h !== treeWas) { treeWas = h; $("#tree").innerHTML = h; } for (const c of $$("#tree canvas")) QL.spark(c, QL.live.mids[c.dataset.key] || [], C.ink2); return; }
    treeWas = null;
    const U = D.index.universe, box = $("#tree"), hit = m => !filter || (m.symbol + " " + m.name + " " + m.group).toLowerCase().includes(filter);
    box.innerHTML = Object.keys(U.venues).map(v => {
      const ms = U.markets.filter(m => m.venue === v && hit(m)); if (!ms.length) return "";
      const open = filter || !shut.has(v), groups = [...new Set(ms.map(m => m.group))], ok = ms.filter(m => m.status !== "missing").length;
      return `<h2 data-v="${v}" role="button" tabindex="0" aria-expanded="${!!open}"><i>${open ? "\u25be" : "\u25b8"}</i>${v}<span>${ok === ms.length ? ms.length : `${ok} of ${ms.length}`}</span></h2>` + (open ? groups.map(g => (groups.length > 1 ? `<h3>${esc(g)}</h3>` : "") + ms.filter(m => m.group === g).map(m => { const k = mainOf(m), w = k && D.watch?.[k + "|mid"]; return `<a class="m ${m.status} ${k ? "" : "nostudy"} ${m.symbol === S.market ? "on" : ""}" href="#${S.route || "overview"}" data-m="${m.symbol}" title="${esc(m.name)}, ${MARK[m.status][1]}">${QL.mark(m.status)}<b>${m.symbol}</b>${m.status === "missing" || !k ? `<em>${m.status === "missing" ? "data not installed" : "not studied yet"}</em>` : `<canvas data-k="${k}"></canvas><em>${w ? num(w[w.length - 1], w[w.length - 1] >= 1e4 ? 1 : 2) : ""}</em>`}</a>`; }).join("")).join("") : "");
    }).join("") + `<div class="key">${D.index.public ? "" : `<span>${QL.mark("real")} real order-level data</span>`}${U.markets.some(m => m.status === "published") ? `<span>${QL.mark("published")} real data, statistics only</span>` : ""}<span>${QL.mark("missing")} data not installed</span><span>${QL.mark("demo")} synthetic, for demonstration</span></div>`;
    for (const c of $$("#tree canvas")) QL.spark(c, D.watch[c.dataset.k + "|mid"], C.ink2);
  }
  /** A small line without axes: the shape of a series, nothing more. @param {any} c @param {any} v @param {string} color @param {number} [now] */
  QL.spark = (c, v, color, now) => {
    const w = c.clientWidth, h = c.clientHeight, r = devicePixelRatio || 1; if (!w || !v) return;
    c.width = w * r; c.height = h * r; const g = c.getContext("2d"); g.scale(r, r);
    let lo = Infinity, hi = -Infinity; for (const x of v) if (isFinite(x)) { if (x < lo) lo = x; if (x > hi) hi = x; }
    const X = i => i / (v.length - 1) * (w - 2) + 1, Y = x => h - 1.5 - (x - lo) / (hi - lo || 1) * (h - 3);
    g.strokeStyle = color; g.lineWidth = 1; g.beginPath(); let pen = false; for (let i = 0; i < v.length; i++) { if (!isFinite(v[i])) { pen = false; continue; } pen ? g.lineTo(X(i), Y(v[i])) : g.moveTo(X(i), Y(v[i])); pen = true; } g.stroke();
    if (now != null && now >= 0 && now < v.length) { g.fillStyle = C.cursor; g.fillRect(X(now) - 0.5, 0, 1, h); }
  };
  QL.openMarket = symbol => { const m = D.index.universe.markets.find(x => x.symbol === symbol), k = m && mainOf(m); if (!m) return; if (!k) { QL.toast(m.status === "missing" ? `${symbol}: data not installed` : `${symbol}: installed, not studied yet`); set({ market: symbol }); QL.go("datacenter"); return; } if (k !== S.meta?.study || S.meta.day) QL.open(k); };

  // --------------------------------------------------------------- screens
  const PAGES = { report: 1, architecture: 1 }, NAV = QL.nav, groupOf = r => QL.place(r)?.group || "COMMAND", titleOf = r => QL.place(r)?.title || V[r]?.[0] || r;
  const lastIn = /** @type {Record<string, string>} */ ({}), lastOf = /** @type {Record<string, string>} */ ({});  // last screen of a group, last variant of an entry
  let pins = /** @type {string[]} */ (store.get("pins") || ["center", "state", "fills", "validation"]).filter(r => QL.place(r)), recent = /** @type {string[]} */ (store.get("recent") || []).filter(r => QL.place(r));
  QL.seen = r => { if (!QL.place(r)) return; recent = [r, ...recent.filter(x => x !== r)].slice(0, 12); store.set("recent", recent); };
  QL.pin = (r = S.route) => { if (!QL.place(r)) return; pins = pins.includes(r) ? pins.filter(x => x !== r) : [...pins, r].slice(-9); store.set("pins", pins); tabs(); QL.toast(pins.includes(r) ? `${titleOf(r)} is pinned: key ${pins.indexOf(r) + 1}` : `${titleOf(r)} is no longer pinned`); };
  /** Two lines: groups with the pinned screens, then the screens of the open group with their variants and the question of the open one. */
  function tabs() {
    const g = groupOf(S.route), at = QL.place(S.route), about = QL.ABOUT[S.route]; lastIn[g] = S.route; if (at) lastOf[at.name] = S.route;
    const go = e => QL.entryRoute(e, lastOf[e[0]]);
    $("#groups").innerHTML = Object.keys(NAV).map(s => { const l = lastIn[s]; return `<a href="#${l && QL.fits(l) ? l : go(NAV[s].find(e => QL.fits(go(e))) || NAV[s][0])}" class="${s === g ? "on" : ""}" data-g="${s}">${s}</a>`; }).join("") +
      `<div id="pins" title="Pinned screens, keys 1 to 9">${pins.map((r, i) => `<a href="#${r}" class="${r === S.route ? "on" : ""}" title="${esc(titleOf(r))}, key ${i + 1}">${QL.place(r).call}</a>`).join("")}<button id="b-pin" class="${pins.includes(S.route) ? "on" : ""}" title="Pin or unpin this screen (key Z)" aria-label="Pin this screen">${pins.includes(S.route) ? "\u2605" : "\u2606"}</button></div><div id="ask"><button title="Command palette"><kbd>/</kbd><span>Go to market, screen, experiment, time</span></button></div>`;
    $("#screens").innerHTML = NAV[g].map(e => { const r = go(e); return `<a href="#${r}" class="${e === at?.entry ? "on" : ""}${QL.fits(r) ? "" : " away"}" title="${esc(QL.ABOUT[r]?.[0] || "")}">${esc(e[0])}<kbd>${e[1]}</kbd></a>`; }).join("") + (about ? `<span class="why" title="Primary metric: ${esc(about[1] || "none")}. Primary picture: ${esc(about[2])}. Source: ${esc(about[5])}.">${esc(about[0])}</span>` : "");
    const vs = at?.variants.filter(([r, t]) => t && QL.fits(r)) || [], box = $("#variants"); box.hidden = vs.length < 2; box.innerHTML = vs.length < 2 ? "" : `<span>${esc(at.name)}</span>` + vs.map(([r, t]) => `<a href="#${r}" class="${r === S.route ? "on" : ""}">${esc(t)}</a>`).join("");
    $("#ask button").onclick = () => palette(true); $("#b-pin").onclick = () => QL.pin(); $("#screens .on")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  /** Where the numbers of a panel come from: shown over the panel, with the way to the whole chain. */
  QL.source = (id, p) => {
    const m = S.meta, c = QL.card(S.exp), about = QL.ABOUT[S.route], old = $("#srcbox"); old?.remove(); if (old?.dataset.id === id) return;
    const e = document.createElement("div"); e.id = "srcbox"; e.dataset.id = id; const note = typeof p.note === "function" ? p.note() : p.note, own = (p.deps || []).some(k => ["exp", "order", "fill", "runs"].includes(k));
    e.innerHTML = `<h4>${esc(p.title)}</h4>${note ? `<p>${esc(note)}</p>` : ""}` + QL.kv([["Made from", about?.[5] || "n/a"], m && !p.free && ["Data", m.live ? `${m.title}, live` : `${c?.dataset || m.study || m.name}, hash ${m.sha || c?.sha || "n/a"}`], own && c && ["Run", c.id], own && c && ["Configuration", c.config_hash], ["Engine", D.index.engine], ["Code", `panel ${id}`]].filter(Boolean)) + `<div class="row"><button data-x="chain">Whole chain</button><button data-x="shut">Close</button></div>`;
    const box = $(`[data-p="${id}"]`).getBoundingClientRect(); e.style.left = Math.max(6, Math.min(innerWidth - 356, box.right - 352)) + "px"; e.style.top = Math.min(innerHeight - 260, box.top + 22) + "px";
    e.onclick = x => { const k = /** @type {any} */ (x.target).dataset.x; if (k) e.remove(); if (k === "chain") QL.go("provenance"); }; document.body.append(e);
  };

  /** Exactly which QUANTLOB this is, and where the project lives. */
  QL.about = e => {
    e?.stopPropagation(); const old = $("#srcbox"); old?.remove(); if (old?.dataset.id === "about") return; const a = D.index.about, l = a.links, site = a.static && l.site;
    const x = document.createElement("div"); x.id = "srcbox"; x.dataset.id = "about"; x.style.left = "8px"; x.style.bottom = "34px";
    x.innerHTML = `<h4>QUANTLOB</h4>` + QL.kv([["Version", a.version], ["Commit", a.commit], ["Build", a.built], ["Data version", a.data], ["Engine version", a.engine]]) + `<p class="fine">Research and simulation. Paper orders only, no real order can be sent.</p><div class="row">${[["GitHub", l.github], ["Documentation", site ? "../docs/index.html" : l.github && l.github + "/tree/main/docs"], ["Research", site ? "../research.html" : l.github && l.github + "/blob/main/docs/results.md"]].filter(z => z[1]).map(([t, h]) => `<a href="${esc(h)}" target="_blank" rel="noopener">${t}</a>`).join("")}<a href="#architecture">Architecture</a></div>`;
    document.body.append(x);
  };

  // ---------------------------------------------------------------- header
  const day = m => m.day || (m.demo ? "synthetic" : m.day_clock && m.t0 < 864e11 ? "2012-06-21" : new Date(m.t0 / 1e6).toISOString().slice(0, 10));
  /** Sessions of the selected market: the locked test day of each study, and the other installed days. */
  function sessions(m) {
    const out = [];
    for (const d of D.index.datasets.filter(x => x.market === m.market)) {
      out.push([d.name, `${day(d)}  locked test${d.source_key === "lobster" ? ", LOBSTER" : ""}`]);
      if (d.statistics) continue;  // the other days are not here
      const role = { [new Date(d.split.train[0] / 1e6).toISOString().slice(0, 10)]: "training", [new Date(d.split.validation[0] / 1e6).toISOString().slice(0, 10)]: "validation" };
      for (const x of [...(d.days || [])].reverse()) if (x !== day(d)) out.push([`${d.name}@${x}`, `${x}  ${role[x] || "roll-forward"}`]);
    }
    return out;
  }
  /** The same header while the market is running: markets and paper accounts take the places of sessions and experiments. */
  function liveHeader(m) {
    const L = QL.live, open = (L.status?.venues || []).flatMap(v => v.configured ? v.markets : []);
    $("#h-sym").textContent = m.market; $("#h-venue").innerHTML = `${esc(m.title || m.venue)}<i>${esc(m.label || "live")}</i>`;
    const fill = (el, list, v) => { const h = list.map(([k, t]) => `<option value="${k}">${esc(t)}</option>`).join(""); if (el.innerHTML !== h) el.innerHTML = h; el.value = v; };
    fill($("#session"), (open.length ? open : [{ key: m.key, symbol: m.symbol }]).map(x => [x.key, `${x.symbol}  ${x.key.split(":")[0]}`]), m.key);
    fill($("#exp"), Object.entries(L.accounts).map(([k, a]) => [k, `${QL.name(k)}, ${a.status === "WATCHING" ? "decides only" : "paper, " + a.status.toLowerCase()}`]), L.account);
    const e = L.about[L.account]; $("#h-strat").textContent = L.account ? QL.name(L.account) : "none"; $("#demo").hidden = true;
    $("#f-fees").innerHTML = e ? `${esc(e.fees)} <i class="tag scenario">MODELED</i>` : "n/a"; put("#f-data", m.level === "L3" ? "FULL ORDER-LEVEL DATA" : m.level ? "PRICE-LEVEL DEPTH, queues ESTIMATED" : "waiting"); put("#f-hash", "n/a"); put("#f-run", e ? `paper account ${L.account}` : "none");
  }
  function header() {
    const m = S.meta; document.body.classList.toggle("islive", !!m?.live); $("#clockname").textContent = m?.live ? "Exchange clock, UTC" : "Simulation clock";
    if (m?.live) return liveHeader(m);
    const e = m && QL.card(S.exp); if (m && !e && m.live_session) { $("#h-sym").textContent = m.market; $("#h-venue").innerHTML = `${esc(m.venue)}<i>${esc(m.label)}</i>`; $("#session").innerHTML = `<option>${m.live_session}</option>`; $("#exp").innerHTML = "<option>no paper account</option>"; $("#h-strat").textContent = "none"; $("#demo").hidden = true; return; }
    if (!m || !e) return;
    if (m.statistics) for (const id of ["#h-clock", "#h-mid", "#h-spread", "#h-inv", "#h-pnl", "#ev", "#f-win"]) put(id, "n/a", "");
    $("#h-sym").textContent = m.market; $("#h-venue").innerHTML = `${esc(m.venue)} \u00b7 ${esc(m.asset)}<i>${esc(m.label)}</i>`;
    const ses = $("#session"), list = sessions(m); if (m.live_session) list.unshift([m.name, `recorded live ${new Date(m.t0 / 1e6).toISOString().slice(0, 16).replace("T", " ")}`]); ses.innerHTML = list.map(([k, t]) => `<option value="${k}">${t}</option>`).join(""); ses.value = m.name;
    const x = $("#exp"); x.innerHTML = Object.entries(m.experiments).map(([f, id]) => `<option value="${id}">${QL.name(f.replace("baseline ", ""))}${f.startsWith("baseline") ? ", baseline" : f === m.primary ? " (chosen)" : ""}</option>`).join(""); x.value = S.exp;
    $("#h-strat").textContent = QL.name(e.strategy) + (e.baseline ? ", baseline" : ""); $("#f-fees").innerHTML = `${esc(QL.feeText(e.config?.fees))} <i class="tag scenario" title="A typical published schedule, not the bill of a venue member">MODELED</i>`;
    $("#demo").hidden = !m.demo && !m.statistics; $("#demo").innerHTML = m.statistics ? "\u25d0 PUBLISHED<br>STATISTICS" : "\u25c7 DEMO DATA<br>SYNTHETIC";
    $$("#tree a.m").forEach(a => a.classList.toggle("on", a.dataset.m === m.market));
    put("#f-data", `${m.demo ? "DEMO" : m.statistics ? "REAL, NOT INCLUDED" : "REAL"}, ${short(m.events || 0)} messages`); put("#f-hash", `data ${m.sha?.slice(0, 8)}  code ${e.engine.slice(0, 8)}  config ${e.config_hash.slice(0, 8)}`); put("#f-run", e.id.includes("~") ? "shown again, not registered" : e.id);
  }
  QL.feeText = f => !f || !Object.keys(f).length ? "none" : f.maker_bps != null ? `${num(f.maker_bps, 0)} / ${num(f.taker_bps ?? 0, 0)} bps` : `${num((f.maker_per_unit || 0) * 100, 2, true)} / ${num((f.taker_per_unit || 0) * 100, 2, true)} c`;
  const put = (id, t, c) => { const e = $(id); if (e.textContent !== t) e.textContent = t; if (c != null && e.className !== c) e.className = c; };
  function ticker() {
    if (!S.meta || !D.session) { if (S.meta?.live) for (const id of ["#h-clock", "#h-mid", "#h-spread", "#h-inv", "#h-pnl", "#ev", "#f-win"]) put(id, "n/a", ""); return; }
    const c = QL.cur(), r = D.exp, pos = r ? r.position(S.t) : 0, net = r ? r.net(S.t, c.mid) : NaN, w = D.market?.info;
    put("#h-clock", clock(S.t, 6)); put("#h-mid", q.px(c.mid, 1)); put("#h-spread", num(c.spread, 1) + " ticks"); put("#h-inv", q.size(pos), sign(pos)); put("#h-pnl", usd(net), sign(net));
    if (S.meta.live) {
      const a = QL.live.accounts[QL.live.account]; if (S.playing && a && a.status !== "WATCHING") { put("#h-inv", q.size(a.position), sign(a.position)); put("#h-pnl", usd(a.net), sign(a.net)); }
      put("#ev", w ? `${num(w.total, 0)} seen` : "waiting"); put("#f-win", `last ${num((w ? w.b - w.a : 0) / 6e10, 0)} min in memory`); put("#f-rate", S.playing ? "following the market" : "held, the market goes on"); QL.drawMini(); return;
    }
    put("#ev", w && w.k != null && D.market.covers(S.t) ? `${num(Math.max(0, w.first + S.k - D.market.ev.lead), 0)} / ${num(w.total, 0)}` : "loading");
    put("#f-win", w ? `${w.k + 1} of ${S.meta.windows}, ${S.meta.window_s / 60} min` : QL.lost ? "not on disk" : "loading");
    put("#f-rate", S.playing ? short(QL.perf.rate) + " messages/s replayed" : QL.perf.seek != null ? `jump ${num(QL.perf.seek, 1)} ms` : "");
    QL.drawMini();
  }

  // --------------------------------------------------------------- palette
  let options = [], at = 0;
  function palette(open) {
    const p = $("#palette"); p.hidden = !open; if (!open) return;
    const i = $("#p-in"); i.value = ""; i.focus(); suggest("");
  }
  /** What the typed text can mean: a market, a screen, both together, a time, a run or an action. */
  function suggest(text) {
    const words = text.toLowerCase().trim().split(/\s+/).filter(Boolean), out = [], U = D.index.universe.markets, screens = Object.values(NAV).flat().flatMap(e => e.slice(2).map(([r], i) => [r, titleOf(r), i ? V[r]?.[4] || e[1] : e[1], groupOf(r), QL.ABOUT[r]?.[0] || "", V[r]?.[0].toLowerCase() || ""]));
    const mk = words.length ? U.filter(m => m.symbol.toLowerCase().startsWith(words[0])) : [], rest = words.slice(1).join(" "), isMarket = mk.length && (mk[0].symbol.toLowerCase() === words[0] || mk.length <= 3);
    const match = (t, s) => !t || s[2].toLowerCase() === t || s[1].toLowerCase().includes(t) || s[0].startsWith(t) || s[5].includes(t) || (t.length > 3 && s[4].toLowerCase().includes(t));
    const rank = t => (a, b) => (b[2].toLowerCase() === t ? 1 : 0) - (a[2].toLowerCase() === t ? 1 : 0);
    if (isMarket && rest) for (const s of screens.filter(s => match(rest, s)).sort(rank(rest)).slice(0, 8)) out.push([s[2], `${mk[0].symbol}, ${s[1]}`, "market and screen", () => { QL.openMarket(mk[0].symbol); QL.go(s[0]); }]);
    for (const m of mk.slice(0, 6)) out.push([MARK[m.status][0], `${m.symbol}  ${m.name}`, `${m.venue}, ${MARK[m.status][1]}`, () => QL.openMarket(m.symbol)]);
    const t = words.length ? QL.parseClock(text) : null; if (t != null) out.push(["TIME", `Go to ${text}`, "replay clock", () => { QL.pause(); QL.seek(t); }]);
    const all = words.join(" ");
    if (!words.length) for (const r of recent.filter(r => r !== S.route).slice(0, 5)) out.push([QL.place(r).call, titleOf(r), "recent", () => QL.go(r)]);
    for (const s of screens.filter(s => match(all, s)).sort(rank(all)).slice(0, words.length ? 10 : 60)) out.push([s[2], s[1], s[4] || s[3].toLowerCase(), () => QL.go(s[0])]);
    if (words.length) for (const e of D.index.experiments.filter(e => !e.void && (e.id + " " + e.dataset + " " + e.strategy + (e.baseline ? " baseline" : "")).toLowerCase().includes(all)).slice(0, 6)) out.push(["RUN", e.id, `${e.dataset}, ${QL.name(e.strategy)}, ${e.role}`, () => QL.openExp(e.id)]);
    for (const [name, f] of [["Play or pause", () => S.playing ? QL.pause() : QL.play()], ["Demo mode", QL.demo], ["Export research report as PDF", () => QL.report("pdf")], ["Reset zoom and selection", () => set({ view: null, region: null, order: -1, fill: -1 })], ["Pin or unpin this screen", () => QL.pin()], ["Live market data", () => QL.live.enter("LIVE")], ["Paper trading, no real orders", () => QL.live.enter("PAPER")], ["Stop all paper strategies", () => QL.live.stop()]]) if (words.length && String(name).toLowerCase().includes(all)) out.push(["DO", name, "action", f]);
    options = out; at = 0; list();
  }
  const list = () => { $("#p-out").innerHTML = options.map((o, i) => `<li data-i="${i}" class="${i === at ? "on" : ""}"><kbd>${esc(o[0])}</kbd><span>${esc(o[1])}</span><small>${esc(o[2])}</small></li>`).join("") || `<li><kbd></kbd><span>Nothing found</span></li>`; $("#p-out .on")?.scrollIntoView({ block: "nearest" }); };
  const choose = i => { const o = options[i]; palette(false); o?.[3](); };

  // -------------------------------------------------------------- keyboard
  const KEYS = [["/", "command palette"], ["Space", "play or pause; live: hold or follow"], ["K", "STOP all paper strategies"], ["T", "live desk"], ["\u2190 \u2192", "one event back or forward"], ["Shift + \u2190 \u2192", "100 events"], ["Alt + \u2190 \u2192", "10 events"], [", .", "previous or next fill"], ["\u2191 \u2193", "previous or next market"], ["+ \u2212", "zoom time"], ["R", "reset zoom and selection"], ["C", "command center"], ["S", "market state"], ["J", "event time line"], ["M", "market view"], ["B", "order book"], ["Q", "queue"], ["W", "order inspector"], ["O", "observatory"], ["L", "latency lab"], ["P", "P&L"], ["X", "strategy matrix"], ["E", "experiments"], ["V", "verdict"], ["Z", "pin this screen"], ["1 to 9", "pinned screens"], ["I", "event inspector"], ["[", "market list"], ["F", "full screen"], ["Esc", "close"]];
  function keys(e) {
    if (e.key === "k" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); return palette(true); }
    if (!$("#palette").hidden) { if (e.key === "Escape") palette(false); else if (e.key === "ArrowDown" || e.key === "ArrowUp") { at = (at + (e.key === "ArrowDown" ? 1 : options.length - 1)) % Math.max(1, options.length); list(); } else if (e.key === "Enter") choose(at); else return; e.preventDefault(); return; }
    if (/INPUT|SELECT|TEXTAREA/.test(e.target.tagName) || e.ctrlKey || e.metaKey) return;
    const k = e.key, low = k.toLowerCase(), n = e.shiftKey ? 100 : e.altKey ? 10 : 1, G = { c: "center", m: "overview", b: "book", q: "queue", w: "fills", l: "latency", p: "pnl", x: "matrix", e: "experiments", v: "verdict", h: "home", t: "live", s: "state", j: "timeline", o: "observatory" };
    if (k === "/") palette(true);
    else if (k === " ") S.playing ? QL.pause() : QL.play();
    else if (k === "ArrowRight") QL.step(n); else if (k === "ArrowLeft") QL.step(-n);
    else if (k === "ArrowUp" || k === "ArrowDown") { const l = D.index.universe.markets.filter(mainOf).map(m => m.symbol), i = l.indexOf(S.market); QL.openMarket(l[(i + (k === "ArrowDown" ? 1 : l.length - 1)) % l.length]); }
    else if (k === ".") QL.jumpFill(1); else if (k === ",") QL.jumpFill(-1);
    else if (k === "+" || k === "=" || k === "-") { const [a, b] = q.view(), f = k === "-" ? 2 : 0.5, w = Math.max(2e6, Math.min(q.len(), (b - a) * f)), s = Math.max(0, Math.min(q.len() - w, S.t - (S.t - a) / (b - a) * w)); set({ view: w >= q.len() ? null : [s, s + w] }); }
    else if (low === "r") set({ view: null, region: null, order: -1, fill: -1 });
    else if (low === "f") document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen?.().catch(() => {});
    else if (low === "k") { if (QL.health?.live) QL.live.stop(); }
    else if (low === "i") QL.inspector($("#inspect").hidden);
    else if (k === "[") side();
    else if (k === "?") $("#keys").hidden = !$("#keys").hidden;
    else if (k === "Escape") { $("#keys").hidden = true; $("#menu").hidden = true; $("#srcbox")?.remove(); const m = $(".p.max"); if (m) { m.classList.remove("max"); document.body.classList.remove("has-max"); QL.redraw(); } else QL.inspector(false); }
    else if (low === "z") QL.pin();
    else if (/^[1-9]$/.test(k)) { if (pins[+k - 1]) QL.go(pins[+k - 1]); }
    else if (G[low]) QL.go(G[low]);
    else return;
    e.preventDefault();
  }
  const side = () => { document.body.classList.toggle("noside"); requestAnimationFrame(QL.redraw); };

  // ------------------------------------------------------------------ demo
  QL.demo = async () => { const d = D.index.datasets.find(x => x.demo) || D.index.datasets[0]; if (S.route !== "overview") { QL.go("overview"); await new Promise(r => setTimeout(r, 30)); } await QL.open(d.name); set({ view: [Math.max(0, S.t - 20 * SEC), S.t + 70 * SEC] }); S.speed = 5; $("#speed").value = "5"; QL.play(); };

  // --------------------------------------------------------------- server
  let missed = 0;
  /** Heartbeat of the local server. A busy server may answer late, so only three misses in a row count as offline. */
  async function health() {
    if (!/^http/.test(location.protocol) || D.index?.about?.static) return;  // plain files: nobody would answer
    const was = !!QL.health;
    try { const r = await fetch("api/health"); if (!r.ok) throw 0; QL.health = await r.json(); missed = 0; put("#f-engine", `online, CPU ${num(QL.health.load / QL.health.cores * 100, 0)}%`, "up"); }
    catch { if (++missed >= 3 || !QL.health) { put("#f-engine", QL.health ? "server lost" : "static build", QL.health ? "dn" : ""); QL.health = null; } }
    if (was !== !!QL.health || S.route === "engine") touch("health");
  }

  // ------------------------------------------------------------------ boot
  async function boot() {
    const t0 = performance.now(), routeOf = () => { const h = location.hash.slice(1); return V[h] || QL.pages[h] ? h : "center"; };
    $("#keys").innerHTML = `<h3>Keyboard</h3><dl>${KEYS.map(([k, t]) => `<div><dt>${esc(k)}</dt><dd>${esc(t)}</dd></div>`).join("")}</dl>`;
    $("#menu").innerHTML = QL.exports.map((x, i) => `<button data-i="${i}">${x[0]}</button>`).join("");
    const [index, watch, rec, about] = await Promise.all([QL.need("index"), QL.need("watch"), QL.need("records"), QL.need("about").catch(() => null)]);
    D.index = Object.assign(index, rec, { about }); D.watch = watch;
    const first = (/[?&]demo\b/.test(location.search) && D.index.datasets.find(d => d.demo)) || D.index.datasets.find(d => !d.demo && !d.statistics) || D.index.datasets.find(d => d.demo) || D.index.datasets[0];
    if (about) { const e = $("#f-version"); e.textContent = `${about.version} ${about.commit}`; e.parentNode.hidden = false; e.parentNode.onclick = QL.about; }
    for (const f of [`doc/${first.study}`, `session/${first.name}`, `exp/${first.experiments[first.primary]}`]) QL.need(f).catch(() => 0);  // on their way while the page is laid out
    put("#f-engine", "static build");
    const beat = health();
    on(["meta", "exp", "live1"], header); on(["live1", "meta"], () => { if (S.meta?.live || treeWas != null) tree(); }); on(["meta"], tabs); $("#clear").onclick = () => QL.live.wipe(); on(["t", "k", "exp", "market", "playing", "meta"], ticker); on(["view", "region"], QL.drawMini); on(["route", "mode"], tabs); on(["playing"], () => { $("#play").textContent = S.meta?.live ? (S.playing ? "Hold" : "Follow") : S.playing ? "Pause" : "Play"; $("#play").classList.toggle("on", S.playing); }); on(["k", "exp", "event"], () => QL.inspector());
    const modes = () => $$("#mode button").forEach(b => b.classList.toggle("on", b.dataset.m === S.mode)); on(["mode"], modes); modes();
    on(["health"], () => { if (V[S.route]?.[2].some(r => r.some(c => c.slice(1).some(x => QL.panels[x[0]].server)))) QL.show(S.route); });  // some panels exist only with the engine behind them
    tree(); $("#tree").onclick = e => { const h = e.target.closest("h2"), a = e.target.closest("a.m"); if (S.meta?.live) { if (a) { e.preventDefault(); document.body.classList.remove("nav-open"); if (a.dataset.live !== QL.live.key) { QL.live.account = ""; QL.live.open(a.dataset.live); } } return; } if (h) { const v = h.dataset.v; shut.has(v) ? shut.delete(v) : shut.add(v); store.set("shut", [...shut]); tree(); } if (a) { e.preventDefault(); document.body.classList.remove("nav-open"); QL.openMarket(a.dataset.m); } };
    $("#tree").onkeydown = e => { if (e.key === "Enter" && e.target.matches("h2")) e.target.click(); };
    $("#find").oninput = e => { filter = e.target.value.toLowerCase().trim(); tree(); }; $("#find").onkeydown = e => { if (e.key === "Enter") { const a = $("#tree a.m"); if (a) { a.click(); e.target.value = ""; filter = ""; tree(); e.target.blur(); } } if (e.key === "Escape") { e.target.value = ""; filter = ""; tree(); e.target.blur(); } };
    $("#b-side").onclick = side; $("#session").onchange = e => { e.target.blur(); if (S.meta?.live) { QL.live.account = ""; QL.live.open(e.target.value); } else QL.open(e.target.value); }; $("#exp").onchange = e => { e.target.blur(); if (S.meta?.live) QL.live.show(e.target.value); else QL.openExp(e.target.value); };
    $("#play").onclick = () => S.playing ? QL.pause() : QL.play(); $("#transport").addEventListener("click", e => { const n = e.target.dataset.step; if (n) QL.step(+n); const f = e.target.dataset.fill; if (f) QL.jumpFill(+f); });
    $("#speed").onchange = e => { S.speed = +e.target.value; e.target.blur(); };
    $("#jump").onkeydown = e => { if (e.key !== "Enter") return; const t = QL.parseClock(e.target.value); if (t == null) QL.toast("Use hh:mm:ss or hh:mm:ss.ffffff"); else { QL.pause(); QL.seek(t); e.target.value = ""; e.target.blur(); } };
    const mini = $("#mini"), scrub = e => { if (S.meta) QL.seek(e.offsetX / mini.clientWidth * q.len()); }; let drag = false;
    mini.onpointerdown = e => { drag = true; mini.setPointerCapture(e.pointerId); QL.pause(); scrub(e); }; mini.onpointermove = e => { if (drag) scrub(e); }; mini.onpointerup = mini.onpointercancel = () => { drag = false; };
    $("#b-export").onclick = e => { e.stopPropagation(); $("#menu").hidden = !$("#menu").hidden; }; $("#menu").onclick = async e => { const i = e.target.dataset.i; $("#menu").hidden = true; if (i != null) { try { await QL.exports[+i][1](); } catch (x) { console.error(x); QL.toast("Export failed: " + x.message); } } };
    document.addEventListener("click", e => { $("#menu").hidden = true; if (!(/** @type {any} */ (e.target)).closest?.("#srcbox, [data-x=src]")) $("#srcbox")?.remove(); }); $("#b-report").onclick = () => QL.go("report"); $("#b-demo").onclick = () => QL.demo(); $("#b-inspect").onclick = () => QL.inspector($("#inspect").hidden); $("#b-keys").onclick = () => { $("#keys").hidden = !$("#keys").hidden; }; $("#b-nav").onclick = () => document.body.classList.toggle("nav-open"); $("#inspect .close").onclick = () => QL.inspector(false);
    $("#palette").onclick = e => { const l = e.target.closest("li[data-i]"); if (l) choose(+l.dataset.i); else if (e.target.id === "palette") palette(false); }; $("#p-in").oninput = e => suggest(e.target.value);
    $("#mode").onclick = e => { const m = e.target.dataset.m; if (m === "LIVE" || m === "PAPER") QL.live.enter(m); else if (m) { set({ mode: m }); QL.go(m === "RESEARCH" ? "question" : "overview"); } };
    document.addEventListener("keydown", keys);
    new ResizeObserver(() => { document.documentElement.style.setProperty("--u", $("#main").clientHeight / 100 + "px"); QL.minimap(); }).observe($("#main"));
    addEventListener("hashchange", () => QL.show(routeOf()));
    S.route = routeOf(); QL.show(S.route);
    await Promise.race([beat, new Promise(r => setTimeout(r, 150))]);
    if (V[S.route]?.[1] === "LIVE" && S.route !== "recordings" && QL.health?.live) { QL.live.back = first.name; if (S.route === "paper") QL.live.mode = "PAPER"; QL.live.enter(QL.live.mode); } else await QL.open(first.name);
    QL.live.start(); setInterval(health, 5000);
    QL.perf.boot = performance.now() - t0; document.body.dataset.ready = "1";
  }
  QL.boot = () => boot().catch(e => { console.error(e); $("#main").innerHTML = `<p class="empty">The terminal could not start: ${esc(e.message)}</p>`; });
})();
