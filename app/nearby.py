"""Real measurements nearby, to compare with the station and the forecasts.

Weather comes from airports (Iowa Environmental Mesonet, worldwide), rain from Environment Agency gauges (England) and air
quality from the government's monitors (UK-AIR). None needs a key. The airport and monitor lists are fetched whole and
searched here; only the gauge search sends a position, and that one is rounded.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

REACH = {"weather": 60, "rain": 25, "air": 40}  # km
KEEP = {"weather": 3, "rain": 3, "air": 3}      # places of each kind
IEM = "https://mesonet.agron.iastate.edu"
EA = "https://environment.data.gov.uk/hydrology"
UKAIR = "https://uk-air.defra.gov.uk/sos-ukair/api/v1/timeseries"
POLLUTANTS = {"5": "pm10", "6001": "pm2_5", "7": "ozone", "8": "nitrogen_dioxide", "38": "nitrogen_monoxide",
              "1": "sulphur_dioxide", "10": "carbon_monoxide"}


def km(a, b) -> float:
    (la, lo), (lb, lp) = a, b
    x = math.radians(lp - lo) * math.cos(math.radians((la + lb) / 2))
    return 6371 * math.hypot(x, math.radians(lb - la))


def _near(rows, kind):
    rows = sorted((r for r in rows if r["km"] <= REACH[kind]), key=lambda r: r["km"])
    return [{**r, "kind": kind, "km": round(r["km"])} for r in rows]


# ---- finding places
def airports(get, here):
    out = []
    for f in json.loads(get(f"{IEM}/geojson/network/AZOS.geojson"))["features"]:
        p, (lon, lat) = f["properties"], f["geometry"]["coordinates"][:2]
        if not p.get("archive_end") and re.fullmatch(r"\w{3,4}", f["id"]):
            out.append({"id": f["id"], "name": p.get("sname") or f["id"], "elevation": p.get("elevation"), "km": km(here, (lat, lon))})
    out = _near(out, "weather")[:8]
    if not out:
        return out
    now = time.time()
    got = defaultdict(int)
    for site, _, field, _ in weather(get, [s["id"] for s in out], now - 7 * 86400, now):
        got[site] += field == "temp"
    # Many close at night, which would skew an average, so the nearest one that reports round the clock is always kept.
    out = [{**s, "round": got[s["id"]] >= 150} for s in out if got[s["id"]]]
    always = next((s for s in out if s["round"]), None)
    keep = out[:KEEP["weather"]]
    return keep if always is None or always in keep else [*keep[:-1], always]


def gauges(get, here, rounded):
    q = urlencode({"observedProperty": "rainfall", "lat": rounded[0], "long": rounded[1], "dist": REACH["rain"] + 8, "_limit": 200})
    rows = [{"id": s["notation"], "name": str(s.get("label") or s["notation"]), "km": km(here, (s["lat"], s["long"]))}
            for s in json.loads(get(f"{EA}/id/stations?{q}"))["items"]
            if isinstance(s.get("lat"), int | float) and isinstance(s.get("long"), int | float) and re.fullmatch(r"[\w-]+", s["notation"])]
    out = []
    for s in _near(rows, "rain")[:10]:  # some are listed as active but send nothing
        try:
            if rain(get, s["id"], time.time() - 2 * 86400, time.time()):
                out.append(s)
        except (RuntimeError, OSError):
            continue
        if len(out) == KEEP["rain"]:
            break
    return out


def monitors(get, here):
    sites = {}
    for t in json.loads(get(f"{UKAIR}?expanded=true")):
        at = ((t.get("station") or {}).get("geometry") or {}).get("coordinates") or []
        m = re.search(r"/pollutant/(\d+) \S+ - (.+?)-[^-]*\(a", t.get("label", ""))
        live = ((t.get("lastValue") or {}).get("timestamp") or 0) / 1000 > time.time() - 3 * 86400
        if not live or not m or m[1] not in POLLUTANTS or not all(isinstance(x, int | float) for x in at[:2]) or len(at) < 2:
            continue
        s = sites.setdefault(m[2], {"id": "air:" + m[2], "name": m[2], "km": km(here, at[:2]), "series": {}})
        s["series"][POLLUTANTS[m[1]]] = [str(t["id"]), 1000 if t.get("uom") == "mg.m-3" else 1]  # all kept in µg/m³
    return _near(sites.values(), "air")[:KEEP["air"]]


# ---- their readings, as (hour's start, field, value)
def weather(get, ids, start, end):
    a, b = datetime.fromtimestamp(start, UTC), datetime.fromtimestamp(end, UTC) + timedelta(days=1)
    q = [*(("station", i) for i in ids), *(("data", k) for k in ("tmpc", "dwpc", "relh", "drct", "sknt", "alti")),
         ("year1", a.year), ("month1", a.month), ("day1", a.day), ("year2", b.year), ("month2", b.month), ("day2", b.day),
         ("tz", "Etc/UTC"), ("format", "onlycomma"), ("latlon", "no"), ("missing", "empty"), ("trace", "0.0001"),
         ("report_type", 3), ("report_type", 4)]
    text = get(f"{IEM}/cgi-bin/request/asos.py?{urlencode(q)}").decode()
    if not text.startswith("station,"):
        raise RuntimeError("no airport readings: " + text[:80])
    sums = defaultdict(list)
    for r in csv.DictReader(io.StringIO(text)):
        ts = int(datetime.fromisoformat(r["valid"]).replace(tzinfo=UTC).timestamp()) // 3600 * 3600
        for name, k, scale in (("tmpc", "temp", 1), ("relh", "rh", 1), ("sknt", "wind", 0.514444), ("alti", "pres", 33.8639)):
            if r[name]:
                sums[r["station"], ts, k].append(float(r[name]) * scale)
    return [(site, ts, k, round(sum(v) / len(v), 2)) for (site, ts, k), v in sums.items()]


def rain(get, site, start, end):
    """Quarter hours, stamped with their end, added up. An hour with one missing is left out."""
    q = urlencode({"mineq-date": f"{datetime.fromtimestamp(start, UTC):%Y-%m-%d}", "max-date": f"{datetime.fromtimestamp(end, UTC) + timedelta(days=1):%Y-%m-%d}",
                   "_limit": 20000})
    hours = defaultdict(dict)
    for x in json.loads(get(f"{EA}/id/measures/{site}-rainfall-t-900-mm-qualified/readings?{q}"))["items"]:
        if isinstance(x.get("value"), int | float) and 0 <= x["value"] < 60:
            ts = int(datetime.fromisoformat(x["dateTime"]).replace(tzinfo=UTC).timestamp()) - 900
            hours[ts // 3600 * 3600][ts] = x["value"]
    return [(site, ts, "rain", round(sum(v.values()), 2)) for ts, v in hours.items() if len(v) == 4]


def air(get, site, start, end):
    out = []
    for k, (series, scale) in site["series"].items():
        span = f"P{max(1, math.ceil((end - start) / 86400))}D/{datetime.fromtimestamp(end, UTC):%Y-%m-%dT%H:00:00Z}"
        for x in json.loads(get(f"{UKAIR}/{series}/getData?timespan={span}"))["values"]:
            if isinstance(x["value"], int | float) and x["value"] > -20:  # -99 is missing
                out.append((site["id"], int(x["timestamp"] / 1000) - 3600, k, round(max(0, x["value"]) * scale, 2)))
    return out


# ---- comparing
FIELDS = [("temp", "Temperature", "°C"), ("rh", "Humidity", "%"), ("pres", "Pressure", "hPa"), ("wind", "Wind", "m/s")]


def _avg(v):
    return sum(v) / len(v) if v else None


def _r(v, n=2):
    return None if v is None else round(v, n)


def score(pairs):
    """(ours, theirs) pairs: averages, usual difference and typical size of it."""
    n = len(pairs)
    if n < 24:
        return None
    return {"hours": n, "mine": _r(_avg([a for a, _ in pairs])), "theirs": _r(_avg([b for _, b in pairs])),
            "bias": _r(_avg([a - b for a, b in pairs])), "mae": _r(_avg([abs(a - b) for a, b in pairs]))}


def compare(sites, near, mine, forecast, modelled, elevation, day):
    """The daily or hourly series use one airport, the nearest that reports round the clock. ``near`` is {(site, field): {ts: value}}, ``mine`` and ``forecast`` {ts: {field: value}}, ``modelled`` {ts: air row}.
    ``day`` gives the start of a time's day when the series should be daily, or is None for hourly."""
    out = {"sites": [{k: s.get(k) for k in ("id", "kind", "name", "km", "elevation", "round")} for s in sites], "weather": [], "air": []}
    airports_, gauges_ = ([s for s in sites if s["kind"] == k] for k in ("weather", "rain"))

    main = next((s for s in airports_ if s.get("round")), airports_[0] if airports_ else None)
    out["main"] = main and main["id"]

    def lift(s, k):  # air cools by about 6.5 degrees a kilometre, so airports are moved to the station's height
        return (s["elevation"] - elevation) * 0.0065 if k == "temp" and s.get("elevation") is not None and elevation else 0

    def series(cols, add=False):
        groups = defaultdict(lambda: [[] for _ in cols])
        for i, c in enumerate(cols):
            for t, v in c.items():
                if v is not None:
                    groups[day(t) if day else t][i].append(v)
        fold = (lambda v: sum(v) if v else None) if add else _avg
        return [[t, *(_r(fold(v)) for v in g)] for t, g in sorted(groups.items())]

    for k, name, unit in FIELDS:
        got = {s["id"]: {t: v + lift(s, k) for t, v in near.get((s["id"], k), {}).items()} for s in airports_}
        ours = {t: x[k] for t, x in mine.items() if x[k] is not None}
        ahead = {t: x[k] for t, x in forecast.items() if x.get(k) is not None}
        out["weather"].append({
            "key": k, "name": name, "unit": unit,
            "sites": [{"id": i, **sc} for i, v in got.items() if (sc := score([(ours[t], x) for t, x in v.items() if t in ours]))],
            "forecast": score([(ours[t], x) for t, x in ahead.items() if t in ours]),
            "series": series([ours, got.get(out["main"], {}), ahead])})

    ours = {t: x["rain"] for t, x in mine.items() if x["rain"] is not None}
    got = {s["id"]: near.get((s["id"], "rain"), {}) for s in gauges_}
    ahead = {t: x["rain"] for t, x in forecast.items() if x.get("rain") is not None}
    rows = []
    for i, v in got.items():
        t = ours.keys() & v.keys()
        if len(t) >= 24:
            rows.append({"id": i, "hours": len(t), "mine": _r(sum(ours[x] for x in t), 1), "theirs": _r(sum(v[x] for x in t), 1)})
    # Only hours that everything has, so that running totals can be compared
    shared = set(ours).intersection(*(v for v in got.values() if v), *([ahead] if ahead else []))
    shown = [i for i, v in got.items() if v]
    out["rain"] = {"sites": rows, "columns": shown, "hours": len(shared),
                   "series": series([{t: c[t] for t in shared} for c in (ours, ahead or dict.fromkeys(shared), *(got[i] for i in shown))], add=True)}

    for k in POLLUTANTS.values():
        for s in sites:  # nearest first
            v = near.get((s["id"], k)) if s["kind"] == "air" else None
            if v:
                model = {t: x[k] for t, x in modelled.items() if x[k] is not None}
                last = max(v)
                out["air"].append({"key": k, "site": s["id"], "at": last, "now": v[last], "model": score([(model[t], x) for t, x in v.items() if t in model]),
                                   "series": series([v, model])})
                break
    return out
