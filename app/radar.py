"""When will it rain? Radar pictures from RainViewer, followed forward for an hour, then the forecast.

RainViewer's free tiles are PNGs up to zoom 7 (about 0.7 km a pixel in Britain), one every ten minutes. The last few are
compared to find which way the rain is moving, and the latest one is slid along that way over the station. That works for
about an hour: after it, showers have grown or died, so the forecast is used.

Only whole tiles about 190 km across are asked for, so RainViewer doesn't learn the position from this.
"""

from __future__ import annotations

import math
import struct
import threading
import time
import zlib

API = "https://api.rainviewer.com/public/weather-maps.json"
ZOOM, TILE = 7, 256
CELL = 2         # pixels to a cell
SIDE = 160       # cells across the area looked at, with the station in the middle (about 230 km in Britain)
FAST = 14        # cells in ten minutes: about 120 km/h
AHEAD = 60       # minutes the radar is trusted for
WET = 2          # the faintest level counted as rain. Level 1 often never reaches the ground
OLD = 30 * 60    # a picture older than this isn't used
WORDS = ["", "drizzle", "light", "moderate", "heavy", "very heavy"]


def decode_png(data: bytes) -> tuple[int, int, list[tuple[int, int, int, int]]]:
    """8-bit colour, grey or palette PNG, not interlaced, to (width, height, RGBA pixels)."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idat, palette, clear, head = 8, b"", [], b"", None
    while pos + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body, pos = data[pos + 8:pos + 8 + n], pos + 12 + n
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"PLTE":
            palette = [tuple(body[i:i + 3]) for i in range(0, len(body), 3)]
        elif kind == b"tRNS":
            clear = body
        elif kind == b"IDAT":
            idat += body
    if not head:
        raise ValueError("no header")
    w, h, depth, kind, _, _, interlace = head
    if interlace or kind not in (0, 2, 3, 4, 6) or (depth != 8 and kind != 3) or not 0 < w <= 1024 or not 0 < h <= 1024:
        raise ValueError("unsupported PNG")
    bits = depth * {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[kind]
    stride, back = (w * bits + 7) // 8, max(1, bits // 8)
    raw = zlib.decompressobj().decompress(idat, h * (stride + 1))
    if len(raw) < h * (stride + 1):
        raise ValueError("cut short")
    px, prev = [], bytearray(stride)
    for y in range(h):
        p = y * (stride + 1)
        f, line = raw[p], bytearray(raw[p + 1:p + 1 + stride])
        if f == 2:
            line = bytearray((a + b) & 255 for a, b in zip(line, prev, strict=True))
        elif f:
            for i in range(stride):
                a, b, c = (line[i - back], prev[i], prev[i - back]) if i >= back else (0, prev[i], 0)
                if f == 1:
                    add = a
                elif f == 3:
                    add = (a + b) >> 1
                else:
                    pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                    add = a if pa <= pb and pa <= pc else b if pb <= pc else c
                line[i] = (line[i] + add) & 255
        prev = line
        if kind == 6:
            px += zip(line[0::4], line[1::4], line[2::4], line[3::4], strict=True)
        elif kind == 2:
            px += [(r, g, b, 255) for r, g, b in zip(line[0::3], line[1::3], line[2::3], strict=True)]
        elif kind == 0:
            px += [(v, v, v, 255) for v in line]
        elif kind == 4:
            px += [(v, v, v, a) for v, a in zip(line[0::2], line[1::2], strict=True)]
        else:
            for x in range(w):
                bit = x * depth
                i = (line[bit // 8] >> (8 - depth - bit % 8)) & ((1 << depth) - 1)
                px.append((*(palette[i] if i < len(palette) else (0, 0, 0)), clear[i] if i < len(clear) else 255))
    return w, h, px


def strength(p) -> int:
    """RainViewer's colours to 0 (dry), 1 (faint) up to 5 (very heavy)."""
    r, g, b, a = p
    if a < 20:
        return 0
    if a < 255:
        return 1
    if r > 200 and b < 60:
        return 5
    return 2 if b >= 215 else 3 if b >= 150 else 4


def pixel(lat: float, lon: float) -> tuple[int, int]:
    n = 2 ** ZOOM * TILE
    return (int((lon + 180) / 360 * n), int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n))


def cell_km(lat: float) -> float:
    return 40075.0 * math.cos(math.radians(lat)) / (2 ** ZOOM * TILE) * CELL


def grid(get_tile, lat: float, lon: float) -> bytes:
    """Rain strength around the station, SIDE by SIDE cells. ``get_tile(x, y)`` gives a tile's PNG."""
    cx, cy = pixel(lat, lon)
    left, top, size = cx - SIDE * CELL // 2, cy - SIDE * CELL // 2, SIDE * CELL
    levels, known = [bytearray(size) for _ in range(size)], {}
    for ty in range(top // TILE, (top + size - 1) // TILE + 1):
        for tx in range(left // TILE, (left + size - 1) // TILE + 1):
            w, h, px = decode_png(get_tile(tx % 2 ** ZOOM, ty))
            if (w, h) != (TILE, TILE):
                raise ValueError("unexpected tile size")
            x0, x1 = max(left, tx * TILE), min(left + size, (tx + 1) * TILE)
            for y in range(max(top, ty * TILE), min(top + size, (ty + 1) * TILE)):
                at = (y - ty * TILE) * TILE - tx * TILE
                row = px[at + x0:at + x1]
                for p in set(row) - known.keys():
                    known[p] = strength(p)
                levels[y - top][x0 - left:x1 - left] = bytes(known[p] for p in row)
    out = bytearray()
    for y in range(0, size, CELL):
        a, b = levels[y], levels[y + 1]
        out += bytes(max(a[x], a[x + 1], b[x], b[x + 1]) for x in range(0, size, CELL))
    return bytes(out)


def _match(old: bytes, new: bytes, shifts, margin: int) -> dict:
    """How unlike the pictures are for each shift, and the most unlike they could be."""
    span = range(margin, SIDE - margin)
    inside = [y * SIDE + x for y in span for x in span]
    wet = [i for i in inside if old[i]]
    wet = wet[::len(wet) // 1200 + 1]
    dry = [i for i in inside if not old[i]]
    dry = dry[::len(dry) // 500 + 1]
    cells = [(i, old[i]) for i in wet + dry]
    out = {}
    for dx, dy in shifts:
        d = dy * SIDE + dx
        diff = total = 0
        for i, a in cells:
            b = new[i + d]
            diff += a - b if a > b else b - a
            total += a + b
        out[dx, dy] = (diff, total)
    return out


def motion(frames: list[tuple[int, bytes]]) -> tuple[float, float, float] | None:
    """Cells a minute east and south, and how well it fits (0 to 1). None if there's too little rain or no clear way."""
    if len(frames) < 2:
        return None
    around = [(x, y) for y in range(-FAST, FAST + 1) for x in range(-FAST, FAST + 1)]
    sums = {s: [0, 0] for s in around}
    for (_, a), (_, b) in zip(frames, frames[1:], strict=False):
        for s, (diff, total) in _match(a, b, around, FAST).items():
            sums[s][0] += diff
            sums[s][1] += total

    def best(scores):
        good = {s: 1 - d / t for s, (d, t) in scores.items() if t > 60}
        return max(good.items(), key=lambda x: (x[1], -abs(x[0][0]) - abs(x[0][1])), default=None)

    first = best(sums)
    if not first or first[1] < 0.35:
        return None
    step = (frames[-1][0] - frames[0][0]) / 60 / (len(frames) - 1)
    (dx, dy), fit = first
    n = len(frames) - 1
    if n > 1:  # over a longer time the speed is known more finely
        near = [(dx * n + x, dy * n + y) for y in range(-n, n + 1) for x in range(-n, n + 1)]
        margin = max(max(abs(x), abs(y)) for x, y in near)
        fine = best(_match(frames[0][1], frames[-1][1], near, margin)) if margin < SIDE // 2 - 10 else None
        if fine and fine[1] >= 0.25:
            return fine[0][0] / n / step, fine[0][1] / n / step, fit
    return dx / step, dy / step, fit


def follow(ts: int, latest: bytes, move, km: float) -> list[list]:
    """[time, level, chance] every five minutes at the station, from sliding the latest picture along."""
    vx, vy = move
    out = []
    for m in range(0, AHEAD + 31, 5):  # the picture is already some minutes old when it arrives
        x, y, r = SIDE / 2 - vx * m, SIDE / 2 - vy * m, (1.5 + 0.08 * m) / km
        near = [(i, j) for j in range(math.floor(y - r), math.ceil(y + r) + 1)
                for i in range(math.floor(x - r), math.ceil(x + r) + 1) if (i - x) ** 2 + (j - y) ** 2 <= r * r]
        if not near or any(not (0 <= i < SIDE and 0 <= j < SIDE) for i, j in near):
            break
        wet = [v for v in (latest[j * SIDE + i] for i, j in near) if v >= WET]
        chance = len(wet) / len(near)
        out.append([ts + m * 60, round(sum(wet) / len(wet)) if wet else 0, round(chance, 2)])
    return out


def read(frames: list[tuple[int, bytes]], lat: float) -> dict:
    """What the pictures say: the way the rain is moving, and the next hour at the station."""
    ts, latest = frames[-1]
    km = cell_km(lat)
    out = {"ts": ts, "steps": None, "speed": None, "from": None, "px": None}
    if not any(v >= WET for v in latest):  # nothing within about 110 km
        return {**out, "steps": follow(ts, latest, (0, 0), km), "clear": True}
    m = motion(frames)
    if m:
        vx, vy, fit = m
        out.update(steps=follow(ts, latest, (vx, vy), km), speed=round(math.hypot(vx, vy) * km * 60), fit=round(fit, 2),
                   px=[round(vx * CELL, 3), round(vy * CELL, 3)])
        if vx or vy:
            out["from"] = round(math.degrees(math.atan2(-vx, vy)) % 360)
    return out


class Tiles:
    """The map's radar pictures, fetched once each and shared by every screen.

    RainViewer allows about 100 requests a minute, so past 70 the rest are told to come back.
    """

    def __init__(self, get, frames):
        self.get, self.frames = get, frames  # get(address), and frames() giving (host, {time: path})
        self.lock, self.kept, self.asked = threading.Lock(), {}, []

    def tile(self, ts: int, z: int, x: int, y: int) -> bytes | None:
        """The PNG, or None when there have been too many requests. ValueError if there is no such picture."""
        host, paths = self.frames()
        if ts not in paths or not 0 <= z <= ZOOM or not 0 <= x < 2 ** z or not 0 <= y < 2 ** z:
            raise ValueError("no such picture")
        key = (ts, z, x, y)
        with self.lock:
            self.kept = {k: v for k, v in self.kept.items() if k[0] in paths}
            if key in self.kept:
                return self.kept[key]
            now = time.time()
            self.asked = [t for t in self.asked if now - t < 60]
            if len(self.asked) >= 70:
                return None
            self.asked.append(now)
        body = self.get(f"{host}{paths[ts]}/{TILE}/{z}/{x}/{y}/2/0_0.png")
        if not body.startswith(b"\x89PNG") or len(body) > 500_000:
            raise RuntimeError("not a picture")
        with self.lock:
            if len(self.kept) < 1000:
                self.kept[key] = body
        return body


def _amount(mm: float | None) -> int:
    """A quarter hour's forecast rain as a level."""
    mm = mm or 0
    return 0 if mm < 0.1 else 2 if mm < 1 else 3 if mm < 2.5 else 4 if mm < 6 else 5


def outlook(now: int, raining: bool, radar: dict | None, nowcast: dict | None) -> dict:
    """The next four hours in five-minute steps, and when rain starts and stops.

    The station decides whether it is raining now, the radar the next hour, and the forecast the rest.
    """
    seen = {}
    if radar and radar.get("steps") and now - radar["ts"] < OLD:
        seen = {t // 300: lvl if chance >= 0.4 else 0 for t, lvl, chance in radar["steps"] if t < now + AHEAD * 60 + 300}
    later = dict(zip([t // 900 for t in nowcast["time"]], nowcast["rain"], strict=True)) if nowcast else {}
    steps = []
    for k in range(now // 300, now // 300 + 48):
        if k in seen:
            steps.append([k * 300, seen[k], "radar"])
        elif later.get(k // 3) is not None:
            steps.append([k * 300, _amount(later[k // 3]), "forecast"])
        else:
            break
    out = {"at": now, "raining": raining, "start": None, "stop": None, "level": 0, "source": None,
           "until": steps[-1][0] + 300 if steps else None, "steps": steps}
    wet = [bool(s[1]) for s in steps]
    if raining:
        i = 0 if wet[:3].count(True) else None  # if they don't see it, they can't say when it stops
        out["start"] = now
    else:
        i = wet.index(True) if True in wet else None
    if i is None:
        return out
    j = next((k for k in range(i + 1, len(wet)) if not any(wet[k:k + 2]) and (k > 2 or not raining)), None)
    if not raining:
        out["start"] = max(now, steps[i][0])
    out.update(level=max(s[1] for s in steps[i:j]), source=steps[j if raining and j else i][2],
               stop=steps[j][0] if j else None)
    return out


def words(o: dict, clock) -> str:
    """The outlook in a sentence. ``clock`` turns a time into something like 14:20."""
    if o["raining"]:
        if o["stop"]:
            return f"Raining. It should stop about {clock(o['stop'])}"
        return "Raining, with no break in sight" if o["source"] else "Raining"
    if o["start"] is None:
        if not o["steps"]:
            return "No rain forecast has arrived yet"
        return f"No rain expected before {clock(o['until'])}"
    mins = round((o["start"] - o["at"]) / 60)
    kind = {1: "Drizzle", 2: "Light rain", 3: "Rain", 4: "Heavy rain", 5: "Very heavy rain"}[o["level"]]
    when = "about now" if mins < 5 else f"in about {round(mins / 5) * 5} min" if mins <= 60 else f"about {clock(o['start'])}"
    last = f", until about {clock(o['stop'])}" if o["stop"] else ""
    return f"{kind} {when}{last}"
