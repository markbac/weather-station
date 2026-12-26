"""Cut Natural Earth's 10 m land outlines down to the LumaStrip's local map.

Natural Earth is public domain (https://www.naturalearthdata.com/). Run once
with the position from .env, and again if it moves a long way:

    python tools/make_coast.py ne_10m_land.geojson 51.5 -0.1

It writes data/map_coast.json (copy it to the data folder of the machine that
runs Weather Station, then restart it): every land outline (closed
loop of [lon, lat]) that reaches the area around the centre, kept whole so
app/pressure_map.py can fill the land, simplified to about a third of a pixel.
"""

import json
import sys
from pathlib import Path

TOL = 0.004  # degrees; a strip pixel is about 0.012 degrees of latitude


def simplify(pts, tol):
    """Douglas-Peucker."""
    if len(pts) > 3 and pts[0] == pts[-1]:
        # A closed loop: split it at the point farthest from the start, or it collapses.
        far = max(range(len(pts)), key=lambda i: (pts[i][0] - pts[0][0]) ** 2 + (pts[i][1] - pts[0][1]) ** 2)
        return simplify(pts[: far + 1], tol)[:-1] + simplify(pts[far:], tol)
    if len(pts) < 3:
        return pts
    (x0, y0), (x1, y1) = pts[0], pts[-1]
    dx, dy = x1 - x0, y1 - y0
    norm = (dx * dx + dy * dy) ** 0.5 or 1e-9
    worst, idx = 0.0, 0
    for i in range(1, len(pts) - 1):
        d = abs(dy * pts[i][0] - dx * pts[i][1] + x1 * y0 - y1 * x0) / norm
        if d > worst:
            worst, idx = d, i
    if worst <= tol:
        return [pts[0], pts[-1]]
    return simplify(pts[: idx + 1], tol)[:-1] + simplify(pts[idx:], tol)


def clip_ring(ring, box):
    """Sutherland-Hodgman: clip a closed loop to a rectangle (lon0, lon1, lat0, lat1); stays closed."""
    lon0, lon1, lat0, lat1 = box
    edges = [
        (lambda p: p[0] >= lon0, lambda a, b: (lon0, a[1] + (b[1] - a[1]) * (lon0 - a[0]) / (b[0] - a[0]))),
        (lambda p: p[0] <= lon1, lambda a, b: (lon1, a[1] + (b[1] - a[1]) * (lon1 - a[0]) / (b[0] - a[0]))),
        (lambda p: p[1] >= lat0, lambda a, b: (a[0] + (b[0] - a[0]) * (lat0 - a[1]) / (b[1] - a[1]), lat0)),
        (lambda p: p[1] <= lat1, lambda a, b: (a[0] + (b[0] - a[0]) * (lat1 - a[1]) / (b[1] - a[1]), lat1)),
    ]
    pts = [tuple(p) for p in ring[:-1]]
    for inside, cut in edges:
        if not pts:
            break
        out = []
        for k, cur in enumerate(pts):
            prev = pts[k - 1]
            if inside(cur):
                if not inside(prev):
                    out.append(cut(prev, cur))
                out.append(cur)
            elif inside(prev):
                out.append(cut(prev, cur))
        pts = out
    return [list(p) for p in pts] + [list(pts[0])] if len(pts) >= 3 else []


def seg_key(a, b):
    a, b = (round(a[0], 5), round(a[1], 5)), (round(b[0], 5), round(b[1], 5))
    return (a, b) if a <= b else (b, a)


def main(src: str, lat: float, lon: float) -> None:
    box = (lon - 6, lon + 6, lat - 2, lat + 2)  # wider than the map, so nothing is missed
    data = json.loads(Path(src).read_text(encoding="utf-8"))
    raw = []
    for f in data["features"]:
        g = f["geometry"]
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        for poly in polys:
            for ring in poly:
                xs, ys = [p[0] for p in ring], [p[1] for p in ring]
                if max(xs) < box[0] or min(xs) > box[1] or max(ys) < box[2] or min(ys) > box[3]:
                    continue
                c = clip_ring(ring, box)
                if c:
                    raw.append(c)

    # Natural Earth splits big land shapes into pieces; an edge two pieces share
    # (or one along the clip box) is not coast. Count edges to find them.
    count = {}
    for r in raw:
        for a, b in zip(r, r[1:]):
            count[seg_key(a, b)] = count.get(seg_key(a, b), 0) + 1

    def on_box(a, b):
        return (a[0] == b[0] and a[0] in (box[0], box[1])) or (a[1] == b[1] and a[1] in (box[2], box[3]))

    rings, coast = [], []
    for r in raw:
        s = simplify(r, TOL)
        if len(s) >= 4:
            rings.append([[round(x, 4), round(y, 4)] for x, y in s])
        run = [r[0]]
        for a, b in zip(r, r[1:]):
            if count[seg_key(a, b)] > 1 or on_box(a, b):
                if len(run) >= 2:
                    coast.append(run)
                run = [b]
            else:
                run.append(b)
        if len(run) >= 2:
            coast.append(run)
    coast = [[[round(x, 4), round(y, 4)] for x, y in simplify(c, TOL)] for c in coast]
    dest = Path(__file__).resolve().parent.parent / "data" / "map_coast.json"
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps({"source": "Natural Earth 10m land (public domain)", "centre": [lat, lon],
                                "land": rings, "coast": coast}, separators=(",", ":")))
    print(f"{len(rings)} land shapes, {len(coast)} coast lines, "
          f"{sum(len(r) for r in rings) + sum(len(c) for c in coast)} points -> {dest} ({dest.stat().st_size} bytes)")


if __name__ == "__main__":
    main(sys.argv[1], *map(float, sys.argv[2:4]))
