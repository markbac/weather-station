"""Pressure and rain map, ready to draw, for small displays such as LumaStrip.

A close-up around home (the position in .env): land and sea, the
coastline, and isobars every hPa. Sea-level pressure forecasts come from
Open-Meteo for a grid of points around the map (one request, refreshed every
3 hours). For each frame (now, +12 h, +24 h, +48 h) this works out:

- isobars (marching squares on a smoothed grid), as pixel lines with values;
- high and low centres, when one falls inside the map;
- the coastline and the land as horizontal pixel spans to fill (Natural
  Earth, public domain; see tools/make_coast.py),

all already projected to a 392 x 172 pixel box, so an ESP32 only draws.
"""

from __future__ import annotations

import json
import math
import threading
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import radar

MAP_W, MAP_H = 392, 172          # strip map box in pixels
LAT_SPAN = 2.0                   # degrees of latitude shown; longitude follows from the shape
DEFAULT_CENTRE = (51.5, -0.1)    # used until set_centre() is called (rounded to 0.1 degree)
FRAMES = [(0, "Now"), (12, "+12 h"), (24, "+24 h"), (48, "+48 h")]
STEP_HPA = 1
REFRESH_S = 3 * 3600
UPSAMPLE = 6

_centre = list(DEFAULT_CENTRE)
GRID_LATS: List[float] = []
GRID_LONS: List[float] = []
LAT0 = LAT1 = CENTRE_LON = 0.0


def set_centre(lat: float, lon: float, coast: Optional[Path] = None) -> None:
    """Centre the map (and the pressure grid, 1-degree spacing, a margin all round) on home.

    coast: the file tools/make_coast.py wrote for this area. Without one the map has no land or coast."""
    global LAT0, LAT1, CENTRE_LON, GRID_LATS, GRID_LONS, _COAST, _coast_file
    _coast_file, _COAST = coast, None
    _static.clear()
    lat, lon = round(lat, 1), round(lon, 1)
    LAT0, LAT1, CENTRE_LON = lat - LAT_SPAN / 2, lat + LAT_SPAN / 2, lon
    lon0, lon1 = lon_span()
    GRID_LATS = [float(v) for v in range(math.floor(LAT0) - 4, math.ceil(LAT1) + 5)]
    GRID_LONS = [float(v) for v in range(math.floor(lon0) - 4, math.ceil(lon1) + 5)]
    if (lat, lon) != tuple(_centre):
        _centre[:] = [lat, lon]
        with _lock:
            _grid.update(at=0.0, values=None)

_coast_file: Optional[Path] = None
_COAST: Optional[Dict[str, List[List[List[float]]]]] = None  # {"land": rings, "coast": lines}
_lock = threading.Lock()
_grid: Dict[str, Any] = {"at": 0.0, "times": [], "values": None}
_static: Dict[str, Any] = {}  # coast and land for the current centre


def lon_span() -> Tuple[float, float]:
    """Longitude range that keeps the map's true shape at mid-latitude."""
    mid = math.radians((LAT0 + LAT1) / 2)
    span = MAP_W * (LAT1 - LAT0) / (MAP_H * math.cos(mid))
    return CENTRE_LON - span / 2, CENTRE_LON + span / 2


def project(lon: float, lat: float) -> Tuple[float, float]:
    lon0, lon1 = lon_span()
    return (lon - lon0) / (lon1 - lon0) * MAP_W, (LAT1 - lat) / (LAT1 - LAT0) * MAP_H


def unproject(x: float, y: float) -> Tuple[float, float]:
    """Map pixel to (lon, lat)."""
    lon0, lon1 = lon_span()
    return lon0 + x / MAP_W * (lon1 - lon0), LAT1 - y / MAP_H * (LAT1 - LAT0)


def coast_pixels() -> List[List[int]]:
    """Coastline as flat [x, y, x, y, ...] pixel lines, cut to the map box (cached)."""
    global _COAST
    if _COAST is None:
        try:
            data = json.loads(_coast_file.read_text(encoding="utf-8")) if _coast_file else {}
            _COAST = {"land": data["land"], "coast": data["coast"]}
        except (OSError, ValueError, KeyError):
            _COAST = {"land": [], "coast": []}
    out: List[List[int]] = []
    for line in _COAST["coast"]:
        run: List[int] = []
        for lon, lat in line:
            x, y = project(lon, lat)
            if -2 <= x <= MAP_W + 2 and -2 <= y <= MAP_H + 2:
                xi, yi = int(round(x)), int(round(y))
                if len(run) < 2 or (run[-2], run[-1]) != (xi, yi):
                    run += [xi, yi]
            elif run:
                if len(run) >= 4:
                    out.append(run)
                run = []
        if len(run) >= 4:
            out.append(run)
    return out


def land_spans() -> List[List[int]]:
    """Land as [y, x0, x1, x0, x1, ...] rows: the pixel runs inside closed coastline loops.

    Scanline fill with the even-odd rule over the land shapes (each a closed
    loop, already clipped to an area a little bigger than the map).
    """
    global _COAST
    coast_pixels()  # loads _COAST
    rings = []
    for line in (_COAST or {}).get("land", []):
        if len(line) > 3:
            rings.append([project(lon, lat) for lon, lat in line])
    rows = []
    for y in range(MAP_H):
        yc = y + 0.5
        xs: List[float] = []
        for ring in rings:
            for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
                if (y1 <= yc < y2) or (y2 <= yc < y1):
                    xs.append(x1 + (yc - y1) * (x2 - x1) / (y2 - y1))
        xs.sort()
        row = [y]
        for a, b in zip(xs[0::2], xs[1::2]):
            x0, x1 = max(0, int(round(a))), min(MAP_W - 1, int(round(b)))
            if x1 >= x0:
                row += [x0, x1]
        if len(row) > 1:
            rows.append(row)
    return rows


def static_layers() -> Dict[str, Any]:
    """Coast and land for the current centre (worked out once)."""
    key = tuple(_centre)
    if _static.get("key") != key:
        _static.update(key=key, coast=coast_pixels(), land=land_spans())
    return _static


# ---------------------------------------------------------------- grid data

VARS = ("pressure_msl", "temperature_850hPa", "relative_humidity_850hPa", "wind_speed_850hPa", "wind_direction_850hPa")


def fetch_grid(get_json: Callable[[str], Any]) -> None:
    """Load hourly sea-level pressure, and the 850 hPa temperature, humidity and wind used to
    estimate fronts, for every grid point (one Open-Meteo call)."""
    lats, lons = [], []
    for la in GRID_LATS:
        for lo in GRID_LONS:
            lats.append(f"{la:g}")
            lons.append(f"{lo:g}")
    q = urllib.parse.urlencode(
        {"latitude": ",".join(lats), "longitude": ",".join(lons), "hourly": ",".join(VARS),
         "forecast_days": 3, "timezone": "UTC", "timeformat": "unixtime", "wind_speed_unit": "ms"}
    )
    reply = get_json(f"https://api.open-meteo.com/v1/forecast?{q}")
    points = reply if isinstance(reply, list) else [reply]
    if len(points) != len(lats):
        raise ValueError(f"expected {len(lats)} points, got {len(points)}")
    times = points[0]["hourly"]["time"]
    values = {v: [p["hourly"].get(v) or [None] * len(times) for p in points] for v in VARS}
    with _lock:
        _grid.update(at=time.time(), times=times, values=values)
        _frames.clear()


def grid_at(ts: float, var: str = "pressure_msl") -> Optional[List[List[float]]]:
    """Grid [row=lat][col=lon] of @var at @ts, blended linearly between the two forecast
    hours either side (so animation frames can fall between hours)."""
    with _lock:
        times, values = _grid["times"], _grid["values"]
    if not times or values is None:
        return None
    if ts <= times[0]:
        k0 = k1 = 0
    elif ts >= times[-1]:
        k0 = k1 = len(times) - 1
    else:
        k1 = next(i for i in range(len(times)) if times[i] >= ts)
        k0 = k1 - 1 if times[k1] > ts else k1
    w = 0.0 if k0 == k1 else (ts - times[k0]) / (times[k1] - times[k0])
    n = len(GRID_LONS)
    nan = float("nan")
    grid = []
    for r in range(len(GRID_LATS)):
        row = []
        for c in range(n):
            series = values[var][r * n + c]
            a, b = series[k0], series[k1]
            if a is None or b is None:
                row.append(nan)
            elif var.startswith("wind_direction") and w:
                d = (float(b) - float(a) + 540) % 360 - 180  # the short way round
                row.append((float(a) + w * d) % 360)
            else:
                row.append(float(a) + w * (float(b) - float(a)))
        grid.append(row)
    return grid


FRONT_TIME_H = 3  # hours either side averaged before finding fronts


def grid_mean(ts: float, var: str, hours: int = FRONT_TIME_H) -> Optional[List[List[float]]]:
    """@var averaged over @p hours either side of @ts (triangular weights), so features
    that are found afresh each hour, like fronts, move steadily instead of jumping."""
    grids, weights = [], []
    for k in range(-hours, hours + 1):
        g = grid_at(ts + k * 3600, var)
        if g is not None:
            grids.append(g)
            weights.append(hours + 1 - abs(k))
    if not grids:
        return None
    W = sum(weights)
    return [[sum(w * g[r][c] for g, w in zip(grids, weights)) / W for c in range(len(grids[0][0]))]
            for r in range(len(grids[0]))]


# ---------------------------------------------------------------- contours

def upsample(grid: List[List[float]], f: int) -> Tuple[List[List[float]], List[float], List[float]]:
    """Bilinear refinement so the isobars come out smooth."""
    rows, cols = len(grid), len(grid[0])
    lats = [GRID_LATS[0] + (GRID_LATS[-1] - GRID_LATS[0]) * i / ((rows - 1) * f) for i in range((rows - 1) * f + 1)]
    lons = [GRID_LONS[0] + (GRID_LONS[-1] - GRID_LONS[0]) * j / ((cols - 1) * f) for j in range((cols - 1) * f + 1)]
    out = []
    for i in range(len(lats)):
        r, fr = divmod(i, f)
        r1 = min(r + 1, rows - 1)
        row = []
        for j in range(len(lons)):
            c, fc = divmod(j, f)
            c1 = min(c + 1, cols - 1)
            a, b = fr / f, fc / f
            v = (grid[r][c] * (1 - a) * (1 - b) + grid[r1][c] * a * (1 - b)
                 + grid[r][c1] * (1 - a) * b + grid[r1][c1] * a * b)
            row.append(v)
        out.append(row)
    return out, lats, lons


def contour(grid: Sequence[Sequence[float]], level: float) -> List[List[Tuple[float, float]]]:
    """Marching squares: lines (in grid row/col units) where grid == level, joined end to end."""
    segs: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    rows, cols = len(grid), len(grid[0])

    def cross(r0, c0, r1, c1):
        v0, v1 = grid[r0][c0], grid[r1][c1]
        t = (level - v0) / (v1 - v0) if v1 != v0 else 0.5
        return (r0 + (r1 - r0) * t, c0 + (c1 - c0) * t)

    for r in range(rows - 1):
        for c in range(cols - 1):
            tl, tr, br, bl = grid[r][c], grid[r][c + 1], grid[r + 1][c + 1], grid[r + 1][c]
            if any(math.isnan(v) for v in (tl, tr, br, bl)):
                continue
            idx = (tl > level) * 8 + (tr > level) * 4 + (br > level) * 2 + (bl > level)
            if idx in (0, 15):
                continue
            top, right = cross(r, c, r, c + 1), cross(r, c + 1, r + 1, c + 1)
            bottom, left = cross(r + 1, c, r + 1, c + 1), cross(r, c, r + 1, c)
            table = {
                1: [(left, bottom)], 2: [(bottom, right)], 3: [(left, right)], 4: [(top, right)],
                5: [(left, top), (bottom, right)], 6: [(top, bottom)], 7: [(left, top)],
                8: [(left, top)], 9: [(top, bottom)], 10: [(left, bottom), (top, right)],
                11: [(top, right)], 12: [(left, right)], 13: [(bottom, right)], 14: [(left, bottom)],
            }
            segs.extend(table[idx])

    # Join segments that share end points into lines.
    def key(p):
        return (round(p[0], 4), round(p[1], 4))

    ends: Dict[Tuple[float, float], List[int]] = {}
    for i, (a, b) in enumerate(segs):
        ends.setdefault(key(a), []).append(i)
        ends.setdefault(key(b), []).append(i)
    used = [False] * len(segs)
    lines = []
    for i in range(len(segs)):
        if used[i]:
            continue
        used[i] = True
        line = [segs[i][0], segs[i][1]]
        for forward in (True, False):
            while True:
                tip = line[-1] if forward else line[0]
                nxt = None
                for j in ends.get(key(tip), []):
                    if not used[j]:
                        nxt = j
                        break
                if nxt is None:
                    break
                used[nxt] = True
                a, b = segs[nxt]
                other = b if key(a) == key(tip) else a
                if forward:
                    line.append(other)
                else:
                    line.insert(0, other)
        lines.append(line)
    return lines


def _simplify(pts: List[Tuple[int, int]], tol: float = 0.8) -> List[Tuple[int, int]]:
    if len(pts) > 3 and pts[0] == pts[-1]:
        # A closed loop: split it at the point farthest from the start, or it collapses.
        far = max(range(len(pts)), key=lambda i: (pts[i][0] - pts[0][0]) ** 2 + (pts[i][1] - pts[0][1]) ** 2)
        return _simplify(pts[: far + 1], tol)[:-1] + _simplify(pts[far:], tol)
    if len(pts) < 3:
        return pts
    (x0, y0), (x1, y1) = pts[0], pts[-1]
    dx, dy = x1 - x0, y1 - y0
    norm = math.hypot(dx, dy) or 1e-9
    worst, idx = 0.0, 0
    for i in range(1, len(pts) - 1):
        d = abs(dy * pts[i][0] - dx * pts[i][1] + x1 * y0 - y1 * x0) / norm
        if d > worst:
            worst, idx = d, i
    if worst <= tol:
        return [pts[0], pts[-1]]
    return _simplify(pts[: idx + 1], tol)[:-1] + _simplify(pts[idx:], tol)


def _crosses_map(a: Tuple[int, int], b: Tuple[int, int]) -> bool:
    """Does the segment a-b pass through the map box? (Liang-Barsky clip test.)"""
    t0, t1 = 0.0, 1.0
    dx, dy = b[0] - a[0], b[1] - a[1]
    for p, q in ((-dx, a[0]), (dx, MAP_W - a[0]), (-dy, a[1]), (dy, MAP_H - a[1])):
        if p == 0:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return True


def centres(grid: List[List[float]], radius: int = 3, limit: int = 4) -> List[List[Any]]:
    """High and low centres: points that are the extreme of their neighbourhood."""
    rows, cols = len(grid), len(grid[0])
    found: List[Tuple[str, int, int, float]] = []
    for r in range(radius, rows - radius):
        for c in range(radius, cols - radius):
            v = grid[r][c]
            near = [grid[i][j] for i in range(r - radius, r + radius + 1) for j in range(c - radius, c + radius + 1) if (i, j) != (r, c)]
            if any(math.isnan(n) for n in near) or math.isnan(v):
                continue
            if v < min(near) and max(near) - v >= 3:
                found.append(("L", r, c, v))
            elif v > max(near) and v - min(near) >= 3:
                found.append(("H", r, c, v))
    return [list(f) for f in found]


# ---------------------------------------------------------------- fronts (estimated)

FRONT_GRAD = 2.5      # K per 100 km of 850 hPa equivalent potential temperature to count as a front
FRONT_MOVE = 1.5      # m/s of wind across the front to call it cold or warm (less: stationary)
FRONT_MIN_PX = 24
     # shorter pieces are dropped


def theta_e(t_c: float, rh: float, p: float = 850.0) -> float:
    """Equivalent potential temperature (K), Bolton-style approximation."""
    t = t_c + 273.15
    es = 6.112 * math.exp(17.67 * t_c / (t_c + 243.5))
    e = max(0.01, min(100.0, rh)) / 100 * es
    r = 0.622 * e / (p - e)
    return t * (1000 / p) ** 0.2857 * math.exp(2.5e6 * r / (1004 * t))


def _smooth(g: List[List[float]], passes: int = 1) -> List[List[float]]:
    for _ in range(passes):
        R, C = len(g), len(g[0])
        out = [row[:] for row in g]
        for r in range(1, R - 1):
            for c in range(1, C - 1):
                w = [g[r + i][c + j] * (4 if i == j == 0 else 2 if i == 0 or j == 0 else 1)
                     for i in (-1, 0, 1) for j in (-1, 0, 1)]
                out[r][c] = sum(w) / 16
        g = out
    return g


def _grad(g: List[List[float]]) -> Tuple[List[List[float]], List[List[float]]]:
    """d/dx (east) and d/dy (north) per 100 km, central differences (NaN at the edges)."""
    R, C = len(g), len(g[0])
    nan = float("nan")
    gx = [[nan] * C for _ in range(R)]
    gy = [[nan] * C for _ in range(R)]
    dlat = GRID_LATS[1] - GRID_LATS[0]
    dlon = GRID_LONS[1] - GRID_LONS[0]
    for r in range(1, R - 1):
        km_x = 111.2 * math.cos(math.radians(GRID_LATS[r])) * dlon
        for c in range(1, C - 1):
            gx[r][c] = (g[r][c + 1] - g[r][c - 1]) / (2 * km_x) * 100
            gy[r][c] = (g[r + 1][c] - g[r - 1][c]) / (2 * 111.2 * dlat) * 100
    return gx, gy


def _sample(g: List[List[float]], r: float, c: float) -> float:
    r0, c0 = min(int(r), len(g) - 2), min(int(c), len(g[0]) - 2)
    a, b = r - r0, c - c0
    return (g[r0][c0] * (1 - a) * (1 - b) + g[r0 + 1][c0] * a * (1 - b)
            + g[r0][c0 + 1] * (1 - a) * b + g[r0 + 1][c0 + 1] * a * b)


def fronts_at(ts: float) -> List[Dict[str, Any]]:
    """Estimated fronts: the thermal front parameter method on 850 hPa theta-e.

    The front is where the theta-e gradient is strong and at its peak across
    the zone (TFP = 0 with TFP rising towards the warm side). Wind across it
    from the cold side makes it a cold front, from the warm side a warm front.
    """
    t, rh = grid_mean(ts, "temperature_850hPa"), grid_mean(ts, "relative_humidity_850hPa")
    ws, wd = grid_at(ts, "wind_speed_850hPa"), grid_at(ts, "wind_direction_850hPa")
    if not (t and rh and ws and wd):
        return []
    R, C = len(t), len(t[0])
    nan = float("nan")
    tau = _smooth([[theta_e(t[r][c], rh[r][c]) if not (math.isnan(t[r][c]) or math.isnan(rh[r][c])) else nan
                    for c in range(C)] for r in range(R)], 1)
    tx, ty = _grad(tau)
    G = [[math.hypot(tx[r][c], ty[r][c]) for c in range(C)] for r in range(R)]
    nx = [[tx[r][c] / G[r][c] if G[r][c] > 1e-6 else nan for c in range(C)] for r in range(R)]
    ny = [[ty[r][c] / G[r][c] if G[r][c] > 1e-6 else nan for c in range(C)] for r in range(R)]
    gx, gy = _grad(G)
    tfp = [[-(gx[r][c] * nx[r][c] + gy[r][c] * ny[r][c]) for c in range(C)] for r in range(R)]
    fx, fy = _grad(tfp)
    rise = [[fx[r][c] * nx[r][c] + fy[r][c] * ny[r][c] for c in range(C)] for r in range(R)]
    u = [[-ws[r][c] * math.sin(math.radians(wd[r][c])) for c in range(C)] for r in range(R)]
    v = [[-ws[r][c] * math.cos(math.radians(wd[r][c])) for c in range(C)] for r in range(R)]

    fine, lats, lons = upsample(tfp, UPSAMPLE)

    def to_px(r: float, c: float) -> Tuple[float, float]:
        lat = lats[0] + (lats[-1] - lats[0]) * r / (len(lats) - 1)
        lon = lons[0] + (lons[-1] - lons[0]) * c / (len(lons) - 1)
        return project(lon, lat)

    out = []
    for line in contour(fine, 0.0):
        run: List[Tuple[int, int, str, float, float]] = []

        def flush() -> None:
            if len(run) < 2:
                return
            pts = [(p[0], p[1]) for p in run]
            length = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))
            if length < FRONT_MIN_PX or not any(_crosses_map(a, b) for a, b in zip(pts, pts[1:])):
                return
            kinds = [p[2] for p in run]
            kind = max(set(kinds), key=kinds.count)
            # Which side the symbols go: the way the front moves (pixel space, y down).
            mid = len(run) // 2
            mvx, mvy = run[mid][3], run[mid][4]
            if kind == "warm":
                mvx, mvy = -mvx, -mvy
            a, b = pts[max(0, mid - 1)], pts[min(len(pts) - 1, mid + 1)]
            side = 1 if (-(b[1] - a[1]) * mvx + (b[0] - a[0]) * mvy) >= 0 else -1
            simple = _simplify(pts)
            out.append({"t": kind, "s": side, "pts": [v for p in simple for v in p]})

        for fr, fc in line:
            r, c = fr / UPSAMPLE, fc / UPSAMPLE
            g, ri = _sample(G, r, c), _sample(rise, r, c)
            n_x, n_y = _sample(nx, r, c), _sample(ny, r, c)
            if math.isnan(g) or math.isnan(ri) or g < FRONT_GRAD or ri <= 0:
                flush()
                run = []
                continue
            vn = _sample(u, r, c) * n_x + _sample(v, r, c) * n_y
            kind = "cold" if vn > FRONT_MOVE else "warm" if vn < -FRONT_MOVE else "stat"
            x, y = to_px(fr, fc)
            p = (int(round(x)), int(round(y)))
            if not run or run[-1][:2] != p:
                run.append((p[0], p[1], kind, n_x, -n_y))  # normal toward the warm side, in pixel space
        flush()
    return out[:12]


def build_frame(grid: List[List[float]], label: str, home: Optional[Tuple[float, float]] = None) -> Dict[str, Any]:
    fine, lats, lons = upsample(grid, UPSAMPLE)

    def to_px(r: float, c: float) -> Tuple[float, float]:
        lat = lats[0] + (lats[-1] - lats[0]) * r / (len(lats) - 1)
        lon = lons[0] + (lons[-1] - lons[0]) * c / (len(lons) - 1)
        return project(lon, lat)

    vals = [v for row in fine for v in row if not math.isnan(v)]
    isobars = []
    if vals:
        lo = math.ceil(min(vals) / STEP_HPA) * STEP_HPA
        hi = math.floor(max(vals) / STEP_HPA) * STEP_HPA
        for level in range(int(lo), int(hi) + 1, STEP_HPA):
            for line in contour(fine, level):
                pts: List[Tuple[int, int]] = []
                for r, c in line:
                    x, y = to_px(r, c)
                    p = (int(round(x)), int(round(y)))
                    if not pts or pts[-1] != p:
                        pts.append(p)
                pts = _simplify(pts)
                if len(pts) < 2 or not any(_crosses_map(a, b) for a, b in zip(pts, pts[1:])):
                    continue
                isobars.append({"p": level, "pts": [v for p in pts for v in p]})

    marks = []
    for kind, r, c, v in centres(fine, radius=3 * UPSAMPLE // 2 + 1):
        x, y = to_px(r, c)
        if 6 <= x <= MAP_W - 6 and 8 <= y <= MAP_H - 8:
            marks.append([kind, int(round(x)), int(round(y)), int(round(v))])
    marks = sorted(marks, key=lambda m: abs(m[3] - 1013), reverse=True)[:3]

    out: Dict[str, Any] = {"w": MAP_W, "h": MAP_H, "label": label, "isobars": isobars, "centres": marks}
    if home:
        hx, hy = project(home[1], home[0])
        out["home"] = [int(round(hx)), int(round(hy))]
    return out


def rain_spans(get_tile: Callable[[int, int], Optional[bytes]]) -> List[List[int]]:
    """Radar over the map as runs [y, x0, x1, level, ...]. ``get_tile(x, y)`` gives a zoom 7 tile's PNG."""
    tiles: Dict[Tuple[int, int], List[Tuple[int, int, int, int]]] = {}
    rain = []
    for y in range(MAP_H):
        out, run = [y], None  # run is [x0, x1, level]
        for x in range(MAP_W):
            lon, lat = unproject(x + 0.5, y + 0.5)
            px, py = radar.pixel(lat, lon)
            t = (px // radar.TILE, py // radar.TILE)
            if t not in tiles:
                body = get_tile(*t)
                if body is None:
                    raise ValueError("too many radar requests, trying again soon")
                w, h, tiles[t] = radar.decode_png(body)
                if (w, h) != (radar.TILE, radar.TILE):
                    raise ValueError("unexpected tile size")
            level = radar.strength(tiles[t][py % radar.TILE * radar.TILE + px % radar.TILE])
            if run and level == run[2]:
                run[1] = x
                continue
            if run and run[2]:
                out += run
            run = [x, x, level]
        if run and run[2]:
            out += run
        if len(out) > 1:
            rain.append(out)
    return rain


def map_frame(
    frame: int,
    get_json: Callable[[str], Any],
    home: Optional[Tuple[float, float]] = None,
    now: Optional[float] = None,
    rain: Optional[Callable[[], Tuple[int, List[List[int]]]]] = None,
) -> Dict[str, Any]:
    """The reply for GET /api/map?f=N. Frame 0 also carries the latest rain radar, when ``rain`` gives
    (time, runs): "rain" runs [y, x0, x1, level, ...] and "radarTime"."""
    now = now or time.time()
    frame = max(0, min(len(FRAMES) - 1, frame))
    error = ""
    if now - _grid["at"] > REFRESH_S or _grid["values"] is None:
        try:
            fetch_grid(get_json)
        except Exception as exc:  # noqa: BLE001 - keep the old grid, say why
            error = f"Pressure forecast unavailable: {exc}"[:120]
    hours, name = FRAMES[frame]
    ts = now + hours * 3600
    when = datetime.fromtimestamp(ts).strftime("%a %H:00")
    grid = grid_at(ts)
    if grid is None:
        out: Dict[str, Any] = {"w": MAP_W, "h": MAP_H, "label": name, "isobars": [], "centres": []}
    else:
        out = build_frame(grid, f"{name}, {when}" if hours else f"Now, {when}", home)
    if frame == 0 and rain is not None:
        try:
            out["radarTime"], out["rain"] = rain()
            out["radarLabel"] = "Radar " + datetime.fromtimestamp(out["radarTime"]).strftime("%H:%M")
        except Exception as exc:  # noqa: BLE001 - the map still works without it
            out["radarError"] = f"Radar unavailable: {exc}"[:100]
    if grid is not None:
        out["fronts"] = fronts_at(ts)
    layers = static_layers()
    out.update(f=frame, frames=[f[1] for f in FRAMES], coast=layers["coast"], land=layers["land"], error=error)
    return out


ANIM_STEP_MIN = 30  # minutes between frames: fronts cross this small map in about half a day
ANIM_HOURS = 48
_frames: Dict[Any, Dict[str, Any]] = {}  # (grid time, frame time) -> frame, so each is worked out once


def anim_frames(get_json: Callable[[str], Any], now: Optional[float] = None) -> Dict[str, Any]:
    """The reply for GET /api/map/anim: isobars, highs/lows and estimated fronts every
    half hour from this hour to +48 h (blended between forecast hours), for a display to
    play over its land/coast/radar layers."""
    now = now or time.time()
    error = ""
    if now - _grid["at"] > REFRESH_S or _grid["values"] is None:
        try:
            fetch_grid(get_json)
        except Exception as exc:  # noqa: BLE001 - keep the old grid, say why
            error = f"Pressure forecast unavailable: {exc}"[:120]
    hour0 = int(now // 3600) * 3600
    grid_key = _grid["at"]
    with _lock:
        for k in [k for k in _frames if k[0] != grid_key or k[1] < hour0]:
            del _frames[k]
    frames = []
    for m in range(0, ANIM_HOURS * 60 + 1, ANIM_STEP_MIN):
        ts = hour0 + m * 60
        key = (grid_key, ts)
        f = _frames.get(key)
        if f is None:
            grid = grid_at(ts)
            if grid is None:
                continue
            b = build_frame(grid, datetime.fromtimestamp(ts).strftime("%a %H:%M"))
            f = {"label": b["label"], "isobars": b["isobars"], "centres": b["centres"], "fronts": fronts_at(ts)}
            with _lock:
                _frames[key] = f
        frames.append({"h": m // 60, "m": m, **f, "label": "Now" if m == 0 else f["label"],
                       "fronts": list(f["fronts"])})
    _steady_fronts(frames)
    return {"step": ANIM_STEP_MIN, "frames": frames, "error": error}


def warm(get_json: Callable[[str], Any]) -> None:
    """Work the animation out ahead: fetch the grid a little before it is due, then build any
    frames not yet cached, so a strip asking for /api/map/anim gets it at once."""
    if time.time() - _grid["at"] > REFRESH_S - 15 * 60:
        fetch_grid(get_json)
    anim_frames(get_json)


def _front_near(a: Dict[str, Any], b: Dict[str, Any], px: float = 40.0) -> bool:
    """True when front @p a lies, on average, within @p px pixels of front @p b."""
    pa, pb = a["pts"], b["pts"]
    qb = [(pb[i], pb[i + 1]) for i in range(0, len(pb) - 1, 2)]
    if not qb:
        return False
    total = n = 0
    for i in range(0, len(pa) - 1, 2):
        total += min(math.hypot(pa[i] - x, pa[i + 1] - y) for x, y in qb)
        n += 1
    return n > 0 and total / n <= px


def _steady_fronts(frames: List[Dict[str, Any]]) -> None:
    """Drop fronts that appear in one frame only (the estimate can flicker on a coarse grid):
    a front stays when the frame before or after has a front near it, so the animation moves
    smoothly instead of blinking."""
    if len(frames) < 3:
        return
    kept = []
    for i, f in enumerate(frames):
        nbrs = [frames[j]["fronts"] for j in (i - 1, i + 1) if 0 <= j < len(frames)]
        kept.append([x for x in f["fronts"] if any(_front_near(x, y) for fs in nbrs for y in fs)])
    for f, k in zip(frames, kept):
        f["fronts"] = k


set_centre(*DEFAULT_CENTRE)
