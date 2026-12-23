"use strict";
// The order book on the first page: size at every price through time, drawn once from left to right. The pointer reads values off it.
(() => {
  const cv = document.getElementById("book"), say = document.getElementById("read"), H = HERO, still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const raw = Uint8Array.from(atob(H.grid), c => c.charCodeAt(0)), n = H.cols * H.rows, BG = [9, 10, 10], BID = [51, 140, 237], ASK = [231, 102, 36], told = say.textContent;
  const map = document.createElement("canvas"); map.width = H.cols; map.height = H.rows;
  { const g = map.getContext("2d"), im = g.createImageData(H.cols, H.rows);
    for (let x = 0; x < H.cols; x++) for (let y = 0; y < H.rows; y++) { const i = x * H.rows + y, a = raw[i], b = raw[n + i], c = a > b ? BID : ASK, f = Math.min(1, Math.max(a, b) / 255 * 1.1), k = ((H.rows - 1 - y) * H.cols + x) * 4; for (let j = 0; j < 3; j++) im.data[k + j] = BG[j] + (c[j] - BG[j]) * f; im.data[k + 3] = 255; }
    g.putImageData(im, 0, 0); }
  let w = 0, h = 0, upto = still ? 1 : 0, at = null;
  const X = f => f * w, Y = p => h - (p - H.p0 + 0.5) / H.rows * h;
  function draw() {
    const r = devicePixelRatio || 1, g = cv.getContext("2d"); w = cv.clientWidth; h = cv.clientHeight; if (!w) return;
    if (cv.width !== Math.round(w * r)) { cv.width = Math.round(w * r); cv.height = Math.round(h * r); }
    g.setTransform(r, 0, 0, r, 0, 0); g.clearRect(0, 0, w, h); g.imageSmoothingEnabled = false;
    const cols = Math.max(1, Math.round(H.cols * upto)); g.drawImage(map, 0, 0, cols, H.rows, 0, 0, w * cols / H.cols, h);
    g.strokeStyle = "#a8a69e"; g.lineWidth = 1; g.beginPath(); const m = H.mid.length; for (let i = 0; i < m * upto; i++) { const x = X((i + 0.5) / m), y = Y(H.mid[i]); i ? g.lineTo(x, y) : g.moveTo(x, y); } g.stroke();
    g.fillStyle = "#fffdf5"; for (const [f, p] of H.fills) if (f <= upto) { g.beginPath(); g.arc(X(f), Y(p), 2.5, 0, 7); g.fill(); }
    if (at) { g.strokeStyle = "#d8b25a"; g.lineWidth = 1; g.beginPath(); g.moveTo(at.x, 0); g.lineTo(at.x, h); g.moveTo(0, at.y); g.lineTo(w, at.y); g.stroke(); }
  }
  cv.addEventListener("pointermove", ev => {
    const b = cv.getBoundingClientRect(), x = ev.clientX - b.left, y = ev.clientY - b.top, c = Math.max(0, Math.min(H.cols - 1, Math.floor(x / w * H.cols))), p = Math.max(0, Math.min(H.rows - 1, Math.floor((h - y) / h * H.rows))), i = c * H.rows + p, a = raw[i], d = raw[n + i], q = Math.max(a, d);
    at = { x, y }; const t = H.t0 + Math.floor(x / w * H.seconds), z = v => String(Math.floor(v)).padStart(2, "0"), size = Math.round((q / 255) ** 2 * H.peak / 100) * 100;
    say.textContent = `${z(t / 3600)}:${z(t / 60 % 60)}:${z(t % 60)}  ${((H.p0 + p) * H.tick).toFixed(2)}  ${q < 6 ? "no size resting" : `${a > d ? "bids" : "asks"}, about ${size.toLocaleString("en-US")}${q > 250 ? " or more" : ""}`}`; draw();
  });
  cv.addEventListener("pointerleave", () => { at = null; say.textContent = told; draw(); });
  new ResizeObserver(draw).observe(cv);
  if (!still) { const t0 = performance.now(), go = t => { upto = Math.min(1, (t - t0) / 1800); draw(); if (upto < 1) requestAnimationFrame(go); }; requestAnimationFrame(go); }
})();
