"""Forecasts and reference data: Open-Meteo (Bright Sky if it is down), Met Office warnings and, with a token, Tempest's own forecast.

Open-Meteo sees the position in LATITUDE/LONGITUDE, which is kept rounded to 0.1 degree (about 10 km).
Rows are stored by the hour they START. Open-Meteo stamps rain, gusts and sunlight with the hour's END, so those
are moved back an hour here.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, timedelta

import nearby
import radar
from calc import feels_like, quantile, sat_vp, sun_times
from station import Cloud, gaps, number
from store import AIR

log = logging.getLogger("sources")
MODELS = {"ukmo_seamless": "Met Office", "ecmwf_ifs025": "ECMWF", "icon_seamless": "DWD ICON", "gfs_seamless": "NOAA GFS",
          "meteofrance_seamless": "Météo-France"}
LEADS = [1, 2, 3, 5]
HOURLY = ["temperature_2m", "relative_humidity_2m", "dew_point_2m", "apparent_temperature", "precipitation",
          "precipitation_probability", "weather_code", "cloud_cover", "pressure_msl", "wind_speed_10m", "wind_gusts_10m",
          "wind_direction_10m", "shortwave_radiation", "uv_index", "visibility", "is_day", "sunshine_duration",
          "snowfall", "et0_fao_evapotranspiration"]
BACKWARD = {"precipitation", "wind_gusts_10m", "shortwave_radiation", "sunshine_duration", "snowfall",
            "et0_fao_evapotranspiration", "precipitation_probability"}  # cover the hour before their time stamp
CLIMATE = ["temperature_2m_max", "temperature_2m_min", "temperature_2m_mean", "precipitation_sum", "wind_gusts_10m_max"]
DAYS = 14  # of forecast
STALE = 3 * 3600  # a forecast older than this is replaced by the backup, until a new one comes
LEVELS = ["red", "amber", "yellow", ""]


def fetch(url, params=None, timeout=60):
    if params:
        url += "?" + urllib.parse.urlencode(params, safe=",/")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "weather-station"}),
                                    timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{urllib.parse.urlsplit(url).hostname} answered {e.code}: {e.read(200)!r}") from None


def read_warning(title: str, text: str, link: str) -> dict:
    """A Met Office warning, with its colour and type read from a title such as
    "Yellow warning of rain affecting North West England". The colour is empty if it can't be read."""
    first = title.split(" ", 1)[0].lower()
    kind = re.search(r"warning of (.+?)(?: affecting |$)", title, re.IGNORECASE)
    return {"title": title, "text": text, "link": link if link.startswith("https://www.metoffice.gov.uk/") else "",
            "level": first if first in LEVELS else "", "kind": kind[1].lower() if kind else ""}


def order(items: list[dict]) -> list[dict]:
    """Worst first."""
    return sorted(items, key=lambda w: LEVELS.index(w["level"]))


def shift_back(hourly: dict, names) -> dict:
    """Move end-of-hour columns to the start of their hour. The last row is dropped, having nothing to move in."""
    out = {}
    for k, v in hourly.items():
        out[k] = v[1:] if k in names else v[:-1]
    return out


def bright_sky(rows: list[dict], cfg) -> dict:
    """Bright Sky's hours with Open-Meteo's names and units, each by the hour it starts. What it lacks is None."""
    out = {k: [] for k in ["time", *HOURLY]}
    suns: dict[date, tuple] = {}

    def less(v, by, scale=1):
        return None if v is None else round((v - by) * scale, 1)

    for w in rows:
        at = datetime.fromisoformat(w["timestamp"])
        ts, temp, dew, wind = int(at.timestamp()), less(w["temperature"], 273.15), less(w["dew_point"], 273.15), w["wind_speed"]
        if at.date() not in suns:
            suns[at.date()] = sun_times(at.date(), cfg.lat, cfg.lon)
        rise, sset = suns[at.date()]
        rh = w["relative_humidity"]
        if rh is None and temp is not None and dew is not None:
            rh = min(100, round(100 * sat_vp(dew) / sat_vp(temp)))
        rain, cloud, icon = w["precipitation"], w["cloud_cover"], w["icon"] or ""
        if icon in ("thunderstorm", "hail"):
            code = 95
        elif icon in ("snow", "sleet"):
            code = 73 if icon == "snow" else 66
        elif rain is not None and rain >= 0.1:
            code = 61 if rain < 1 else 63 if rain < 4 else 65
        elif icon == "fog":
            code = 45
        else:
            code = None if cloud is None else 0 if cloud < 15 else 1 if cloud < 35 else 2 if cloud < 75 else 3
        row = {"time": ts, "temperature_2m": temp, "relative_humidity_2m": rh, "dew_point_2m": dew,
               "apparent_temperature": None if None in (temp, rh, wind) else round(feels_like(temp, rh, wind), 1),
               "precipitation": rain, "precipitation_probability": w["precipitation_probability"], "weather_code": code,
               "cloud_cover": cloud, "pressure_msl": less(w["pressure_msl"], 0, 0.01), "wind_speed_10m": wind,
               "wind_gusts_10m": w["wind_gust_speed"], "wind_direction_10m": w["wind_direction"],
               "shortwave_radiation": less(w["solar"], 0, 1 / 3600), "visibility": w["visibility"],
               "is_day": int(bool(rise and rise <= ts < sset)), "sunshine_duration": w["sunshine"]}
        for k in out:
            out[k].append(row.get(k))
    return shift_back(out, BACKWARD)


class Sources(threading.Thread):
    def __init__(self, store, cfg, listener):
        super().__init__(name="sources", daemon=True)
        self.store, self.cfg, self.listener = store, cfg, listener
        self.cloud = Cloud(cfg.token) if cfg.token else None
        self.state: dict[str, dict] = {}
        self.pictures: dict[int, bytes] = {}  # recent radar around the station, by time
        self.tiles = radar.Tiles(lambda url: fetch(url, timeout=20), self.shown)
        self.jobs = [("forecast", 1800, self.forecast), ("backup", 900, self.backup), ("models", 3600, self.models), ("nowcast", 900, self.nowcast),
                     ("radar", 240, self.radar),
                     ("air", 3600, self.air), ("ensemble", 6 * 3600, self.ensemble), ("past", 12 * 3600, self.past),
                     ("climate", 30 * 86400, self.climate), ("recent", 86400, self.recent),
                     ("sites", 7 * 86400, self.sites), ("nearby", 3600, self.nearby)]
        if cfg.warnings_region:
            self.jobs.insert(0, ("warnings", 600, self.warnings))
        if self.cloud:
            self.jobs += [("tempest_forecast", 1800, self.tempest_forecast), ("gaps", 3600, self.fill)]

    def run(self):
        due = {}
        for name, every, _ in self.jobs:
            at = self.store.get("done:" + name)[1]
            due[name] = at + every if at else 0
        fails = {}
        while True:
            for name, every, job in self.jobs:
                if time.time() < due[name]:
                    continue
                try:
                    job()
                    self.store.put("done:" + name, True)
                    self.state[name] = {"ok": True, "at": int(time.time())}
                    due[name], fails[name] = time.time() + every, 0
                except Exception as e:  # any source can be down; the rest carry on
                    fails[name] = fails.get(name, 0) + 1
                    wait = min(every, 120 * 2 ** min(fails[name], 6))
                    self.state[name] = {"ok": False, "at": int(time.time()), "error": str(e)[:200]}
                    log.warning("%s failed, trying again in %d s: %s", name, wait, e)
                    due[name] = time.time() + wait
            time.sleep(5)

    def status(self):
        out = []
        for name, every, _ in self.jobs:
            s = self.state.get(name, {})
            out.append({"name": name, "every": every, "ok": s.get("ok"), "error": s.get("error"),
                        "at": self.store.get("done:" + name)[1]})
        return out

    def om(self, host, path="/v1/forecast", **params):
        body = json.loads(fetch(f"https://{host}.open-meteo.com{path}", {
            "latitude": self.cfg.lat, "longitude": self.cfg.lon, "timeformat": "unixtime", "wind_speed_unit": "ms",
            **params}))
        if body.get("error"):
            raise RuntimeError(body.get("reason"))
        return body

    # ---- current forecasts
    def forecast(self):
        h = self.om("api", hourly=",".join(HOURLY), forecast_days=DAYS + 1, past_days=7)["hourly"]
        self.store.put("forecast", shift_back(h, BACKWARD))

    def backup(self):
        """Another forecast, from Bright Sky, but only while Open-Meteo's is old."""
        now = time.time()
        if now - (self.store.get("forecast")[1] or 0) < STALE or now - (self.store.get("backup")[1] or 0) < 3600:
            return
        today = datetime.now(UTC).date()
        body = json.loads(fetch("https://api.brightsky.dev/weather", {
            "lat": self.cfg.lat, "lon": self.cfg.lon, "date": today.isoformat(), "units": "si",
            "last_date": (today + timedelta(days=DAYS)).isoformat()}))
        self.store.put("backup", bright_sky(body["weather"], self.cfg))
        log.info("Open-Meteo's forecast is old, so Bright Sky's is used for now")

    def models(self):
        v = ["temperature_2m", "precipitation", "wind_speed_10m", "wind_gusts_10m"]
        h = self.om("api", hourly=",".join(v), models=",".join(MODELS), forecast_days=DAYS + 1, past_days=1)["hourly"]
        back = {f"{x}_{m}" for x in ("precipitation", "wind_gusts_10m") for m in MODELS}
        self.store.put("models", shift_back(h, back))

    def nowcast(self):
        # Stamped with the end of each quarter hour.
        m = self.om("api", minutely_15="precipitation", forecast_minutely_15=17)["minutely_15"]
        self.store.put("nowcast", {"time": [t - 900 for t in m["time"]], "rain": m["precipitation"]})

    def radar(self):
        maps = json.loads(fetch(radar.API, timeout=30))
        host, past = str(maps["host"]), maps["radar"]["past"]
        if not re.fullmatch(r"https://[a-z0-9.-]+\.rainviewer\.com", host):
            raise RuntimeError("unexpected radar address")
        past = [{"ts": int(f["time"]), "path": f["path"]} for f in past if re.fullmatch(r"/[\w/.-]+", str(f["path"]))]
        if not past:
            raise RuntimeError("no radar pictures")
        old = self.store.get("radar")[0]
        if self.pictures and old and old["ts"] == past[-1]["ts"]:
            return
        lat, lon = self.cfg.here
        for f in past[-4:]:
            if f["ts"] not in self.pictures:
                base = f"{host}{f['path']}/{radar.TILE}/{radar.ZOOM}"
                self.pictures[f["ts"]] = radar.grid(lambda x, y, base=base: fetch(f"{base}/{x}/{y}/2/0_0.png", timeout=30), lat, lon)
        self.pictures = {f["ts"]: self.pictures[f["ts"]] for f in past[-4:]}
        self.store.put("radar", {**radar.read(sorted(self.pictures.items()), lat), "host": host, "frames": past[-7:]})

    def shown(self):
        """The radar pictures on the map: the last hour."""
        d = self.store.get("radar")[0] or {}
        return d.get("host"), {f["ts"]: f["path"] for f in d.get("frames") or []}

    def air(self):
        past = 7 if self.store.get("air_history")[0] else 92  # once, to have something to compare with
        h = self.om("air-quality-api", "/v1/air-quality", hourly=",".join(AIR), forecast_days=5, past_days=past)["hourly"]
        self.store.add_air(h, int(time.time()))
        self.store.put("air_history", True)
        skip = (past - 1) * 24  # the pages only need yesterday onwards; the rest is there to fill gaps in the history
        self.store.put("air", {k: v[skip:] for k, v in h.items()})

    # ---- real measurements nearby
    def sites(self):
        """Which airports, rain gauges and air monitors are nearest. If one list fails, the places already known are kept."""
        old, out, wrong = self.store.get("sites")[0] or [], [], []
        for kind, find in (("weather", lambda: nearby.airports(fetch, self.cfg.here)),
                           ("rain", lambda: nearby.gauges(fetch, self.cfg.here, (self.cfg.lat, self.cfg.lon))),
                           ("air", lambda: nearby.monitors(fetch, self.cfg.here))):
            try:
                out += find()
            except Exception as e:  # each is a separate service
                wrong.append(f"{kind}: {e}")
                out += [s for s in old if s["kind"] == kind]
        self.store.put("sites", out)
        if wrong:
            raise RuntimeError("; ".join(wrong))

    def nearby(self):
        """New readings from each place, and the last two days again as late ones arrive and others are corrected."""
        now, wrong = int(time.time()), []
        sites = self.store.get("sites")[0] or []
        last = {r["site"]: r["b"] for r in self.store.q("SELECT site, MAX(ts) AS b FROM near GROUP BY site")}

        def since(ids):
            return max(now - self.cfg.score_days * 86400, min(last.get(i, 0) for i in ids) - 2 * 86400)

        flying = [s["id"] for s in sites if s["kind"] == "weather"]
        jobs = [("airports", lambda: nearby.weather(fetch, flying, since(flying), now))] if flying else []
        for s in sites:
            if s["kind"] == "rain":
                jobs.append((s["name"], lambda s=s: nearby.rain(fetch, s["id"], since([s["id"]]), now)))
            elif s["kind"] == "air":
                jobs.append((s["name"], lambda s=s: nearby.air(fetch, s, since([s["id"]]), now)))
        for name, job in jobs:
            try:
                self.store.add_near(job())
            except Exception as e:  # the others may still answer
                wrong.append(f"{name}: {e}")
        if wrong:
            raise RuntimeError("; ".join(wrong))

    def ensemble(self):
        d = self.om("ensemble-api", "/v1/ensemble", models="ecmwf_ifs025", forecast_days=DAYS, timezone=self.cfg.tz_name,
                    timeformat="iso8601", daily="temperature_2m_max,temperature_2m_min,precipitation_sum")["daily"]
        out = []
        for i, day in enumerate(d["time"]):
            row = {"d": day}
            for k, name in (("temperature_2m_max", "max"), ("temperature_2m_min", "min"), ("precipitation_sum", "rain")):
                vals = [v[i] for c, v in d.items() if c.startswith(k) and v[i] is not None]
                row[name] = [quantile(vals, q) for q in (0.1, 0.5, 0.9)] if vals else None
                if name == "rain" and vals:
                    row["p_wet"] = round(100 * sum(v >= 1 for v in vals) / len(vals))
                    row["members"] = len(vals)
            out.append(row)
        self.store.put("ensemble", out)

    def warnings(self):
        root = ET.fromstring(fetch("https://www.metoffice.gov.uk/public/data/PWSCache/WarningsRSS/Region/"
                                   + self.cfg.warnings_region, timeout=30))
        out = []
        for it in root.iter("item"):
            out.append(read_warning(*((it.findtext(k) or "").strip() for k in ("title", "description", "link"))))
        self.store.log_warnings(self.cfg.warnings_region, out, int(time.time()), self.store.get("warnings")[1])
        if not self.store.get("warnings_since")[1]:
            self.store.put("warnings_since", True)  # when collecting began
        self.store.put("warnings", {"region": (root.findtext("channel/title") or "").strip(), "items": order(out)})

    # ---- past forecasts, to score against the station
    def past(self):
        first = self.store.one("SELECT MIN(ts) AS t FROM hourly")["t"]
        if not first:
            raise RuntimeError("no station history yet")
        today = datetime.now(UTC).date()
        have = self.store.one("SELECT MIN(ts) AS a, MAX(ts) AS b FROM fc WHERE model != 'tempest'")
        oldest = max(datetime.fromtimestamp(first, UTC).date(), today - timedelta(days=self.cfg.score_days))
        if not have["b"] or have["a"] > datetime(oldest.year, oldest.month, oldest.day, tzinfo=UTC).timestamp() + 86400:
            start = oldest
        else:
            start = datetime.fromtimestamp(have["b"], UTC).date() - timedelta(days=2)
        while start <= today:
            end = min(start + timedelta(days=29), today)
            self.past_range(start, end)
            start = end + timedelta(days=1)
            if start <= today:
                time.sleep(10)

    def past_range(self, start: date, end: date):
        names = {"temp": "temperature_2m", "rain": "precipitation", "wind": "wind_speed_10m", "gust": "wind_gusts_10m"}
        # A day more at the end, because the last hour needs the stamp after it.
        stop = min(end + timedelta(days=1), datetime.now(UTC).date() + timedelta(days=1))
        h = self.om("previous-runs-api", models=",".join(MODELS), start_date=start.isoformat(), end_date=stop.isoformat(),
                    hourly=",".join(f"{v}_previous_day{n}" for v in names.values() for n in LEADS))["hourly"]
        rows, ts = [], h["time"]
        for m in MODELS:
            for lead in LEADS:
                c = {k: h.get(f"{v}_previous_day{lead}_{m}") or [None] * len(ts) for k, v in names.items()}
                for i in range(len(ts) - 1):
                    def mid(k):
                        a, b = c[k][i], c[k][i + 1]
                        return None if a is None or b is None else round((a + b) / 2, 2)
                    row = (mid("temp"), c["rain"][i + 1], mid("wind"), c["gust"][i + 1])
                    if any(x is not None for x in row):
                        rows.append((ts[i], m, lead, *row))
        self.store.add_fc(rows)
        log.info("Past forecasts %s to %s: %d rows", start, end, len(rows))

    # ---- thirty-year averages (ERA5)
    def climate(self):
        out = {"time": [], **{k: [] for k in CLIMATE}}
        for y in range(1991, 2021, 5):
            d = self.om("archive-api", "/v1/archive", start_date=f"{y}-01-01", end_date=f"{y + 4}-12-31",
                        timezone=self.cfg.tz_name, timeformat="iso8601", daily=",".join(CLIMATE))["daily"]
            for k in out:
                out[k] += d[k]
            time.sleep(15)  # each request counts as many against the free limit
        self.store.put("climate", out)

    def recent(self):
        """The same reanalysis for the days the station has covered, to see how the two differ."""
        first = self.store.one("SELECT MIN(ts) AS t FROM hourly")["t"]
        if not first:
            raise RuntimeError("no station history yet")
        end = datetime.now(UTC).date() - timedelta(days=6)
        start = max(datetime.fromtimestamp(first, UTC).date(), end - timedelta(days=730))
        if start < end:
            self.store.put("recent", self.om("archive-api", "/v1/archive", start_date=start.isoformat(),
                                             end_date=end.isoformat(), timezone=self.cfg.tz_name, timeformat="iso8601",
                                             daily=",".join(CLIMATE))["daily"])

    # ---- Tempest's servers (token only)
    def _ready(self):
        if not self.cloud.device:
            self.cloud.discover(self.listener.serial)

    def tempest_forecast(self):
        self._ready()
        rows, now = [], time.time()
        for h in self.cloud.forecast():
            if number(h.get("time")) and number(h.get("air_temperature")):
                rows.append({"ts": int(h["time"]), "temp": h["air_temperature"], "rain": h.get("precip"),
                             "pop": h.get("precip_probability"), "wind": h.get("wind_avg"), "gust": h.get("wind_gust")})
        if not rows:
            raise RuntimeError("no hourly forecast in the answer")
        self.store.put("tempest_forecast", rows)
        # Keep what was forecast N days ahead; later runs overwrite it until the hour is closer than that.
        self.store.add_fc([(r["ts"], "tempest", n, r["temp"], r["rain"], r["wind"], r["gust"])
                           for r in rows for n in LEADS if n * 86400 <= r["ts"] - now < n * 86400 + 7200])

    def fill(self):
        """Fetch minutes the broadcasts missed, then work back through the station's whole history."""
        self._ready()
        now = int(time.time())
        begin = self.cloud.created or now - 365 * 86400
        seen, _ = self.store.get("filled")
        seen = set(seen or [])  # days already asked for, so a real outage isn't fetched for ever
        for day in reversed(gaps(self.store, int(begin), now - 600)):
            if day in seen:
                continue
            self.store.add_obs(self.cloud.observations(day, min(day + 86399, now)))
            if day < now - 2 * 86400:
                seen.add(day)
                if len(seen) % 20 == 0:
                    self.store.put("filled", sorted(seen))
            time.sleep(1.5)
        self.store.put("filled", sorted(seen))
