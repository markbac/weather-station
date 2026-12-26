"use strict";

// ---- units, words and shared bits
const UNITS = { mph: [2.23694, "mph"], kmh: [3.6, "km/h"], ms: [1, "m/s"], kn: [1.94384, "kn"] };
let unit = localStorage.getItem("unit") in UNITS ? localStorage.getItem("unit") : "mph";
const none = (v) => v === null || v === undefined;
const fix = (v, n = 0) => (none(v) ? "–" : (Math.round(v * 10 ** n) / 10 ** n + 0).toFixed(n));
const deg = (v) => (none(v) ? "–" : fix(v) + "°");
const deg1 = (v) => (none(v) ? "–" : fix(v, 1) + "°C");
const mm = (v) => (none(v) ? "–" : fix(v, 1) + " mm");
const spd = (v) => (none(v) ? null : v * UNITS[unit][0]);
const windNum = (v) => (none(v) ? "–" : fix(spd(v), unit === "ms" ? 1 : 0));
const wind = (v) => (none(v) ? "–" : `${windNum(v)} ${UNITS[unit][1]}`);
const wind1 = (v) => fix(v, 1) + " " + UNITS[unit][1]; // already converted
const pct = (v) => (none(v) ? "–" : fix(v) + "%");
const num = (n, u) => (v) => (none(v) ? "–" : fix(v, n) + u);
const DIRS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];
const from = (d) => (none(d) ? "" : DIRS[Math.floor(((d + 11.25) % 360) / 22.5)]);
const words = (t) => t.replace(/\{w:([\d.]+)\}/g, (_, v) => wind(+v));
const C = (n) => `var(--s${n})`;
const col = { temp: C(2), dew: C(3), feels: C(5), rain: C(1), wind: C(3), gust: C(7), pres: C(7), solar: C(4), uv: C(5), rh: C(1), norm: "var(--ink2)", bolt: C(4) };
const MODEL_COL = { ukmo_seamless: C(1), local: C(2), ecmwf_ifs025: C(3), icon_seamless: C(4), gfs_seamless: C(5), meteofrance_seamless: C(6), tempest: C(7) };
const icon = (name, night) => {
  const n = night && name === "clear" ? "moon" : night && name === "partly" ? "partly-night" : name;
  return s("svg", { class: "ic", "aria-hidden": "true" }, s("use", { href: `#i-${n}` }));
};
const ago = (t) => { const m = Math.round((Date.now() / 1000 - t) / 60); return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 2880 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`; };
const dateOf = (d) => new Date(d + "T12:00");
const longDay = (d, year) => dateOf(d).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: year ? "numeric" : undefined });
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;

async function api(path) {
  const r = await fetch("/api/" + path);
  if (!r.ok) throw new Error(`The server answered ${r.status}`);
  return r.json();
}
/** Pull one column (or two) out of a history answer. */
function column(d, ...names) {
  const i = names.map((n) => d.cols.indexOf(n));
  return d.rows.map((r) => [r[0], ...i.map((k) => r[k])]);
}
const windy = (pts) => pts.map((p) => [p[0], ...p.slice(1).map(spd)]);
/** Night-time spans between two times, from the sunrise and sunset of forecast days. */
function nights(days) {
  return days.slice(0, -1).map((d, i) => [d.set, days[i + 1].rise]).concat(days[0]?.rise ? [[days[0].rise - 50000, days[0].rise]] : []);
}
function chips(options, current, pick, ...more) {
  return h("div", { class: "chips" }, options.map(([v, label]) => h("button", { type: "button", "aria-pressed": String(v === current), onclick: () => pick(v) }, label)), more);
}
const tile = (label, value, small, note, side, chart) => h("div", { class: "card tile" }, h("div", { class: "label" }, h("span", null, label), side && h("span", null, side)),
  h("div", { class: "value" }, value, small && h("small", null, " " + small)), note && h("p", null, note), chart);
const section = (title, ...kids) => [h("h2", null, title), ...kids];
const table = (head, rows) => h("div", { class: "scroll" }, h("table", null, h("thead", null, h("tr", null, head.map(([t, n]) => h("th", { class: n && "n" }, t)))), h("tbody", null, rows)));
const cells = (head, vals, cls) => h("tr", { class: cls }, vals.map((v, i) => h("td", { class: head[i][1] && "n" }, none(v) ? "–" : v)));

// ---- Now
const pages = {};
pages.now = async () => {
  const d = await api("now"), n = d.now, t = d.today;
  if (!n) return [h("div", { class: "card" }, h("h2", null, "Waiting for the station"), h("p", null, "The first reading should arrive within a minute."))];
  const next = d.hours[0], night = next && !next.day, sky = n.raining ? { text: "Raining", icon: "rain" } : next ? { text: next.text, icon: next.icon } : { text: "", icon: "cloud" };
  // When the station can judge the sun, trust it over the forecast.
  if (!n.raining && next && n.clear !== null && n.solar > 60) Object.assign(sky, n.clear > 75 ? { text: "Sunny", icon: "clear" } : n.clear > 40 ? { text: "Sunny spells", icon: "partly" } : ["clear", "partly"].includes(sky.icon) ? { text: "Cloudy", icon: "cloud" } : {});
  const day = d.day, c = (...k) => column(day, ...k);
  const rise = n.sun.rise, set = n.sun.set, f = Math.max(0, Math.min(1, (Date.now() / 1000 - rise) / (set - rise)));
  const arc = (k) => [20 + 260 * k, 78 - Math.sin(Math.PI * k) * 62];
  const path = (k) => "M" + Array.from({ length: 41 }, (_, i) => arc((i / 40) * k).map((x) => x.toFixed(1)).join(",")).join("L");
  const len = set - rise, ch = n.sun.change;
  const rainSoon = d.nowcast ? d.nowcast.time.map((x, i) => [x, (d.nowcast.rain[i] || 0) * 4]).filter((p) => p[0] + 900 > Date.now() / 1000) : [];
  const aq = d.air?.european_aqi, aqWord = none(aq) ? "" : aq < 20 ? "Good" : aq < 40 ? "Fair" : aq < 60 ? "Moderate" : aq < 80 ? "Poor" : "Very poor";
  const tags = { warn: "Warning", watch: "Heads up", good: "Good news" };
  return [
    (d.warnings?.items || []).map((w) => h("div", { class: "card warning", role: "alert" }, icon("thunder"), h("div", null, h("h3", null, w.title), h("p", null, w.text),
      w.link && h("a", { href: w.link, rel: "noreferrer" }, "Read it at the Met Office")))),
    h("div", { class: "grid hero" },
      h("section", { class: "card", "aria-label": "Outside now" },
        h("div", { class: "headline" }, icon(sky.icon, night), h("div", null, h("div", { class: "big", id: "live-temp" }, fix(n.temp, 1) + "°"), h("p", null, sky.text))),
        h("div", { class: "facts" },
          [["Feels like", deg1(n.feels)], ["High today", deg1(n.max)], ["Low today", deg1(n.min)], ["Humidity", pct(n.rh)], ["Dew point", deg1(n.dew)],
            ["Forecast high", t ? deg(t.max) : "–"]].map(([a, b]) => h("div", null, h("span", null, a), h("b", null, b))))),
      h("section", { class: "card compass", "aria-label": "Wind now", id: "compass" }, compass()),
      h("section", { class: "card sunarc", "aria-label": "Sun and moon" }, h("h3", null, "Sun and moon"),
        s("svg", { viewBox: "0 0 300 100", role: "img", "aria-label": `Sunrise ${hhmm(rise)}, sunset ${hhmm(set)}` },
          s("path", { d: path(1) }), f > 0 && s("path", { d: path(f), class: "done" }), f > 0 && f < 1 && s("circle", { cx: arc(f)[0], cy: arc(f)[1], r: 8 }),
          s("text", { x: 20, y: 96, "text-anchor": "middle" }, hhmm(rise)), s("text", { x: 280, y: 96, "text-anchor": "middle" }, hhmm(set))),
        h("div", { class: "facts" }, [["Daylight", `${Math.floor(len / 3600)} h ${Math.round((len % 3600) / 60)} min`],
          ["Than yesterday", none(ch) ? "–" : `${Math.abs(ch) >= 60 ? Math.floor(Math.abs(ch) / 60) + " min " : ""}${Math.round(Math.abs(ch) % 60)} s ${ch < 0 ? "less" : "more"}`],
          ["Light from", `${hhmm(n.sun.dawn)} to ${hhmm(n.sun.dusk)}`], ["Moon", n.moon.name], ["Lit", pct(n.moon.lit)], ["Full in", plural(Math.round(n.moon.days_to_full), "day")]]
          .map(([a, b]) => h("div", null, h("span", null, a), h("b", null, b)))))),
    section("What to know", h("div", { class: "card insights" }, d.insights.map((x) => h("article", { class: "insight" }, icon(x.icon), h("div", null,
      h("h3", null, x.tab ? h("a", { href: "#" + x.tab, style: "color:inherit;text-decoration:none" }, words(x.title)) : words(x.title), tags[x.level] && h("span", { class: "tag " + x.level }, tags[x.level])),
      x.text && h("p", null, words(x.text))))))),
    section("Next 24 hours", h("div", { class: "card strip", tabindex: 0, role: "group", "aria-label": "Hour by hour" }, d.hours.slice(0, 24).map((x) => h("div", { class: "hour" + (x.day ? "" : " dark") },
      hhmm(x.ts), h("div", null, icon(x.icon, !x.day)), h("b", null, deg(x.temp)), h("span", { class: (x.rain || 0) >= 0.1 ? "wet" : "" }, (x.rain || 0) >= 0.1 ? fix(x.rain, 1) + " mm" : pct(x.pop)),
      h("span", null, windNum(x.gust) + " " + from(x.dir)))), ), h("p", { class: "small muted", style: "margin-top:6px" }, `Temperature, then rain (or the chance of it), then gusts in ${UNITS[unit][1]}.`)),
    d.rain && h("div", { class: "card", style: "margin-top:14px" }, h("a", { href: "#rain" }, d.rain.text), " · rain radar"),
    rainSoon.some((p) => p[1] > 0) && h("div", { style: "margin-top:14px" }, timeChart({ title: "Rain in the next four hours", sub: "Forecast rate, mm an hour", from: rainSoon[0][0], to: rainSoon.at(-1)[0] + 900, min: 0, least: 1, height: 130, fmt: num(1, " mm/h"),
      series: [{ name: "Rain", color: col.rain, type: "bar", step: 900, pts: rainSoon }] })),
    section("Station readings, last 24 hours", h("div", { class: "grid tiles", style: "margin:0" },
      tile("Temperature", fix(n.temp, 1), "°C", none(n.yesterday) ? "" : `${fix(n.yesterday, 1)}° this time yesterday`, "", spark(c("temp"), col.temp, { least: 3 })),
      tile("Pressure", fix(n.pres), "hPa", `${n.tendency ? n.tendency[0].toUpperCase() + n.tendency.slice(1) : "–"}, ${n.pres3h > 0 ? "+" : ""}${fix(n.pres3h, 1)} in 3 h`, "", spark(c("pres"), col.pres, { least: 4 })),
      tile("Rain today", fix(n.rain_today, 1), "mm", `${mm(n.rain_hour)} in the last hour, ${mm(n.rain_month)} this month`, n.raining ? "Raining" : "", spark(c("rain"), col.rain, { bar: true, min: 0, least: 0.2 })),
      tile("Strongest gust today", windNum(n.gust_today), UNITS[unit][1], n.gust_at ? `Between ${hhmm(n.gust_at)} and ${hhmm(n.gust_at + 3600)}` : "", "", spark(c("gust"), col.gust, { min: 0, least: 2 })),
      tile("Humidity", fix(n.rh), "%", `${fix(n.water, 1)} g of water in each m³ of air`, "", spark(c("rh"), col.rh, { least: 10 })),
      tile("Sunlight", fix(n.solar), "W/m²", `${none(n.clear) ? "" : n.clear + "% of a clear sky. "}${fix(n.solar_today, 2)} kWh/m² today`, "", spark(c("solar"), col.solar, { min: 0, least: 50 })),
      tile("UV index", fix(n.uv, 1), "", `Highest today ${fix(n.uv_today, 1)}`, n.uv >= 8 ? "Very high" : n.uv >= 6 ? "High" : n.uv >= 3 ? "Moderate" : "Low", spark(c("uv"), col.uv, { min: 0, least: 1 })),
      tile("Lightning", fix(n.strikes3h), n.strikes3h === 1 ? "strike in 3 h" : "strikes in 3 h", n.strike ? `Latest about ${fix(n.strike.km)} km away` : "Detected up to 40 km away"),
      d.air && tile("Air quality", fix(aq), "index", `PM2.5 ${fix(d.air.pm2_5)}, ozone ${fix(d.air.ozone)}, NO₂ ${fix(d.air.nitrogen_dioxide)} µg/m³ (modelled for here)`, aqWord), measuredTile(d.measured))),
  ];
};

// ---- Rain
/** Isobars, highs, lows and estimated fronts, every half hour for two days. */
function pressureMap() {
  const box = h("div", { class: "card" }, h("p", { class: "muted" }, "Loading"));
  Promise.all([api("map?f=0"), api("map/anim")]).then(([m, a]) => {
    const frames = a.frames.length ? a.frames : [m], xy = (p) => p.reduce((o, v, i) => o + (i % 2 ? "," : i ? " " : "") + v, "");
    if (m.error && !m.isobars.length) return box.replaceChildren(h("p", { class: "muted" }, m.error));
    const land = m.land.map((r) => { let d = ""; for (let i = 1; i < r.length; i += 2) d += `M${r[i]} ${r[0]}h${r[i + 1] - r[i] + 1}v1H${r[i]}z`; return d; }).join("");
    const wet = ["", "", "var(--s1)", "var(--s1)", "var(--s5)", "var(--s7)"], rain = (m.rain || []).flatMap((r) => { const o = []; for (let i = 1; i < r.length; i += 3) if (r[i + 2] > 1) o.push(s("rect", { x: r[i], y: r[0], width: r[i + 1] - r[i] + 1, height: 1, fill: wet[r[i + 2]], opacity: 0.35 + r[i + 2] / 10 })); return o; });
    const COL = { cold: "#2f7be0", warm: "#e0453f", stat: "#8f5bd0" };
    const front = (f) => {
      const out = [s("polyline", { points: xy(f.pts), fill: "none", stroke: COL[f.t], "stroke-width": 2 })];
      for (let i = 0, run = 10; i + 3 < f.pts.length; i += 2) {
        const [x, y, u, v] = f.pts.slice(i, i + 4), len = Math.hypot(u - x, v - y) || 1, ux = (u - x) / len, uy = (v - y) / len, nx = -uy * f.s, ny = ux * f.s;
        for (; run < len; run += 22) { const cx = x + ux * run, cy = y + uy * run; out.push(f.t === "warm" ? s("path", { d: `M${cx - ux * 4} ${cy - uy * 4}Q${cx - ux * 4 + nx * 7} ${cy - uy * 4 + ny * 7} ${cx + nx * 5} ${cy + ny * 5}T${cx + ux * 4} ${cy + uy * 4}z`, fill: COL[f.t] }) : s("path", { d: `M${cx - ux * 4} ${cy - uy * 4}L${cx + nx * 6} ${cy + ny * 6}L${cx + ux * 4} ${cy + uy * 4}z`, fill: COL[f.t] })); }
        run -= len;
      }
      return out;
    };
    const layer = s("g"), label = h("b"), slide = h("input", { type: "range", min: 0, max: frames.length - 1, value: 0, "aria-label": "Time shown", style: "flex:1" });
    const show = () => {
      const f = frames[+slide.value]; label.textContent = f.label; slide.setAttribute("aria-valuetext", f.label);
      layer.replaceChildren(...(+slide.value ? [] : rain), ...f.isobars.flatMap((b) => { const k = Math.floor(b.pts.length / 4) * 2, x = b.pts[k], y = b.pts[k + 1]; return [s("polyline", { points: xy(b.pts), fill: "none", stroke: "var(--ink2)", "stroke-width": b.p % 20 ? 0.8 : 1.6 }), x > 8 && x < m.w - 8 && y > 6 && y < m.h - 6 && s("text", { x, y: y + 2.5, "text-anchor": "middle", style: "font-size:7px;paint-order:stroke;stroke:var(--card);stroke-width:3px;fill:var(--ink2)" }, String(b.p))].filter(Boolean); }),
        ...f.fronts?.flatMap(front) || [], ...f.centres.map(([k, x, y, p]) => s("text", { x, y, "text-anchor": "middle", style: `font-size:13px;font-weight:700;paint-order:stroke;stroke:var(--card);stroke-width:3px;fill:${k === "H" ? COL.cold : COL.warm}` }, `${k} ${p}`)));
    };
    let timer = null;
    const play = h("button", { type: "button", onclick: () => { if (timer) return stop(); play.textContent = "Pause"; timer = setInterval(() => { if (!box.isConnected) return stop(); slide.value = (+slide.value + 1) % frames.length; show(); }, 250); } }, "Play");
    const stop = () => { clearInterval(timer); timer = null; play.textContent = "Play"; };
    slide.oninput = () => { stop(); show(); };
    box.replaceChildren(s("svg", { viewBox: `0 0 ${m.w} ${m.h}`, role: "img", "aria-label": "Map of air pressure around here", style: "width:100%;display:block;background:var(--soft);border-radius:8px" },
      s("path", { d: land, fill: "var(--edge)" }), m.coast.map((c) => s("polyline", { points: xy(c), fill: "none", stroke: "var(--ink2)", "stroke-width": 0.5, opacity: 0.6 })), layer, m.home && s("circle", { cx: m.home[0], cy: m.home[1], r: 3, fill: "var(--accent)", stroke: "var(--card)" })),
      h("div", { class: "chips", style: "display:flex;align-items:center;gap:12px;margin:10px 0 0" }, play, slide, label),
      h("p", { class: "small muted", style: "margin-top:6px" }, `Lines join places with the same pressure, in hPa: the closer together, the windier. Fronts (blue cold, red warm, purple barely moving) are estimated from the forecast, not drawn by a forecaster. ${m.radarLabel ? `The first picture has the rain radar on it (${m.radarLabel.toLowerCase()}).` : ""}`));
    show();
  }).catch(() => box.replaceChildren(h("p", { class: "muted" }, "The pressure map couldn't be loaded.")));
  return box;
}
pages.rain = async () => {
  const d = await api("rain"), s0 = d.steps, end = d.until || d.at + 14400;
  const bars = (src) => s0.filter((x) => x[2] === src).map((x) => [x[0], x[1]]);
  return [
    h("div", { class: "card headline" }, icon(d.raining || d.start ? "rain" : "partly"), h("div", null, h("h2", { style: "margin:0" }, d.text),
      h("p", { class: "muted" }, d.radar?.speed && d.radar.from ? `The rain on the radar is moving from the ${d.radar.from} at about ${wind(d.radar.speed / 3.6)}.` : "Nothing on the radar is heading this way clearly enough to follow."))),
    s0.length > 0 && h("div", { style: "margin-top:14px" }, timeChart({ title: "Rain in the next four hours", sub: "How heavy it looks: 2 light, 3 moderate, 4 heavy, 5 very heavy. The radar covers the next hour, the forecast the rest", from: s0[0][0], to: end, min: 0, least: 5, height: 150,
      fmt: (v) => ["Dry", "Drizzle", "Light", "Moderate", "Heavy", "Very heavy"][Math.round(v)] ?? "",
      series: [{ name: "From the radar", color: C(1), type: "bar", step: 300, pts: bars("radar") }, { name: "From the forecast", color: C(7), type: "bar", step: 300, pts: bars("forecast") }] })),
    h("iframe", { class: "radar", src: "/radar.html", title: "Rain radar map" }),
    h("p", { class: "small muted", style: "margin-top:6px" }, "Pictures marked as an estimate are the latest radar moved along the way the rain is going. Showers can grow or fade on the way."),
    section("Pressure map", pressureMap()),
  ];
};

let live = null;
function compass() {
  const w = live?.wind, pt = (d, r) => { const a = (d * Math.PI) / 180; return [110 + Math.sin(a) * r, 110 - Math.cos(a) * r]; };
  return [
    s("svg", { viewBox: "0 0 220 220", role: "img", "aria-label": w ? `Wind ${wind(w.speed)} from the ${w.from}` : "No wind reading" },
      s("circle", { cx: 110, cy: 110, r: 84, class: "dial" }),
      [["N", 110, 16], ["E", 211, 114], ["S", 110, 215], ["W", 9, 114]].map(([x, a, b]) => s("text", { x: a, y: b, "text-anchor": "middle" }, x)),
      (live?.trail || []).filter((x) => x[1] > 0.1).map((x) => { const [a, b] = pt(x[2], 84); return s("circle", { cx: a, cy: b, r: 3, class: "trail" }); }),
      w && w.speed > 0 && s("path", { d: "M110 40l-9-22 9 5 9-5z", class: "needle", style: `transform:rotate(${w.dir}deg)` }),
      s("text", { x: 110, y: 118, "text-anchor": "middle", class: "speed" }, w ? fix(spd(w.speed), 1) : "–"),
      s("text", { x: 110, y: 138, "text-anchor": "middle" }, UNITS[unit][1])),
    h("h3", null, !w ? "No wind reading" : w.speed ? `${w.force[1]} from the ${w.from}` : "Calm"),
    h("p", { class: "small muted" }, "Dots show where it has come from in the last 10 minutes"),
  ];
}
async function pollLive() {
  const st = document.getElementById("status");
  try {
    live = await api("live");
    const late = !live.ts || live.now - live.ts > 600;
    st.textContent = late ? (live.ts ? "Last heard " + ago(live.ts) : "Waiting for the station") : "Live";
    st.className = late ? "late" : "";
    document.getElementById("compass")?.replaceChildren(...compass());
    const t = document.getElementById("live-temp");
    if (t && !none(live.temp)) t.textContent = fix(live.temp, 1) + "°";
  } catch { st.textContent = "Can't reach the server"; st.className = "late"; }
}

// ---- Forecast
let fView = 2;
pages.forecast = async () => {
  const d = await api("forecast");
  if (!d.days.length) return [h("div", { class: "card" }, "The first forecast hasn't arrived yet.")];
  const lo = Math.min(...d.days.map((x) => Math.min(x.min, x.ens?.min?.[0] ?? 99))), hi = Math.max(...d.days.map((x) => Math.max(x.max, x.ens?.max?.[2] ?? -99))), X = (v) => ((v - lo) / (hi - lo)) * 100;
  const list = h("div", { class: "card days" });
  const body = h("div");
  const pick = (v) => { fView = v; draw(); };
  const draw = () => {
    list.replaceChildren(h("div", { class: "day head" }, ["Day", "", "", "Low to high", "Rain", "Gusts", "Certainty"].map((x) => h("span", null, x))), ...d.days.map((x, i) => {
      const e = x.ens;
      return h("button", { type: "button", class: "day", "aria-pressed": String(fView === x.d), onclick: () => pick(fView === x.d ? 2 : x.d) },
        h("span", null, h("b", null, i === 0 ? "Today" : dateOf(x.d).toLocaleDateString("en-GB", { weekday: "short" })), h("small", null, longDay(x.d))), icon(x.icon), h("span", { class: "words" }, x.text),
        h("span", { class: "span" }, h("span", { class: "lo" }, deg(x.min)), h("span", { class: "rail", title: none(x.normal_max) ? null : `Normal high ${deg(x.normal_max)}` },
          e?.max && h("u", { style: `left:${X(Math.min(x.max, e.max[0]))}%;width:${X(Math.max(x.max, e.max[2])) - X(Math.min(x.max, e.max[0]))}%` }),
          h("i", { style: `left:${X(x.min)}%;width:${Math.max(1, X(x.max) - X(x.min))}%` }), !none(x.normal_max) && x.normal_max >= lo && x.normal_max <= hi && h("em", { style: `left:${X(x.normal_max)}%` })), h("span", { class: "hi" }, deg(x.max))),
        h("span", null, x.rain >= 0.1 ? mm(x.rain) : "Dry", h("small", null, `${fix(x.pop)}% chance`)), h("span", { class: "gusts" }, wind(x.gust), h("small", null, "from " + from(x.dir))),
        h("span", { class: "surety" }, x.sure ? x.sure[0].toUpperCase() + x.sure.slice(1) : "–", h("small", null, none(x.spread) ? "" : `±${fix(x.spread / 2, 1)}°`)));
    }));
    const day0 = midnight(Date.now() / 1000), one = d.days.find((x) => x.d === fView);
    const a = one ? midnight(dateOf(one.d) / 1000) : day0, b = one ? midnight(a + 30 * 3600) : midnight(a + (fView + 0.2) * DAY);
    const hs = d.hours.filter((x) => x.ts >= a && x.ts <= b), p = (k, f = (v) => v) => hs.map((x) => [x.ts, f(x[k])]);
    const base = { from: a, to: b, nights: nights(d.days), now: true, group: "f" + Math.random() }, seen = d.seen;
    const models = Object.entries(d.names).filter(([m]) => hs.some((x) => m in x.models));
    const air = d.air && d.air.time.some((t) => t >= a && t <= b) && d.air, pollen = air && [["grass_pollen", "Grass", 6], ["birch_pollen", "Birch", 4], ["alder_pollen", "Alder", 2], ["mugwort_pollen", "Mugwort", 7]].filter(([k]) => air[k].some((v) => v > 1));
    const airPts = (k) => air.time.map((t, i) => [t, air[k][i]]);
    body.replaceChildren(
      chips([[2, "2 days"], [5, "5 days"], [10, "10 days"], [14, "14 days"]].concat(one ? [[one.d, dateOf(one.d).toLocaleDateString("en-GB", { weekday: "long" })]] : []), fView, pick, h("span", { class: "small muted" }, "or choose a day above")),
      h("div", { class: "grid two" },
        timeChart({ ...base, title: "Temperature", sub: d.corrected ? `Corrected with your station's past and live readings${d.nudge ? `. It reads ${fix(Math.abs(d.nudge), 1)}° ${d.nudge > 0 ? "above" : "below"} the forecast now` : ""}` : "Not corrected yet: needs a week of station history", fmt: deg1, least: 6, height: 220, series: [
          { name: "Forecast", color: col.temp, step: 3600, pts: p("temp") }, { name: "Feels like", color: col.feels, step: 3600, pts: p("feels") },
          ...(a === day0 ? [{ name: "Your station", color: C(1), step: 4000, pts: column(seen, "temp") }] : [])] }),
        timeChart({ ...base, title: "Temperature by forecaster", sub: "Before correction. Where they spread out, the forecast is less certain", fmt: deg1, least: 6, height: 220, series: [
          ...models.map(([m, name]) => ({ name, color: MODEL_COL[m], step: 3600, width: 1.5, pts: hs.map((x) => [x.ts, x.models[m]]) }))] }),
        timeChart({ ...base, title: "Rain", sub: "mm each hour", fmt: mm, min: 0, least: 1, series: [{ name: "Rain", color: col.rain, type: "bar", step: 3600, pts: p("rain") }] }),
        timeChart({ ...base, title: "Chance of rain", fmt: pct, min: 0, max: 100, ticks: [0, 25, 50, 75, 100], tick: pct, series: [{ name: "Chance", color: col.rain, type: "area", step: 3600, pts: p("pop") }] }),
        timeChart({ ...base, title: "Wind", sub: `${UNITS[unit][1]}, in the open${d.wind_ratio ? `. Your station usually sees about ${fix(d.wind_ratio.wind * 100)}% of it` : ""}`, fmt: wind1, min: 0, least: 10, series: [
          { name: "Average", color: col.wind, step: 3600, pts: p("wind", spd) }, { name: "Gusts", color: col.gust, step: 3600, pts: p("gust", spd) }] }),
        timeChart({ ...base, title: "Cloud cover", fmt: pct, min: 0, max: 100, ticks: [0, 25, 50, 75, 100], tick: pct, series: [{ name: "Cloud", color: col.dew, type: "area", step: 3600, pts: p("cloud") }] }),
        timeChart({ ...base, title: "Sunlight", sub: "W/m² on level ground", fmt: num(0, " W/m²"), min: 0, least: 100, series: [{ name: "Sunlight", color: col.solar, type: "area", step: 3600, pts: p("solar") }] }),
        timeChart({ ...base, title: "Pressure", sub: "hPa at sea level", fmt: num(0, " hPa"), least: 10, series: [{ name: "Pressure", color: col.pres, step: 3600, pts: p("pres") }] }),
        air && timeChart({ ...base, title: "Air quality", sub: "European index: under 40 is fair or better, over 60 is poor", fmt: num(0, ""), min: 0, least: 60, series: [{ name: "Index", color: C(6), step: 3600, pts: airPts("european_aqi") }] }),
        pollen?.length > 0 && timeChart({ ...base, title: "Pollen", sub: "Grains per m³", fmt: num(0, ""), min: 0, least: 10, series: pollen.map(([k, name, c]) => ({ name, color: C(c), step: 3600, pts: airPts(k) })) })));
  };
  draw();
  const days = d.activities[0]?.days || [], head = [["", 0], ...days.map((x, i) => [i === 0 ? "Today" : dateOf(x.d).toLocaleDateString("en-GB", { weekday: "short", day: "numeric" }), 0])];
  return [section("Next 14 days", list, h("p", { class: "small muted", style: "margin-top:6px" }, d.source === "bright-sky" && "Open-Meteo isn't answering, so this is the backup forecast from Bright Sky. ", "Only two of the five models reach past a week, so treat later days as a rough guide. The thin line shows where 80% of ECMWF's 51 alternative forecasts put the high. The upright mark is the normal high for the date.")),
    section("Best times", h("div", { class: "card" }, table(head, d.activities.map((x) => h("tr", { class: "when" }, h("td", null, h("b", null, x.name), h("div", { class: "small muted" }, `${x.hours} hours`)),
      x.days.map((y) => h("td", null, h("span", { class: "tag " + y.rating }, y.rating[0].toUpperCase() + y.rating.slice(1)), y.score > 0 && h("div", { class: "small muted" }, `${hhmm(y.from)} to ${hhmm(y.to)}`)))))))),
    section("Hour by hour", body)];
};

// ---- History
let hRange = { days: 1, end: null }, hAir = "index";
const AIR_VIEWS = {
  index: ["Index", "European index, the lower the better: under 40 is fair or better, over 60 is poor", [["european_aqi", "Index", 6]]],
  pollutants: ["Pollutants", "µg/m³", [["pm2_5", "PM2.5", 2], ["pm10", "PM10", 4], ["nitrogen_dioxide", "Nitrogen dioxide", 7], ["ozone", "Ozone", 1]]],
  gases: ["Other gases and dust", "µg/m³", [["sulphur_dioxide", "Sulphur dioxide", 4], ["ammonia", "Ammonia", 6], ["nitrogen_monoxide", "Nitrogen monoxide", 7], ["dust", "Desert dust", 2]]],
  co: ["Carbon monoxide", "µg/m³. Under 4,000 over a day is within the World Health Organization's guideline", [["carbon_monoxide", "Carbon monoxide", 5]]],
  pollen: ["Pollen", "Grains per m³", [["grass_pollen", "Grass", 6], ["birch_pollen", "Birch", 4], ["alder_pollen", "Alder", 2], ["mugwort_pollen", "Mugwort", 7], ["ragweed_pollen", "Ragweed", 5], ["olive_pollen", "Olive", 3]]],
};
/** Air quality and pollen for the chosen range. */
function airHistory(d, base, started) {
  const box = h("div");
  const draw = () => {
    const [title, sub, keys] = AIR_VIEWS[hAir];
    box.replaceChildren(chips(Object.entries(AIR_VIEWS).map(([k, v]) => [k, v[0]]), hAir, (k) => { hAir = k; draw(); }),
      timeChart({ ...base, group: "air", daily: d.daily, title: hAir === "index" ? "Air quality" : title, sub: sub + (d.daily ? ". Highest each day" : ""), fmt: num(0, ""), min: 0, least: hAir === "index" ? 60 : 10, height: 220,
        series: keys.map(([k, name, c]) => ({ name, color: C(c), step: d.daily ? DAY : 3600, pts: d.time.map((t, i) => [t, d.values[k][i]]) })) }));
  };
  draw();
  return section("Air quality and pollen", box, h("p", { class: "small muted", style: "margin-top:6px" }, `Modelled for your area, not measured by your station. `, h("a", { href: "#compare" }, "Compare it with real monitors nearby"), `.${started(d.first)}`));
}
/** Weather warnings seen in the chosen range. */
function warningHistory(d, started) {
  const when = (t) => dt(t, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
  return section("Weather warnings", h("div", { class: "card" }, d.items.length ? d.items.map((w) => h("details", { class: "warned " + w.level },
    h("summary", null, h("b", null, w.title), h("div", { class: "small muted" }, `Seen from ${when(w.first)} to ${when(w.last)}`)), h("p", null, w.text || "No more details were given."),
    w.link && h("p", null, h("a", { href: w.link, rel: "noreferrer" }, "Met Office")))) : h("p", { class: "muted" }, "None were seen in this range.")),
  h("p", { class: "small muted", style: "margin-top:6px" }, `From the Met Office, for your region.${started(d.since)}`));
}
pages.history = async () => {
  const now = Math.floor(Date.now() / 1000), to = hRange.end ? Math.min(hRange.end, now) : now, want = hRange.from ?? (hRange.days ? to - hRange.days * DAY : 0);
  const range = `?from=${Math.max(0, Math.floor(want))}&to=${Math.ceil(to)}`, optional = (p) => api(p).catch(() => null);
  const [d, air, warned] = await Promise.all([api("history" + range), optional("air" + range), optional("warnings" + range)]);
  const iso = (t) => new Date(t * 1000).toLocaleDateString("en-CA");
  const go = (r) => { hRange = r; render(); }, a = Math.max(want, d.first || want), daily = d.step === DAY, c = (...k) => column(d, ...k);
  const base = { from: a, to, group: "h", daily, onzoom: (x, y) => go({ from: Math.floor(x), end: Math.ceil(y) }) }, st = d.step, since = d.detail ? longDay(iso(d.detail), true) : "today";
  const v = (k) => c(k).map((x) => x[1]).filter((x) => !none(x)), sum = (x) => x.reduce((p, q) => p + q, 0), avg = (x) => (x.length ? sum(x) / x.length : null);
  const span = to - a;
  const f1 = h("input", { type: "date", value: iso(a), max: iso(now), min: iso(d.first || a), "aria-label": "From" }), f2 = h("input", { type: "date", value: iso(to), max: iso(now), min: iso(d.first || a), "aria-label": "To" });
  const custom = () => { const x = new Date(f1.value + "T00:00") / 1000, y = new Date(f2.value + "T00:00") / 1000; if (x && y && y >= x) go({ from: x, end: midnight(y + 30 * 3600) }); };
  f1.onchange = f2.onchange = custom;
  const started = (t) => (none(t) ? " Nothing has been collected yet." : t > a + DAY ? ` Collected since ${longDay(iso(t), true)}.` : "");
  let run = 0;
  const gathered = c("rain").map(([t, x]) => [t, (run += x || 0)]);
  return [
    chips([[1, "24 hours"], [3, "3 days"], [7, "7 days"], [30, "30 days"], [90, "90 days"], [365, "Year"], [0, "All"]], hRange.from || hRange.end ? null : hRange.days, (x) => go({ days: x, end: null }),
      h("button", { type: "button", "aria-label": "Earlier", onclick: () => go({ from: Math.floor(a - span), end: Math.floor(a) }), disabled: a <= d.first }, "‹"),
      h("button", { type: "button", "aria-label": "Later", onclick: () => go(to + span >= now ? { days: null, from: Math.floor(now - span), end: null } : { from: Math.floor(to), end: Math.floor(to + span) }), disabled: to >= now - 60 }, "›"),
      f1, h("span", { class: "muted" }, "to"), f2, h("span", { class: "gap" }), h("a", { href: `/api/export.csv?from=${Math.floor(a)}&to=${Math.ceil(to)}`, download: "weather.csv" }, "Download CSV")),
    h("div", { class: "grid tiles", style: "margin:0 0 14px" },
      tile("Average temperature", fix(avg(v("temp")), 1), "°C", `Between ${deg1(v("tmin").length ? Math.min(...v("tmin")) : null)} and ${deg1(v("tmax").length ? Math.max(...v("tmax")) : null)}`),
      tile("Rain", fix(sum(v("rain")), 1), "mm"), tile("Strongest gust", windNum(v("gust").length ? Math.max(...v("gust")) : null), UNITS[unit][1], `Average wind ${wind(avg(v("wind")))}`),
      tile("Average humidity", fix(avg(v("rh"))), "%"), tile("Lightning strikes", String(sum(v("strikes"))))),
    h("p", { class: "small muted", style: "margin:0 0 10px" }, `${{ 300: "Five-minute", 900: "Fifteen-minute", 3600: "Hourly", 86400: "Daily" }[st]} readings. Drag across a chart to zoom in. Minute-by-minute records start on ${since}; anything older is hourly.`),
    h("div", { class: "grid two" },
      timeChart({ ...base, title: "Temperature", fmt: deg1, least: 3, height: 220, series: [...(st >= 3600 ? [{ name: "Lowest to highest", color: col.temp, type: "band", step: st, pts: c("tmin", "tmax") }] : []), { name: "Average", color: col.temp, step: st, pts: c("temp") }] }),
      !daily && timeChart({ ...base, title: "Feels like and dew point", fmt: deg1, least: 3, height: 220, series: [{ name: "Feels like", color: col.feels, step: st, pts: c("feels") }, { name: "Dew point", color: col.dew, step: st, pts: c("dew") }] }),
      timeChart({ ...base, title: "Rain", sub: `mm ${daily ? "a day" : st === 3600 ? "an hour" : `every ${st / 60} minutes`}`, fmt: num(2, " mm"), min: 0, least: daily ? 2 : 0.5, series: [{ name: "Rain", color: col.rain, type: "bar", step: st, pts: c("rain") }] }),
      timeChart({ ...base, title: "Rain, running total", sub: "mm since the start of this range", fmt: mm, min: 0, least: 1, series: [{ name: "Total", color: col.rain, type: "area", step: st * 1e6, pts: gathered }] }),
      timeChart({ ...base, title: "Wind", sub: UNITS[unit][1], fmt: wind1, min: 0, least: 4, series: [{ name: "Average", color: col.wind, step: st, pts: windy(c("wind")) }, { name: "Gusts", color: col.gust, step: st, pts: windy(c("gust")) }] }),
      !daily && timeChart({ ...base, title: "Wind direction", empty: `Direction has been recorded since ${since}`, fmt: (x) => `${from(x)} (${fix(x)}°)`, min: 0, max: 360, ticks: [0, 90, 180, 270, 360], tick: (x) => from(x % 360), series: [{ name: "From", color: col.wind, type: "dots", step: st, pts: c("dir") }] }),
      timeChart({ ...base, title: "Pressure", sub: "hPa at sea level", fmt: num(1, " hPa"), least: 4, series: [{ name: "Pressure", color: col.pres, step: st, pts: c("pres") }] }),
      timeChart({ ...base, title: "Humidity", fmt: pct, max: 100, least: 20, series: [{ name: "Humidity", color: col.rh, step: st, pts: c("rh") }] }),
      timeChart({ ...base, title: "Sunlight", sub: daily ? "Average over 24 hours, W/m²" : "W/m²", fmt: num(0, " W/m²"), min: 0, least: 50, series: [{ name: "Sunlight", color: col.solar, type: "area", step: st, pts: c("solar") }] }),
      timeChart({ ...base, title: "UV index", sub: "Highest in each period", fmt: num(1, ""), min: 0, least: 2, series: [{ name: "UV", color: col.uv, type: "area", step: st, pts: c("uv") }] }),
      sum(v("strikes")) > 0 && timeChart({ ...base, title: "Lightning", sub: "Strikes detected within about 40 km", fmt: num(0, ""), min: 0, least: 3, series: [{ name: "Strikes", color: col.bolt, type: "bar", step: st, pts: c("strikes") }] })),
    air ? airHistory(air, base, started) : section("Air quality and pollen", h("p", { class: "muted" }, "This couldn't be loaded.")),
    warned ? warningHistory(warned, started) : section("Weather warnings", h("p", { class: "muted" }, "This couldn't be loaded.")),
  ];
};

// ---- Analysis
let aDays = 0;
function tempColor(v) {
  // Blue, grey, red around 10 °C; one step for every 3 degrees.
  const dark = document.documentElement.hasAttribute("data-dark"), k = Math.max(-5, Math.min(5, Math.round((v - 10) / 3)));
  const cool = dark ? ["#2c4a6e", "#2a5f9e", "#2d78c8", "#519ced", "#9dc8f7"] : ["#cce3fd", "#9dc8f7", "#6aabf1", "#2370cd", "#0e3d7e"];
  const warm = dark ? ["#63393a", "#8c3f40", "#b84a4b", "#eb6263", "#f7b0b0"] : ["#fbd9d9", "#f5acac", "#ec7475", "#cf3233", "#8a1718"];
  return k === 0 ? (dark ? "#383838" : "#e4e4e4") : k < 0 ? cool[-k - 1] : warm[k - 1];
}
pages.analysis = async () => {
  const d = await api("analysis?days=" + aDays), t = d.totals, T = (x) => midnight(dateOf(x) / 1000);
  if (!d.days.length) return [h("div", { class: "card" }, "There isn't any history to analyse yet.")];
  const base = { from: T(d.days[0].d), to: T(d.days.at(-1).d) + DAY, group: "a", daily: true }, norm = d.days.map((x, i) => [T(x.d) + DAY / 2, d.normals[i]]).filter((x) => x[1]);
  const diff = d.days.flatMap((x, i) => (d.normals[i] && x.full ? [(x.max + x.min) / 2 - (d.normals[i].lo + d.normals[i].hi) / 2] : [])), anom = diff.length ? diff.reduce((a, b) => a + b, 0) / diff.length : null;
  const val = (r) => ({ temp: deg1, delta: deg1, rain: mm, wind, "kWh/m²": num(1, " kWh/m²"), hPa: num(0, " hPa"), strikes: num(0, "") }[r.unit] || num(1, ""))(r.value);
  const mh = [["Month", 0], ["Days", 1], ["Average high", 1], ["Average low", 1], ["Against normal", 1], ["Hottest", 1], ["Coldest", 1], ["Rain", 1], ["Of normal", 1], ["Wet days", 1], ["Frosts", 1], ["Top gust", 1], ["Degree days", 1]];
  const ph = d.profile, hourName = (x) => String(x).padStart(2, "0") + ":00", sp = d.spells;
  const day0 = midnight(Date.now() / 1000), prof = (k) => ph.map((x) => [day0 + x.h * 3600, x[k]]);
  const pbase = { from: day0, to: day0 + 23 * 3600, group: "p" };
  const bins = [1, 2, 4, 6].map(windNum), names = [`under ${bins[0]}`, `${bins[0]} to ${bins[1]}`, `${bins[1]} to ${bins[2]}`, `${bins[2]} to ${bins[3]}`, `over ${bins[3]}`].map((x) => `${x} ${UNITS[unit][1]}`), qs = [1, 2, 3, 4, 5].map((i) => `var(--q${i})`);
  const run = (x) => (x ? `${plural(x.n, "day")}` : "–"), dates = (x) => (x ? (x.n > 1 ? `${longDay(x.from)} to ${longDay(x.to)}` : longDay(x.from)) : "");
  return [
    chips([[30, "30 days"], [90, "90 days"], [365, "Year"], [0, "All"]], aDays, (x) => { aDays = x; render(); }, h("span", { class: "small muted" }, `${longDay(d.days[0].d, true)} to ${longDay(d.days.at(-1).d, true)}. ${t.missing > 1 ? `${t.missing} days are missing or incomplete.` : ""}`)),
    h("div", { class: "grid tiles", style: "margin:0 0 14px" },
      tile("Average temperature", fix(t.mean, 1), "°C", none(anom) ? "" : Math.abs(anom) < 0.05 ? "The same as the 1991 to 2020 normal" : `${fix(Math.abs(anom), 1)}° ${anom >= 0 ? "above" : "below"} the 1991 to 2020 normal`),
      tile("Total rain", fix(t.rain), "mm", `${t.wet} wet days out of ${t.rain_days}, ${t.wet_hours} wet hours`),
      tile("Longest dry spell", run(sp.dry), "", dates(sp.dry)), tile("Longest wet spell", run(sp.wet), "", dates(sp.wet)),
      tile("Frosts", fix(t.frost), "", "Nights when the air fell below 0°C"), tile("Heating need", fix(t.hdd), "degree days", "How far each day's average was below 15.5°C, added up"),
      tile("Sunlight", fix(t.solar), "kWh/m²", "What fell on each level square metre")),
    timeChart({ ...base, title: "Each day against normal", sub: d.overlap >= 30 ? `Normal is 1991 to 2020 from ERA5, moved by ${fix(d.offset.max, 1)}° (highs) and ${fix(d.offset.min, 1)}° (lows) to match your station over ${d.overlap} shared days` : "Normal is 1991 to 2020 from ERA5", fmt: deg1, least: 10, height: 260, series: [
      { name: "Usual range (8 days in 10)", color: col.norm, type: "band", pts: norm.map(([x, n]) => [x, n.p10, n.p90]) },
      { name: "Low to high", color: col.temp, type: "range", step: DAY, pts: d.days.filter((x) => x.full).map((x) => [T(x.d), x.min, x.max]) },
      { name: "Normal high", color: C(7), width: 1.5, pts: norm.map(([x, n]) => [x, n.hi]) }, { name: "Normal low", color: C(1), width: 1.5, pts: norm.map(([x, n]) => [x, n.lo]) }] }),
    h("div", { class: "grid two", style: "margin-top:14px" },
      timeChart({ ...base, title: "Rain each day", sub: "mm", fmt: mm, min: 0, least: 5, series: [{ name: "Rain", color: col.rain, type: "bar", step: DAY, pts: d.days.map((x) => [T(x.d), x.rain]) }] }),
      timeChart({ ...base, title: "Sunlight each day", sub: "kWh/m²", fmt: num(2, " kWh/m²"), min: 0, least: 1, series: [{ name: "Sunlight", color: col.solar, type: "bar", step: DAY, pts: d.days.map((x) => [T(x.d), x.solar]) }] })),
    section("Month by month", h("div", { class: "card" }, table(mh, d.months.toReversed().map((m) => {
      const da = none(m.max_normal) ? null : (m.max + m.min - m.max_normal - m.min_normal) / 2;
      return cells(mh, [new Date(m.m + "-15").toLocaleDateString("en-GB", { month: "long", year: "numeric" }), `${m.days} of ${m.length}`, deg1(m.max), deg1(m.min), none(da) ? null : `${da >= 0 ? "+" : "−"}${fix(Math.abs(da), 1)}°`, deg1(m.hi), deg1(m.lo), mm(m.rain),
        m.rain_expected ? pct((100 * m.rain) / m.rain_expected) : null, m.wet, m.frost, wind(m.gust), fix(m.hdd)]);
    })), h("p", { class: "small muted", style: "margin-top:8px" }, "Comparisons only count the days the station recorded. ", d.rain_measured ? `Your gauge measured ${d.rain_measured[0]} mm where ERA5 estimates ${d.rain_measured[1]} mm for the same days, so normal rain is scaled by ${d.rain_factor}. That means "of normal" compares like with like, not what actually fell against open-country averages.` : ""))),
    h("div", { class: "grid two", style: "margin-top:28px" },
      h("section", { class: "card tall" }, h("h3", null, "Records"), table([["", 0], ["", 1], ["", 1]], d.records.map((r) => h("tr", null, h("td", null, r.name), h("td", { class: "n" }, h("b", null, val(r))), h("td", { class: "n muted" }, longDay(r.d, true)))))),
      h("section", { class: "card" }, h("h3", null, "Where the wind comes from"), d.rose.hours >= 24 ? [h("p", { class: "small muted" }, `${d.rose.hours} hours recorded${d.rose.main ? `, most often from the ${d.rose.main}` : ""}. Calm ${pct((100 * d.rose.calm) / d.rose.hours)} of the time.`),
        windRose(d.rose, names, qs), h("div", { class: "legend", style: "justify-content:center" }, names.map((n, i) => h("span", null, h("i", { class: "key bar", style: `--c:${qs[i]}` }), n)))]
        : h("p", { class: "muted" }, `This needs a day of wind directions, and has ${plural(d.rose.hours, "hour")} so far. Home Assistant doesn't keep direction in its long-term history, so it only counts from when this page was set up.`))),
    section("A typical day", h("div", { class: "grid two" },
      timeChart({ ...pbase, title: "Temperature by hour", sub: "Average, and where 8 hours in 10 fell", fmt: deg1, least: 5, series: [{ name: "8 in 10", color: col.temp, type: "band", pts: ph.map((x) => [day0 + x.h * 3600, x.p10, x.p90]) }, { name: "Average", color: col.temp, pts: prof("temp") }] }),
      timeChart({ ...pbase, title: "When it rains", sub: "Share of hours with at least 0.1 mm", fmt: pct, min: 0, least: 10, series: [{ name: "Wet", color: col.rain, type: "area", pts: prof("wet") }] }),
      timeChart({ ...pbase, title: "Wind by hour", sub: `Average, ${UNITS[unit][1]}`, fmt: wind1, min: 0, least: 2, series: [{ name: "Wind", color: col.wind, pts: windy(prof("wind")) }] }),
      h("figure", { class: "card" }, h("h3", null, "Does falling pressure mean rain here?"), h("p", { class: "small muted" }, "How often at least 0.5 mm fell in the next 12 hours, by what pressure had done over the last three"),
        h("div", { style: "margin-top:10px" }, hbars(d.pressure_rain.map((x) => ({ name: x.name, value: x.wet, label: none(x.wet) ? "Too few" : pct(x.wet), note: `rain followed, ${x.hours} hours` })), col.rain))))),
    section("Every hour", h("div", { class: "card" }, h("p", { class: "small muted" }, "Average temperature: days run across, hours run down"), heatmap(d.heat, tempColor, deg1),
      h("div", { class: "legend" }, [-5, 1, 4, 7, 10, 13, 16, 19, 25].map((x, i, l) => h("span", null, h("i", { class: "key bar", style: `--c:${tempColor(x)}` }), i === 0 ? "−4° or less" : i === l.length - 1 ? "24° or more" : `${x}°`))))),
  ];
};

// ---- Accuracy
let lead = 1;
pages.accuracy = async () => {
  const d = await api("accuracy");
  if (!d.models.length) return [h("div", { class: "card" }, h("h3", null, "Nothing to score yet"), h("p", null, "Forecasts are compared with your station once there are two days of both."))];
  const b = d.blend, best = b && Object.entries(b.raw).sort((x, y) => x[1] - y[1])[0], rows = d.models.filter((x) => x.lead === lead).sort((x, y) => x.mae - y.mae);
  const head = [["Forecaster", 0], ["Typical error", 1], ["Runs", 1], ["Within 2°", 1], ["Wet or dry right", 1], ["Rain missed", 1], ["False alarms", 1], ["Rain forecast", 1], ["Hours", 1]], rainy = Math.max(...rows.map((x) => x.rain_right || 0));
  const corr = Object.entries(d.corrections), day0 = midnight(Date.now() / 1000), wk = d.weekly.map((x) => [midnight(dateOf(x.week) / 1000), x]), measured = rows.find((x) => !none(x.rain_total_obs));
  const ml = Object.keys(d.names).filter((m) => wk.some((x) => m in x[1]));
  return [
    h("div", { class: "grid tiles", style: "margin:0 0 14px" },
      b && tile("Local forecast, a day ahead", `±${fix(b.mae, 1)}`, "°C", `Typical error over ${fix(b.hours / 24)} days`),
      b && best && tile(`${d.names[best[0]]}, the best on its own`, `±${fix(best[1], 1)}`, "°C", `The local forecast is ${fix(100 * (1 - b.mae / best[1]))}% closer`),
      b && tile("Within 2°", fix(b.within2), "%", "Of hours, local forecast a day ahead"),
      d.wind && tile("Wind at your station", fix(100 * d.wind.wind), "%", `Of what the ${d.wind.model} forecasts for open ground`)),
    h("p", { class: "muted", style: "max-width:80ch;margin:0 0 14px" }, (b?.near?.[3] ? `The next few hours also start from your station's live reading, which cuts the error three hours ahead from ${fix(b.near[3][0], 2)}° to ${fix(b.near[3][1], 2)}°. ` : "") + "The local forecast takes every model, removes the error each one usually makes at that hour here, and gives the more accurate ones more say. Its score replays each past day using only what was known beforehand."),
    chips([[1, "1 day ahead"], [2, "2 days"], [3, "3 days"], [5, "5 days"]], lead, (x) => { lead = x; render(); }),
    h("div", { class: "grid two" },
      h("figure", { class: "card" }, h("h3", null, "Typical temperature error"), h("p", { class: "small muted" }, "Average miss in °C against your station. Shorter is better"), h("div", { style: "margin-top:10px" },
        hbars([...(lead === 1 && b ? [{ name: "Local forecast", value: b.mae, label: `${fix(b.mae, 2)}°`, strong: true, color: col.temp, note: `${b.hours} hours` }] : []), ...rows.map((x) => ({ name: x.name, value: x.mae, label: `${fix(x.mae, 2)}°`, note: `${x.hours} hours` }))], C(1))),
        lead !== 1 && h("p", { class: "small muted" }, "The local forecast is only scored a day ahead.")),
      h("figure", { class: "card" }, h("h3", null, "Wet or dry, called correctly"), h("p", { class: "small muted" }, "Share of days, counting 1 mm or more as wet. Longer is better"), h("div", { style: "margin-top:10px" },
        hbars(rows.filter((x) => !none(x.rain_right)).sort((x, y) => y.rain_right - x.rain_right).map((x) => ({ name: x.name, value: x.rain_right, label: pct(x.rain_right), note: `${x.rain_days} days` })), C(1))))),
    h("div", { class: "card", style: "margin-top:14px" }, table(head, rows.map((x) => cells(head, [x.name, `${fix(x.mae, 2)}°`, Math.abs(x.bias) < 0.05 ? "true" : `${fix(Math.abs(x.bias), 1)}° ${x.bias > 0 ? "warm" : "cold"}`, pct(x.within2), none(x.rain_right) ? null : pct(x.rain_right) + (x.rain_right === rainy ? " (best)" : ""), none(x.rain_miss) ? null : plural(x.rain_miss, "day"), none(x.rain_false) ? null : plural(x.rain_false, "day"), none(x.rain_total_fc) ? null : fix(x.rain_total_fc) + " mm", x.hours]))),
      measured && h("p", { class: "small muted", style: "margin-top:8px" }, `Your station measured ${fix(measured.rain_total_obs)} mm over those days.`)),
    wk.length > 1 && h("div", { style: "margin-top:14px" }, timeChart({ title: "Accuracy week by week", sub: "Typical error in °C, a day ahead. Lower is better", from: wk[0][0], to: wk.at(-1)[0] + DAY, daily: true, fmt: num(2, "°"), min: 0, height: 240, series: [
      { name: "Local forecast", color: MODEL_COL.local, width: 3, pts: wk.map(([t, x]) => [t, x.local]) }, ...ml.map((m) => ({ name: d.names[m], color: MODEL_COL[m], width: 1.5, pts: wk.map(([t, x]) => [t, x[m]]) }))] })),
    corr.length > 0 && h("div", { style: "margin-top:14px" }, timeChart({ title: "What each forecaster gets wrong here", sub: "Usual error by hour over the last 30 days. Above zero means it forecasts too warm", from: day0, to: day0 + 23 * 3600, fmt: (v) => `${v > 0 ? "+" : ""}${fix(v, 2)}°`, height: 240, series:
      corr.map(([m, x]) => ({ name: `${d.names[m]} (${fix(x.weight * 100)}% of the say)`, color: MODEL_COL[m], width: 1.5, pts: x.bias.map((v, i) => [day0 + i * 3600, v]) })) })),
  ];
};

// ---- Compare
/** The nearest real air quality readings, for the Now page. */
function measuredTile(m) {
  const names = { pm2_5: "PM2.5", pm10: "PM10", nitrogen_dioxide: "NO₂", ozone: "Ozone" }, has = Object.entries(names).filter(([k]) => m?.[k]);
  if (!has.length) return null;
  const [k, name] = has[0], at = m[k];
  return tile("Measured air quality", fix(at.value), `µg/m³ ${name}`, `${has.slice(1).map(([x, n]) => `${n} ${fix(m[x].value)}`).join(", ")}. Nearest monitor: ${at.site}, ${at.km} km away`, hhmm(at.at + 3600));
}
let cDays = 30, cAir = "pm2_5";
pages.compare = async () => {
  const d = await api("compare?days=" + cDays), site = Object.fromEntries(d.sites.map((s) => [s.id, s]));
  const pick = chips([[7, "7 days"], [30, "30 days"], [90, "90 days"], [180, "180 days"]], cDays, (x) => { cDays = x; render(); });
  if (!d.sites.length) return [pick, h("div", { class: "card" }, h("h3", null, "Nothing to compare with yet"), h("p", null, "Nearby airports, rain gauges and air monitors are looked up when this starts. Rain gauges are only covered in England, and air monitors in the UK."))];
  const step = d.daily ? DAY : 3600, base = { from: d.from, to: Date.now() / 1000, group: "c", daily: d.daily }, p = (s, i) => s.map((x) => [x[0], x[i]]);
  const main = site[d.main], ahead = d.forecast && `${d.forecast}, a day ahead`, off = (v, unit, n = 1) => (none(v) ? null : Math.abs(v) < 0.5 / 10 ** n ? "the same" : `${fix(Math.abs(v), n)}${unit} ${v > 0 ? "higher" : "lower"}`);
  const W = Object.fromEntries(d.weather.map((x) => [x.key, x])), speed = (k, v) => (none(v) ? null : k === "wind" ? spd(v) : v), unitOf = (x) => (x.key === "wind" ? " " + UNITS[unit][1] : x.key === "temp" ? "°" : x.key === "rh" ? "%" : " hPa");
  const chart = (k, title, sub, fmt, more = {}) => { const w = k === "wind" ? windy(W[k].series) : W[k].series; return timeChart({ ...base, title, sub, fmt, height: 240, ...more, series: [
    { name: "Your station", color: C(2), width: 2.5, step, pts: p(w, 1) }, main && { name: main.name, color: C(7), width: 1.5, step, pts: p(w, 2) },
    W[k].forecast && { name: ahead, color: C(1), width: 1.5, step, pts: p(w, 3) }].filter(Boolean) }); };
  const wh = [["Your station against", 0], ["What", 0], ["Yours", 1], ["Theirs", 1], ["Yours is usually", 1], ["Typical gap", 1], ["Hours", 1]];
  const row = (x, who, s) => { const u = unitOf(x), n = x.key === "rh" ? 0 : 1; return cells(wh, [who, x.name, fix(speed(x.key, s.mine), n) + u, fix(speed(x.key, s.theirs), n) + u, off(speed(x.key, s.bias), u, n), fix(speed(x.key, s.mae), n) + u, s.hours.toLocaleString("en-GB")]); };
  const places = d.sites.filter((s) => s.kind === "weather"), rain = d.rain, share = rain.sites.map((s) => s.theirs > 5 ? (100 * s.mine) / s.theirs : null).filter((x) => !none(x)).sort((a, b) => a - b), mid = share[Math.floor(share.length / 2)];
  const sums = []; const run = [];
  for (const r of rain.series) { r.slice(1).forEach((v, i) => (run[i] = (run[i] || 0) + (v || 0))); sums.push([r[0], ...run]); }
  const rh = [["Gauge", 0], ["Distance", 1], ["Yours", 1], ["Theirs", 1], ["Yours caught", 1], ["Hours", 1]], ah = [["Pollutant", 0], ["Monitor", 0], ["Latest", 1], ["Average measured", 1], ["Average modelled", 1], ["Typical gap", 1], ["Hours", 1]];
  const NAME = { pm2_5: "PM2.5", pm10: "PM10", nitrogen_dioxide: "Nitrogen dioxide", ozone: "Ozone", nitrogen_monoxide: "Nitrogen monoxide", sulphur_dioxide: "Sulphur dioxide", carbon_monoxide: "Carbon monoxide" };
  const airs = d.air.length ? d.air.find((x) => x.key === cAir) || d.air[0] : null, ug = (v) => (none(v) ? null : fix(v, 1));
  const tf = W.temp.forecast, tm = main && W.temp.sites.find((s) => s.id === main.id);
  return [pick,
    h("div", { class: "grid tiles", style: "margin:0 0 14px" },
      tf && tile("Forecast against your station", `±${fix(tf.mae, 1)}`, "°C", `${ahead}. It runs ${Math.abs(tf.bias) < 0.05 ? "true" : `${fix(Math.abs(tf.bias), 1)}° ${tf.bias > 0 ? "cold" : "warm"}`}`),
      tm && tile(`Your station against ${main.name}`, `±${fix(tm.mae, 1)}`, "°C", `Yours is usually ${off(tm.bias, "°")}. ${main.km} km away`),
      !none(mid) && tile("Rain your gauge caught", fix(mid), "%", "Of what the official gauges nearby measured in the same hours", mid < 70 ? "Low" : mid > 130 ? "High" : "Fair"),
      airs && tile(`${NAME[airs.key]} measured`, fix(airs.now, 1), "µg/m³", `${site[airs.site].name}, ${site[airs.site].km} km away`, hhmm(airs.at + 3600))),
    chart("temp", "Temperature", `Your station, the forecast made the day before, and a real reading elsewhere${main?.elevation != null ? ", moved to your height above the sea" : ""}`, deg1, { least: 5 }),
    h("div", { class: "grid two", style: "margin-top:14px" },
      sums.length > 0 && timeChart({ ...base, title: "Rain, running total", sub: "mm, counting only the hours that all of them have", fmt: mm, min: 0, least: 5, height: 240, series: [
        { name: "Your station", color: C(2), width: 2.5, step, pts: p(sums, 1) }, ahead && { name: ahead, color: C(1), width: 1.5, step, pts: p(sums, 2) },
        ...rain.columns.map((id, i) => ({ name: site[id].name, color: C([7, 4, 5][i]), width: 1.5, step, pts: p(sums, i + 3) }))].filter(Boolean) }),
      chart("wind", "Wind", `Average, ${UNITS[unit][1]}. Airports are open ground at 10 m, so they are windier than a garden`, wind1, { min: 0, least: 4 }),
      chart("pres", "Pressure", "hPa at sea level", num(1, " hPa"), { least: 4 }), chart("rh", "Humidity", "", pct, { max: 100, least: 20 })),
    rain.sites.length > 0 && section("Rain gauges", h("div", { class: "card" }, table(rh, rain.sites.map((s) => cells(rh, [site[s.id].name, `${site[s.id].km} km`, mm(s.mine), mm(s.theirs), s.theirs > 5 ? pct((100 * s.mine) / s.theirs) : null, s.hours.toLocaleString("en-GB")]))),
      h("p", { class: "small muted", style: "margin-top:8px" }, "Showers can miss one place and soak another, so look at a month or more. If yours stays well below all of them, it is sheltered or its rain sensor reads low."))),
    section("Weather, in figures", h("div", { class: "card" }, table(wh, d.weather.flatMap((x) => [...(x.forecast ? [row(x, ahead, x.forecast)] : []), ...x.sites.map((s) => row(x, `${site[s.id].name}, ${site[s.id].km} km`, s))])),
      places.some((s) => !s.round) && h("p", { class: "small muted", style: "margin-top:8px" }, `${places.filter((s) => !s.round).map((s) => s.name).join(" and ")} close at night, so those rows are mostly daytime.`))),
    airs && section("Air quality, measured against modelled", chips(d.air.map((x) => [x.key, NAME[x.key]]), airs.key, (k) => { cAir = k; render(); }),
      timeChart({ ...base, title: NAME[airs.key], sub: `µg/m³ at ${site[airs.site].name}, ${site[airs.site].km} km away, against the model for here`, fmt: num(1, " µg/m³"), min: 0, least: 10, height: 240, series: [{ name: "Measured", color: C(7), width: 2, step, pts: p(airs.series, 1) }, { name: "Modelled", color: C(1), width: 1.5, step, pts: p(airs.series, 2) }] }),
      h("div", { class: "card", style: "margin-top:14px" }, table(ah, d.air.map((x) => cells(ah, [NAME[x.key], site[x.site].name, ug(x.now), ug(x.model?.theirs), ug(x.model?.mine), ug(x.model?.mae), x.model?.hours.toLocaleString("en-GB")]))),
        h("p", { class: "small muted", style: "margin-top:8px" }, "µg/m³. Monitors beside roads read far more nitrogen than the model, which averages over about 10 km."))),
    h("p", { class: "small muted", style: "margin-top:14px" }, "Airport readings from the Iowa Environmental Mesonet. Rain gauges: Environment Agency. Air monitors: © Crown copyright Defra via uk-air.defra.gov.uk. Both under the Open Government Licence. These are early figures and may be corrected."),
  ];
};

// ---- Station
const SOURCES = { warnings: "Met Office warnings", forecast: "Main forecast", models: "Five forecasters", nowcast: "Rain in the next hours", radar: "Rain radar", air: "Air quality and pollen", ensemble: "ECMWF's 51 alternatives", past: "Past forecasts, for scoring", climate: "Climate, 1991 to 2020", recent: "ERA5 for recent days", tempest_forecast: "Tempest's own forecast", gaps: "Missing minutes from Tempest", backup: "Backup forecast, if the main one is down", sites: "Which places are nearby", nearby: "Real measurements nearby" };
pages.station = async () => {
  const d = await api("station"), v = d.device.voltage, sig = (x) => (none(x) ? "–" : x > -70 ? "Strong" : x > -85 ? "Fair" : "Weak"), up = (x) => (none(x) ? "–" : plural(Math.floor(x / 86400), "day"));
  const now = Date.now() / 1000, head = [["Source", 0], ["Last fetched", 0], ["State", 0]];
  return [
    h("div", { class: "grid tiles", style: "margin:0 0 14px" },
      tile("Station", d.serial || "Not heard yet", "", d.heard ? `Last heard ${ago(d.heard)}` : ""),
      tile("Battery", fix(v, 2), "V", none(v) ? "" : v >= 2.455 ? "Healthy" : v >= 2.41 ? "Getting low: wind is measured less often" : "Low: it is saving power"),
      tile("Signal, station to hub", sig(d.device.rssi), none(d.device.rssi) ? "" : `${d.device.rssi} dBm`, `Hub Wi-Fi ${sig(d.hub.rssi).toLowerCase()}`),
      tile("Minutes received", fix(Math.min(100, (100 * d.day) / Math.min(1440, Math.max(1, (now - (d.minutes.a || now)) / 60)))), "%", "In the last 24 hours, or since this started"),
      tile("Sensors", d.faults.length ? "Fault" : "OK", "", d.faults.join(", ") || "No faults reported"),
      tile("Running for", up(d.device.uptime), "", `Firmware ${d.device.firmware_revision ?? "–"}, hub ${d.hub.firmware_revision ?? "–"}`)),
    h("div", { class: "grid two" },
      timeChart({ title: "Battery", sub: "Volts, hourly average over the last 30 days", from: d.battery[0]?.[0] ?? now - DAY, to: now, fmt: num(3, " V"), least: 0.2, series: [{ name: "Battery", color: C(6), step: 3600, pts: d.battery }] }),
      h("section", { class: "card" }, h("h3", null, "Stored history"), table([["", 0], ["", 1]], [
        ["Hours", d.hours.n.toLocaleString("en-GB")], ["Of those, from Home Assistant", (d.hours.imported || 0).toLocaleString("en-GB")], ["Starts", d.hours.a ? dayName(d.hours.a) + " " + new Date(d.hours.a * 1000).getFullYear() : "–"], ["Minutes from the station", d.minutes.n.toLocaleString("en-GB")], ["Size", fix(d.size / 1e6, 1) + " MB"],
        ["Position sent for forecasts", `${d.lat}, ${d.lon} (rounded to about 10 km)`], ["Height above sea level", `${fix(d.elevation)} m`]].map(([a, b]) => h("tr", null, h("td", null, a), h("td", { class: "n" }, b)))),
        h("p", { class: "small muted", style: "margin-top:8px" }, d.token ? "A Tempest token is set, so missing minutes and older history are filled in from Tempest." : "No Tempest token is set. Adding one fetches your full minute-by-minute history and Tempest's own forecast. The README says how."))),
    section("Data sources", h("div", { class: "card" }, table(head, d.sources.map((x) => h("tr", null, h("td", null, SOURCES[x.name] || x.name), h("td", null, x.at ? ago(x.at) : "Not yet"), h("td", null, x.ok === false ? h("span", null, h("span", { class: "tag warn" }, "Failing"), " ", x.error) : x.at ? "OK" : "Waiting")))))),
    d.events.length > 0 && section("Rain starts and lightning, last 30 days", h("div", { class: "card" }, table([["When", 0], ["What", 0]], d.events.map((e) => h("tr", null, h("td", null, `${dayName(e.ts)}, ${hhmm(e.ts)}`), h("td", null, e.kind === "rain" ? "Rain started" : `Lightning about ${fix(e.km)} km away`)))))),
  ];
};

// ---- getting around
const TABS = { now: "Now", rain: "Rain and pressure", forecast: "Forecast", history: "History", analysis: "Analysis", accuracy: "Accuracy", compare: "Compare", station: "Station" };
const main = document.getElementById("main"), tabs = document.getElementById("tabs");
const page = () => (location.hash.slice(1) in pages ? location.hash.slice(1) : "now");
let drawn = null, turn = 0;
async function render() {
  const p = page(), me = ++turn;
  tabs.replaceChildren(...Object.entries(TABS).map(([k, v]) => h("a", { href: "#" + k, "aria-current": k === p && "page" }, v)));
  document.title = `${TABS[p]} · Weather Station`;
  main.classList.add("busy");
  hideTip();
  let kids;
  try { kids = await pages[p](); } catch (e) {
    console.error(e);
    if (me !== turn) return;
    if (drawn === p) { main.classList.remove("busy"); return; } // keep what's on screen
    kids = [h("div", { class: "card" }, h("h3", null, "This page didn't load"), h("p", null, e.message), h("button", { type: "button", onclick: render }, "Try again"))];
  }
  if (me !== turn) return;
  const strip = document.querySelector(".strip")?.scrollLeft;
  main.replaceChildren();
  add(main, kids);
  if (drawn !== p) scrollTo(0, 0);
  else if (strip) document.querySelector(".strip").scrollLeft = strip;
  drawn = p;
  main.classList.remove("busy");
}
function theme() {
  const t = localStorage.getItem("theme") || "";
  document.documentElement.toggleAttribute("data-dark", t === "dark" || (!t && matchMedia("(prefers-color-scheme: dark)").matches));
}
const unitBox = document.getElementById("unit"), themeBox = document.getElementById("theme");
unitBox.value = unit;
themeBox.value = localStorage.getItem("theme") || "";
unitBox.onchange = () => { unit = unitBox.value; localStorage.setItem("unit", unit); render(); };
themeBox.onchange = () => { localStorage.setItem("theme", themeBox.value); theme(); render(); };
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { theme(); render(); });
addEventListener("hashchange", render);
theme();
pollLive();
render();
setInterval(() => document.hidden || pollLive(), 3000);
// Refresh in the background, but not while someone is reading a value or using the page.
setInterval(() => { if (!document.hidden && tip.hidden && !main.contains(document.activeElement?.closest("button, input, svg")) && ["now", "station"].includes(page())) render(); }, 60000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) { pollLive(); if (page() === "now") render(); } });
