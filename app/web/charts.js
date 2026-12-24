// Small SVG charts: time series with a shared crosshair, bars, a wind rose and a heatmap. No libraries.
"use strict";

const NS = "http://www.w3.org/2000/svg";

/** Make an element: h("div", {class: "x", onclick: f}, child, "text"). Text is never parsed as HTML. */
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  set(e, attrs);
  add(e, kids);
  return e;
}
function s(tag, attrs, ...kids) {
  const e = document.createElementNS(NS, tag);
  set(e, attrs);
  add(e, kids);
  return e;
}
function set(e, attrs) {
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
}
function add(e, kids) {
  for (const k of kids.flat(Infinity)) if (k !== null && k !== undefined && k !== false) e.append(k);
}

const tip = h("div", { class: "tip", hidden: true });
document.body.append(tip);

function showTip(x, y, title, rows) {
  tip.replaceChildren(h("div", { class: "tip-title" }, title), ...rows.map((r) =>
    h("div", { class: "tip-row" }, r.color && h("i", { style: `background:${r.color}` }), h("b", null, r.value), h("span", null, r.name))));
  tip.hidden = false;
  const w = tip.offsetWidth, ht = tip.offsetHeight;
  tip.style.left = Math.max(8, x + 16 + w > innerWidth - 8 ? x - w - 16 : x + 16) + "px";
  tip.style.top = Math.max(8, Math.min(innerHeight - ht - 8, y - ht / 2)) + "px";
}
function hideTip() { tip.hidden = true; }
addEventListener("scroll", hideTip, { passive: true });

function niceTicks(lo, hi, n) {
  const span = hi - lo || 1, raw = span / n, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((x) => x >= raw * 0.999);
  const out = [];
  for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-6; v += step) out.push(Math.round(v * 1e6) / 1e6);
  return { ticks: out, step };
}

const DAY = 86400;
function midnight(t) { const d = new Date(t * 1000); d.setHours(0, 0, 0, 0); return d.getTime() / 1000; }
const dt = (t, o) => new Date(t * 1000).toLocaleString("en-GB", o);
const hhmm = (t) => dt(t, { hour: "2-digit", minute: "2-digit" });
const dayName = (t) => dt(t, { weekday: "short", day: "numeric", month: "short" });

function timeTicks(a, b, width) {
  const out = [], span = b - a, room = Math.max(2, Math.floor(width / 72));
  if (span <= 3.2 * DAY) {
    const step = [1, 2, 3, 6, 12, 24].find((x) => span / 3600 / x <= room) || 24;
    const d = new Date(a * 1000);
    d.setMinutes(0, 0, 0);
    while (d.getTime() / 1000 <= b) {
      const t = d.getTime() / 1000;
      if (t >= a && d.getHours() % step === 0) out.push([t, d.getHours() === 0 ? dt(t, { weekday: "short", day: "numeric" }) : hhmm(t)]);
      d.setHours(d.getHours() + 1);
    }
  } else if (span <= 100 * DAY) {
    const step = [1, 2, 4, 7, 14, 28].find((x) => span / DAY / x <= room) || 28;
    const d = new Date(midnight(a) * 1000);
    for (let i = 0; d.getTime() / 1000 <= b; i++, d.setDate(d.getDate() + 1)) {
      const t = d.getTime() / 1000;
      if (t >= a && i % step === 0) out.push([t, dt(t, span <= 11 * DAY ? { weekday: "short", day: "numeric" } : { day: "numeric", month: "short" })]);
    }
  } else {
    const step = [1, 2, 3, 6, 12].find((x) => span / (30.4 * DAY) / x <= room) || 12;
    const d = new Date(a * 1000);
    d.setDate(1); d.setHours(0, 0, 0, 0);
    while (d.getTime() / 1000 <= b) {
      const t = d.getTime() / 1000;
      if (t >= a && d.getMonth() % step === 0) out.push([t, dt(t, { month: "short", year: d.getMonth() === 0 || span > 400 * DAY ? "2-digit" : undefined })]);
      d.setMonth(d.getMonth() + 1);
    }
  }
  return out;
}

const groups = {}; // charts that share a crosshair

/** A card holding one chart, with a legend for two or more series and a table of the same numbers.
 *  series: {name, color, type: line|area|bar|band|range|dots, pts: [[t, v]] or [[t, lo, hi]], fmt, step}            */
function timeChart(o) {
  const box = h("div", { class: "plot" });
  const legend = o.series.length > 1 && h("div", { class: "legend" }, o.series.map((x) =>
    h("span", null, h("i", { class: "key " + (x.type || "line"), style: `--c:${x.color}` }), x.name)));
  const tableBox = h("div", { class: "table-box", hidden: true });
  const btn = h("button", { class: "link", type: "button", "aria-expanded": "false", onclick: () => {
    const open = tableBox.hidden;
    if (open && !tableBox.firstChild) tableBox.append(dataTable(o));
    tableBox.hidden = !open; box.hidden = open;
    btn.textContent = open ? "Chart" : "Table";
    btn.setAttribute("aria-expanded", String(open));
  } }, "Table");
  const card = h("figure", { class: "card chart" }, h("figcaption", null, h("div", null, h("h3", null, o.title),
    o.sub && h("p", null, o.sub)), btn), legend, box, tableBox);
  let wide = 0;
  const draw = () => requestAnimationFrame(() => { if (box.clientWidth && box.clientWidth !== wide) { wide = box.clientWidth; box.replaceChildren(drawTime(o, wide)); } });
  new ResizeObserver(draw).observe(box);
  return card;
}

const visible = (o) => o.series.map((x) => ({ ...x, pts: x.pts.filter((p) => p[0] >= o.from - (x.step || 0) && p[0] <= o.to && p[1] !== null && p[1] !== undefined) }));
const stamp = (o, t) => o.daily ? dayName(t) : dt(t, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const show = (x, p, o) => (x.fmt || o.fmt)(p[1]) + (p.length > 2 ? " to " + (x.fmt || o.fmt)(p[2]) : "");

function dataTable(o) {
  const ser = visible(o), times = [...new Set(ser.flatMap((x) => x.pts.map((p) => p[0])))].sort((a, b) => a - b).slice(-1000);
  const maps = ser.map((x) => new Map(x.pts.map((p) => [p[0], p])));
  return h("table", null, h("thead", null, h("tr", null, h("th", null, "Time"), ser.map((x) => h("th", { class: "n" }, x.name)))),
    h("tbody", null, times.map((t) => h("tr", null, h("td", null, stamp(o, t)), maps.map((m, i) =>
      h("td", { class: "n" }, m.has(t) ? show(ser[i], m.get(t), o) : "–"))))));
}

function drawTime(o, W) {
  const H = o.height || 190, L = 44, R = 12, T = 10, B = 24, ser = visible(o);
  let vals = ser.flatMap((x) => x.pts.flatMap((p) => p.slice(1)));
  const svg = s("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, tabindex: 0, role: "img", "aria-label": `${o.title}. Use the arrow keys to read values.` });
  if (!vals.length) {
    svg.append(s("text", { x: W / 2, y: H / 2, "text-anchor": "middle" }, o.empty || "Nothing recorded for this time"));
    return svg;
  }
  let lo = o.min ?? Math.min(...vals), hi = Math.max(...vals);
  if (o.max !== undefined) hi = o.max;
  if (o.least && hi - lo < o.least) { const c = (hi + lo) / 2; if (o.min === undefined) lo = c - o.least / 2; hi = lo + o.least; }
  const { step } = niceTicks(lo, hi, 4);
  if (o.min === undefined) lo = Math.floor(lo / step + 1e-9) * step;
  if (o.max === undefined) hi = Math.ceil(hi / step - 1e-9) * step;
  if (hi === lo) hi = lo + step;
  const X = (t) => L + ((t - o.from) / (o.to - o.from)) * (W - L - R), Y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  for (const [a, b] of o.nights || []) {
    const x1 = Math.max(L, X(a)), x2 = Math.min(W - R, X(b));
    if (x2 > x1) svg.append(s("rect", { x: x1, y: T, width: x2 - x1, height: H - T - B, class: "night" }));
  }
  const ticks = o.ticks || niceTicks(lo, hi, 4).ticks;
  for (const v of ticks) {
    svg.append(s("line", { x1: L, x2: W - R, y1: Y(v), y2: Y(v), class: "grid" }),
      s("text", { x: L - 6, y: Y(v) + 4, "text-anchor": "end" }, o.tick ? o.tick(v) : String(Math.round(v * 100) / 100)));
  }
  for (const [t, label] of timeTicks(o.from, o.to, W - L - R)) {
    const x = X(t);
    if (x > L + 8 && x < W - R - 14) svg.append(s("text", { x, y: H - 7, "text-anchor": "middle" }, label));
    if (x > L) svg.append(s("line", { x1: x, x2: x, y1: H - B, y2: H - B + 4, class: "axis" }));
  }
  const id = "c" + Math.random().toString(36).slice(2);
  svg.append(s("clipPath", { id }, s("rect", { x: L, y: 0, width: W - L - R, height: H })));
  const g = s("g", { "clip-path": `url(#${id})` });
  for (const x of ser) drawSeries(g, x, X, Y, lo, W);
  svg.append(g, s("line", { x1: L, x2: W - R, y1: H - B, y2: H - B, class: "axis" }));
  const now = Date.now() / 1000;
  if (o.now && now > o.from && now < o.to) svg.append(s("line", { x1: X(now), x2: X(now), y1: T, y2: H - B, class: "nowline" }), s("text", { x: X(now) + 4, y: T + 9 }, "now"));

  // Crosshair: snaps to the nearest time any series has.
  const times = [...new Set(ser.flatMap((x) => x.pts.map((p) => p[0])))].filter((t) => t >= o.from && t <= o.to).sort((a, b) => a - b);
  const maps = ser.map((x) => new Map(x.pts.map((p) => [p[0], p])));
  const cross = s("line", { y1: T, y2: H - B, class: "cross", visibility: "hidden" }), dots = s("g"), sel = s("rect", { y: T, height: H - T - B, class: "select", visibility: "hidden" });
  svg.append(sel, cross, dots);
  const nearest = (t) => {
    let a = 0, b = times.length - 1;
    while (b - a > 1) { const m = (a + b) >> 1; if (times[m] < t) a = m; else b = m; }
    return Math.abs(times[a] - t) <= Math.abs(times[b] - t) ? a : b;
  };
  const mid = (x) => ((x.type === "bar" || x.type === "range") ? (x.step || 0) / 2 : 0);
  const mark = (t) => {
    if (t === null || !times.length) { cross.setAttribute("visibility", "hidden"); dots.replaceChildren(); return null; }
    const i = nearest(t), at = times[i], x = X(at + mid(ser[0]));
    cross.setAttribute("x1", x); cross.setAttribute("x2", x); cross.setAttribute("visibility", "visible");
    dots.replaceChildren(...ser.flatMap((q, j) => {
      const p = maps[j].get(at);
      return p && (q.type || "line") === "line" ? [s("circle", { cx: X(at), cy: Y(p[1]), r: 4.5, fill: q.color, class: "ring" })] : [];
    }));
    return i;
  };
  const me = { mark, svg };
  const key = o.group;
  if (key) groups[key] = (groups[key] || []).filter((c) => c.svg.isConnected).concat(me);
  const all = (t) => (key ? groups[key].forEach((c) => c.mark(t)) : mark(t));
  const read = (i, cx, cy) => {
    const at = times[i], rows = ser.flatMap((x, j) => (maps[j].has(at) ? [{ name: x.name, color: x.color, value: show(x, maps[j].get(at), o) }] : []));
    showTip(cx, cy, stamp(o, at), rows);
  };
  const toT = (cx) => o.from + ((cx - svg.getBoundingClientRect().left - L) / (W - L - R)) * (o.to - o.from);
  let cur = null, drag = null;
  svg.addEventListener("pointermove", (e) => {
    if (!times.length) return;
    const t = toT(e.clientX);
    if (drag !== null) {
      const a = X(Math.max(o.from, Math.min(drag, t))), b = X(Math.min(o.to, Math.max(drag, t)));
      sel.setAttribute("x", a); sel.setAttribute("width", b - a); sel.setAttribute("visibility", "visible");
    }
    all(t - mid(ser[0])); cur = nearest(t - mid(ser[0])); read(cur, e.clientX, e.clientY);
  });
  svg.addEventListener("pointerleave", () => { all(null); hideTip(); });
  if (o.onzoom) {
    svg.classList.add("zoomable");
    svg.addEventListener("pointerdown", (e) => { if (e.pointerType === "mouse" && e.button === 0) { drag = toT(e.clientX); svg.setPointerCapture(e.pointerId); } });
    svg.addEventListener("pointerup", (e) => {
      if (drag === null) return;
      const a = Math.min(drag, toT(e.clientX)), b = Math.max(drag, toT(e.clientX));
      drag = null; sel.setAttribute("visibility", "hidden");
      if (b - a > Math.max(3600, (o.to - o.from) * 0.02)) { hideTip(); o.onzoom(Math.max(a, o.from), Math.min(b, o.to)); }
    });
  }
  svg.addEventListener("keydown", (e) => {
    const move = { ArrowLeft: -1, ArrowRight: 1, PageUp: -12, PageDown: 12 }[e.key];
    if (!move || !times.length) return;
    e.preventDefault();
    cur = Math.max(0, Math.min(times.length - 1, (cur ?? times.length - 1) + move));
    all(times[cur]);
    const b = svg.getBoundingClientRect();
    read(cur, b.left + X(times[cur]), b.top + H / 2);
  });
  svg.addEventListener("blur", () => { all(null); hideTip(); });
  return svg;
}

function drawSeries(g, x, X, Y, lo, W) {
  const type = x.type || "line", base = Y(Math.max(lo, 0)), p = x.pts;
  if (type === "bar" || type === "range") {
    const slot = x.step ? X(p[0]?.[0] + x.step) - X(p[0]?.[0]) : W / p.length, w = Math.max(1, Math.min(24, slot - Math.min(2, slot * 0.3)));
    for (const q of p) {
      const cx = X(q[0] + (x.step || 0) / 2), y1 = Y(type === "bar" ? q[1] : q[2]), y2 = type === "bar" ? base : Y(q[1]);
      const ht = Math.max(type === "bar" && q[1] <= 0 ? 0 : 1, y2 - y1), r = Math.min(4, w / 2, ht);
      const l = cx - w / 2, rr = cx + w / 2;
      g.append(s("path", { fill: x.color, d: type === "bar"
        ? `M${l},${y1 + ht}V${y1 + r}Q${l},${y1} ${l + r},${y1}H${rr - r}Q${rr},${y1} ${rr},${y1 + r}V${y1 + ht}Z`
        : `M${l + r},${y1}H${rr - r}Q${rr},${y1} ${rr},${y1 + r}V${y1 + ht - r}Q${rr},${y1 + ht} ${rr - r},${y1 + ht}H${l + r}Q${l},${y1 + ht} ${l},${y1 + ht - r}V${y1 + r}Q${l},${y1} ${l + r},${y1}Z` }));
    }
    return;
  }
  if (type === "dots") {
    for (const q of p) g.append(s("circle", { cx: X(q[0]), cy: Y(q[1]), r: p.length > 150 ? 2 : 3, fill: x.color }));
    return;
  }
  const runs = [];
  let last = null;
  for (const q of p) {
    if (last === null || (x.step && q[0] - last > x.step * 2.6)) runs.push([]);
    runs.at(-1).push(q);
    last = q[0];
  }
  for (const run of runs) {
    const line = run.map((q) => `${X(q[0]).toFixed(1)},${Y(q[1]).toFixed(1)}`);
    if (type === "band") {
      const back = run.map((q) => `${X(q[0]).toFixed(1)},${Y(q[2]).toFixed(1)}`).reverse();
      g.append(s("path", { d: `M${line.join("L")}L${back.join("L")}Z`, fill: x.color, class: "wash", "fill-opacity": x.wash || null }));
      continue;
    }
    if (run.length === 1) { g.append(s("circle", { cx: X(run[0][0]), cy: Y(run[0][1]), r: 2, fill: x.color })); continue; }
    if (type === "area") g.append(s("path", { d: `M${X(run[0][0])},${base}L${line.join("L")}L${X(run.at(-1)[0])},${base}Z`, fill: x.color, class: "wash" }));
    g.append(s("path", { d: "M" + line.join("L"), stroke: x.color, class: "line", "stroke-width": x.width || 2 }));
  }
}

/** A line with no axes, for tiles. */
function spark(pts, color, o = {}) {
  const W = 200, H = 40, p = pts.filter((q) => q[1] !== null && q[1] !== undefined);
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "spark", preserveAspectRatio: "none", "aria-hidden": "true" });
  if (p.length < 2) return svg;
  const v = p.map((q) => q[1]);
  let lo = o.min ?? Math.min(...v), hi = Math.max(...v);
  if (hi - lo < (o.least || 1)) hi = lo + (o.least || 1);
  const a = p[0][0], b = p.at(-1)[0], X = (t) => ((t - a) / (b - a || 1)) * W, Y = (y) => 3 + (1 - (y - lo) / (hi - lo)) * (H - 6);
  if (o.bar) {
    const w = Math.max(1, W / p.length - 1);
    svg.append(...p.filter((q) => q[1] > 0).map((q) => s("rect", { x: X(q[0]) * (1 - w / W), y: Y(q[1]), width: w, height: H - Y(q[1]), fill: color })));
  } else {
    const d = p.map((q) => `${X(q[0]).toFixed(1)},${Y(q[1]).toFixed(1)}`).join("L");
    svg.append(s("path", { d: `M0,${H}L${d}L${W},${H}Z`, fill: color, class: "wash" }), s("path", { d: "M" + d, stroke: color, class: "line", "vector-effect": "non-scaling-stroke" }));
  }
  return svg;
}

/** Horizontal bars with the value at the tip. rows: {name, value, label, strong, note} */
function hbars(rows, color) {
  const max = Math.max(...rows.map((x) => x.value || 0), 1e-9);
  return h("div", { class: "hbars" }, rows.map((x) => h("div", { class: "hbar" + (x.strong ? " strong" : ""), tabindex: 0,
    onpointermove: (e) => showTip(e.clientX, e.clientY, x.name, [{ value: x.label, name: x.note || "", color: x.color || color }]), onpointerleave: hideTip },
    h("span", { class: "name" }, x.name), h("span", { class: "track" }, x.value !== null && h("i", { style: `width:${(x.value / max) * 100}%;background:${x.color || color}` }), h("b", null, x.label)))));
}

/** Wind rose: how often the wind came from each direction, split by strength. */
function windRose(d, names, colors) {
  const R = 118, C = 150, tot = d.counts.map((x) => x.reduce((a, b) => a + b, 0)), max = Math.max(...tot, 1) / d.hours;
  const ring = niceTicks(0, max * 100, 3), top = Math.max(...ring.ticks, max * 100);
  const svg = s("svg", { viewBox: "0 0 300 300", class: "rose", role: "img", "aria-label": `Wind rose. The wind came most often from ${d.main || "no one direction"}.` });
  for (const t of ring.ticks.slice(1)) svg.append(s("circle", { cx: C, cy: C, r: (t / top) * R, class: "ringline" }), s("text", { x: C + 3, y: C - (t / top) * R - 3 }, `${t}%`));
  const pt = (deg, r) => { const a = (deg * Math.PI) / 180; return `${(C + Math.sin(a) * r).toFixed(1)},${(C - Math.cos(a) * r).toFixed(1)}`; };
  const dirs = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];
  d.counts.forEach((row, i) => {
    let r0 = 0;
    const a = i * 22.5 - 9, b = i * 22.5 + 9, g = s("g", { class: "petal", tabindex: 0 });
    row.forEach((n, j) => {
      if (!n) return;
      const r1 = r0 + ((n / d.hours) * 100 / top) * R;
      g.append(s("path", { d: `M${pt(a, r0)}L${pt(a, r1)}A${r1},${r1} 0 0 1 ${pt(b, r1)}L${pt(b, r0)}A${r0},${r0} 0 0 0 ${pt(a, r0)}Z`, fill: colors[j] }));
      r0 = r1;
    });
    const tell = (x, y) => showTip(x, y, `From ${dirs[i]}: ${((tot[i] / d.hours) * 100).toFixed(0)}% of hours`, row.map((n, j) => ({ value: `${n} h`, name: names[j], color: colors[j] })));
    g.addEventListener("pointermove", (e) => tell(e.clientX, e.clientY));
    g.addEventListener("pointerleave", hideTip);
    g.addEventListener("focus", () => { const q = g.getBoundingClientRect(); tell(q.right, q.top); });
    g.addEventListener("blur", hideTip);
    svg.append(g);
  });
  [["N", C, 16], ["E", 290, C + 4], ["S", C, 294], ["W", 10, C + 4]].forEach(([t, x, y]) => svg.append(s("text", { x, y, "text-anchor": "middle", class: "strong" }, t)));
  return svg;
}

/** Days across, hours down, coloured by temperature from blue through grey to red. */
function heatmap(rows, color, fmt) {
  const cw = Math.max(3, Math.min(16, Math.floor(900 / rows.length))), ch = 9, L = 40, T = 4;
  const W = L + rows.length * cw + 4, H = T + 24 * ch + 22, c = h("canvas", { width: W * 2, height: H * 2, style: `width:${W}px;height:${H}px`, role: "img", "aria-label": "Temperature by day and hour" });
  const paint = () => {
    const x = c.getContext("2d"), css = getComputedStyle(document.documentElement);
    x.setTransform(2, 0, 0, 2, 0, 0);
    x.clearRect(0, 0, W, H);
    x.font = "11px system-ui"; x.fillStyle = css.getPropertyValue("--ink2");
    [0, 6, 12, 18].forEach((k) => x.fillText(String(k).padStart(2, "0") + ":00", 2, T + k * ch + 9));
    let month = "", lastX = -99;
    rows.forEach((r, i) => {
      r.v.forEach((v, j) => { if (v !== null) { x.fillStyle = color(v); x.fillRect(L + i * cw, T + j * ch, cw - (cw > 5 ? 1 : 0), ch - 1); } });
      if (r.d.slice(0, 7) !== month) {
        month = r.d.slice(0, 7);
        const px = L + i * cw;
        if (px - lastX > 34) { x.fillStyle = css.getPropertyValue("--ink2"); x.fillText(new Date(r.d + "T12:00").toLocaleString("en-GB", { month: "short" }), px, H - 8); lastX = px; }
      }
    });
  };
  paint();
  c.addEventListener("pointermove", (e) => {
    const b = c.getBoundingClientRect(), i = Math.floor((e.clientX - b.left - L) / cw), j = Math.floor((e.clientY - b.top - T) / ch), v = rows[i]?.v[j];
    if (v === undefined || v === null) return hideTip();
    showTip(e.clientX, e.clientY, `${dayName(new Date(rows[i].d + "T12:00") / 1000)}, ${String(j).padStart(2, "0")}:00`, [{ value: fmt(v), name: "average that hour", color: color(v) }]);
  });
  c.addEventListener("pointerleave", hideTip);
  return h("div", { class: "scroll" }, c);
}
