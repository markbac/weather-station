"use strict";
// The last hour of radar, then the latest picture slid along the way the rain is moving. It works inside other pages.
const $ = (id) => document.getElementById(id);
const STEP = 600, GUESSES = 6, SEE = 0.72;
const map = L.map("map", { zoomSnap: 0.5, minZoom: 5, maxZoom: 11, attributionControl: false, fadeAnimation: false });
const framed = window !== top;
L.control.attribution({ prefix: false }).addAttribution(framed ? "© OpenStreetMap contributors · Radar: RainViewer"
  : '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors · Radar: <a href="https://www.rainviewer.com/" target="_blank" rel="noopener">RainViewer</a>').addTo(map);
map.createPane("base").classList.add("leaflet-base-pane");
map.getPane("base").style.zIndex = 150;
map.createPane("ahead").style.zIndex = 210;

/** Also loads what is just outside the map, because it slides into view. */
const Wide = L.TileLayer.extend({
  _getTiledPixelBounds(centre) {
    const b = L.TileLayer.prototype._getTiledPixelBounds.call(this, centre), more = slide(GUESSES);
    const pad = L.point(Math.abs(more[0]), Math.abs(more[1]));
    return L.bounds(b.min.subtract(pad), b.max.add(pad));
  },
});
let data = null, frames = [], layers = new Map(), ahead = null, at = 0, playing = true, timer = null, placed = false, dot = null;
/** Pixels to move the latest picture for n steps of ten minutes. */
const slide = (n) => { const k = n * (STEP / 60) * 2 ** (map.getZoom() - 7), m = data?.move || [0, 0]; return [m[0] * k, m[1] * k]; };
const clock = (t) => new Date(t * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
/** Pictures come through the server, which shares them out and says to wait when there have been too many. */
function layer(ts, Kind, options) {
  const l = new Kind(`/api/radar/${ts}/{z}/{x}/{y}.png`, { maxNativeZoom: 7, maxZoom: 17, opacity: 0, ...options });
  l.on("tileerror", ({ tile }) => {
    const tries = +(tile.dataset.tries || 0);
    if (tries < 6) setTimeout(() => { if (tile.isConnected) { tile.dataset.tries = tries + 1; tile.src = tile.src.split("?")[0] + `?${tries + 1}`; } }, 15000);
  });
  return l;
}

function show(i) {
  at = i;
  const f = frames[i];
  if (!f) return;
  layers.forEach((l, ts) => l.setOpacity(!f.guess && ts === f.ts ? SEE : 0));
  const [x, y] = f.guess ? slide(f.guess) : [0, 0];
  map.getPane("ahead").style.transform = `translate(${x}px, ${y}px)`;
  ahead?.setOpacity(f.guess ? SEE - f.guess * 0.05 : 0);
  $("when").value = i;
  $("time").textContent = clock(f.ts) + (f.guess ? " estimate" : "");
  $("time").className = f.guess ? "guess" : "";
}
function tick() {
  clearTimeout(timer);
  if (!playing || document.hidden || !frames.length) return;
  const next = (at + 1) % frames.length;
  show(next);
  const f = frames[next];
  timer = setTimeout(tick, next === frames.length - 1 || (!f.guess && frames[next + 1]?.guess) ? 1800 : 450);
}
function play(on) {
  playing = on;
  $("play").textContent = on ? "❚❚" : "▶";
  $("play").setAttribute("aria-label", on ? "Pause" : "Play");
  tick();
}
$("play").onclick = () => play(!playing);
$("when").oninput = (e) => { play(false); show(+e.target.value); };
document.addEventListener("visibilitychange", tick);
map.on("zoomend", () => show(at));

function draw(d) {
  const latest = d.frames.at(-1), changed = latest !== data?.frames.at(-1);
  data = d;
  const r = d.rain, says = $("says"), old = latest && Date.now() / 1000 - latest > 1800;
  const way = r.radar?.speed && r.radar.from ? `Moving from the ${r.radar.from} at about ${Math.round(r.radar.speed * 0.621371)} mph` : "";
  says.replaceChildren(r.text, Object.assign(document.createElement("small"), { textContent: old ? `The radar is ${Math.round((Date.now() / 1000 - latest) / 60)} minutes old` : way }));
  if (!placed) {
    placed = true;
    map.setView(d.here, 8, { animate: false });
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { pane: "base", maxZoom: 17 }).addTo(map);
    dot = L.circleMarker(d.here, { radius: 7, color: "#fff", weight: 3, fillColor: "#d32f2f", fillOpacity: 1, interactive: false }).addTo(map);
  }
  if (!latest || !changed) return;
  const keep = new Map();
  for (const ts of [...d.frames].reverse()) keep.set(ts, layers.get(ts) || layer(ts, L.TileLayer).addTo(map)); // newest first
  layers.forEach((l, ts) => keep.has(ts) || l.remove());
  layers = keep;
  ahead?.remove();
  ahead = d.move && !old ? layer(latest, Wide, { pane: "ahead" }).addTo(map) : null;
  frames = d.frames.map((ts) => ({ ts }));
  if (ahead) for (let g = 1; g <= GUESSES; g++) frames.push({ ts: latest + g * STEP, guess: g });
  $("when").max = frames.length - 1;
  show(d.frames.length - 1);
  clearTimeout(timer);
  timer = setTimeout(tick, 1800);
}
async function load() {
  try {
    const r = await fetch("/api/radar");
    if (!r.ok) throw new Error(r.status);
    draw(await r.json());
  } catch (e) {
    console.error(e);
    if (!data) $("says").textContent = "The radar isn't available just now";
  }
}
new ResizeObserver(() => map.invalidateSize()).observe($("map"));
load();
setInterval(() => document.hidden || load(), 60000);
document.addEventListener("visibilitychange", () => document.hidden || load());
