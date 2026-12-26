"""Everything worked out from stored data: daily summaries, records, normals, forecast scoring and the local forecast."""

from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from datetime import date, datetime, timedelta

import nearby
from calc import (abs_humidity, clear_sky, code_info, compass, dew_point, feels_like, mean, moon, quantile, sea_level,
                  sun_times, vpd)
from sources import DAYS, LEADS, MODELS, STALE

NAMES = {**MODELS, "tempest": "Tempest"}
WET_DAY = 1.0  # mm
LEARN_DAYS = 30  # how far back corrections look
MIN_LEARN = 7  # days needed before a correction is used


def r(x, n=1):
    return None if x is None else round(x, n)


def top(vals):
    return max((v for v in vals if v is not None), default=None)


def bottom(vals):
    return min((v for v in vals if v is not None), default=None)


def mean_dir(pairs):
    """Wind direction averaged over (speed, direction) pairs, stronger winds counting for more."""
    v = [(w, math.radians(d)) for w, d in pairs if w and d is not None]
    if not v:
        return None
    return math.degrees(math.atan2(sum(w * math.sin(a) for w, a in v), sum(w * math.cos(a) for w, a in v))) % 360


class Errors(list):
    """One day's (hour, error) pairs for a model, and whether they've been learned from yet."""

    used = False


class Analysis:
    def __init__(self, store, cfg):
        self.store, self.cfg, self.tz = store, cfg, cfg.tz
        self._cache = {}

    def cached(self, name, ttl, make):
        """Recomputed when older than ``ttl`` seconds."""
        hit = self._cache.get(name)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        val = make()
        self._cache[name] = (time.time(), val)
        return val

    def local(self, ts):
        return datetime.fromtimestamp(ts, self.tz)

    def day_start(self, d: date) -> int:
        return int(datetime(d.year, d.month, d.day, tzinfo=self.tz).timestamp())

    def today(self) -> date:
        return datetime.now(self.tz).date()

    # ---- daily summaries
    def daily(self) -> list[dict]:
        return self.cached("daily", 120, self._daily)

    def _daily(self):
        groups = defaultdict(list)
        for h in self.store.hours():
            groups[self.local(h["ts"]).date()].append(h)
        return [self.summarise(d, hs) for d, hs in sorted(groups.items())]

    def summarise(self, d, hs):
        def col(k):
            return [h[k] for h in hs if h[k] is not None]

        length = (self.day_start(d + timedelta(days=1)) - self.day_start(d)) // 3600
        temps, rain, solar = col("temp"), col("rain"), col("solar")
        gust = max((h for h in hs if h["gust"] is not None), key=lambda h: h["gust"], default=None)
        return {
            "d": d.isoformat(), "hours": len(hs), "full": len(temps) >= length * 0.85,
            "max": top(col("tmax")), "min": bottom(col("tmin")), "mean": r(mean(temps), 2),
            "rain": r(sum(rain), 2) if rain else None, "rain_max_h": top(rain), "wet_hours": sum(x >= 0.1 for x in rain),
            "gust": gust["gust"] if gust else None, "gust_at": gust["ts"] if gust else None,
            "wind": r(mean(col("wind")), 2), "rh": r(mean(col("rh"))),
            "pres": r(sea_level(mean(col("pres")), self.cfg.elevation)),
            "solar": r(sum(solar) / 1000, 2) if solar else None, "uv": top(col("uv")), "strikes": int(sum(col("strikes")))}

    # ---- thirty-year normals, moved to the station by the difference seen on days both cover
    def normals(self):
        return self.cached("normals", 3600, self._normals)

    def _normals(self):
        c, _ = self.store.get("climate")
        if not c:
            return None
        recent, _ = self.store.get("recent")
        mine = {x["d"]: x for x in self.daily() if x["full"]}
        offset, n, factor, measured = {"max": 0.0, "min": 0.0}, 0, 1.0, None
        columns = (("max", "temperature_2m_max"), ("min", "temperature_2m_min"))
        if recent:
            for k, name in columns:
                diffs = [mine[d][k] - v for d, v in zip(recent["time"], recent[name], strict=False)
                         if d in mine and v is not None and mine[d][k] is not None]
                n = len(diffs)
                if n >= 30:
                    offset[k] = quantile(diffs, 0.5)
            # Gauge and reanalysis can differ a lot on the same days, so rain normals are scaled the same way.
            both = [(mine[d]["rain"], v) for d, v in zip(recent["time"], recent["precipitation_sum"], strict=False)
                    if d in mine and v is not None and mine[d]["rain"] is not None]
            if len(both) >= 60 and sum(b for _, b in both) >= 50:
                measured = [sum(a for a, _ in both), sum(b for _, b in both)]
                factor = measured[0] / measured[1]
        by_doy = defaultdict(lambda: {"max": [], "min": []})
        rain, wet = defaultdict(lambda: defaultdict(float)), defaultdict(lambda: defaultdict(int))
        for i, day in enumerate(c["time"]):
            y, m, dd = map(int, day.split("-"))
            doy = date(2000, m, dd).timetuple().tm_yday
            for k, name in columns:
                if c[name][i] is not None:
                    by_doy[doy][k].append(c[name][i] + offset[k])
            p = c["precipitation_sum"][i] or 0
            rain[m][y] += p
            wet[m][y] += p >= WET_DAY
        out = {}
        for doy in range(1, 367):
            row = {}
            for k in ("max", "min"):
                vals = [v for j in range(-7, 8) for v in by_doy[(doy - 1 + j) % 366 + 1][k]]
                row[k] = {"avg": r(mean(vals)), "p10": r(quantile(vals, 0.1)), "p90": r(quantile(vals, 0.9)),
                          "lo": r(min(vals)), "hi": r(max(vals))}
            out[doy] = row
        return {"doy": out, "offset": {k: r(v) for k, v in offset.items()}, "overlap": n,
                "rain": {m: r(mean(v.values()) * factor) for m, v in rain.items()}, "rain_factor": r(factor, 2),
                "rain_measured": measured and [round(x) for x in measured],
                "wet": {m: r(mean(v.values())) for m, v in wet.items()}}

    def normal(self, d: date):
        n = self.normals()
        return n["doy"][date(2000, d.month, d.day).timetuple().tm_yday] if n else None

    # ---- scoring past forecasts
    def scores(self):
        return self.cached("scores", 1800, self._scores)

    def _pairs(self):
        """Station hours, and for each model and lead the forecasts for those hours."""
        obs = {h["ts"]: h for h in self.store.hours() if h["temp"] is not None}
        fc = defaultdict(dict)
        since = time.time() - self.cfg.score_days * 86400
        for x in self.store.q("SELECT * FROM fc WHERE ts>=? AND ts<?", since, time.time() - 3600):
            if x["ts"] in obs:
                fc[x["model"], x["lead"]][x["ts"]] = x
        return obs, fc

    def _scores(self):
        obs, fc = self._pairs()
        out = {"models": [], "names": NAMES}
        for m in NAMES:
            for lead in LEADS:
                rows = fc.get((m, lead), {})
                e = [x["temp"] - obs[t]["temp"] for t, x in rows.items() if x["temp"] is not None]
                if len(e) < 48:
                    continue
                s = {"model": m, "name": NAMES[m], "lead": lead, "hours": len(e), "mae": r(mean(map(abs, e)), 2),
                     "bias": r(mean(e), 2), "within2": round(100 * sum(abs(x) <= 2 for x in e) / len(e))}
                s.update(self._rain_score(rows, obs))
                for k in ("wind", "gust"):
                    p = [(x[k], obs[t][k]) for t, x in rows.items() if x[k] is not None and obs[t][k] is not None]
                    if sum(f for f, _ in p) > 0:
                        s[k + "_ratio"] = r(sum(o for _, o in p) / sum(f for f, _ in p), 2)
                out["models"].append(s)
        out["blend"], out["weekly"] = self._backtest(obs, fc)
        out["corrections"] = self._corrections(obs, fc)
        out["wind"] = self._wind_ratio(out["models"])
        return out

    def _rain_score(self, rows, obs):
        days = defaultdict(lambda: [0.0, 0.0, 0])
        for t, x in rows.items():
            if x["rain"] is not None and obs[t]["rain"] is not None:
                d = days[self.local(t).date()]
                d[0] += x["rain"]
                d[1] += obs[t]["rain"]
                d[2] += 1
        full = [(f, o) for f, o, n in days.values() if n >= 20]
        if not full:
            return {}
        false = sum(f >= WET_DAY > o for f, o in full)
        miss = sum(o >= WET_DAY > f for f, o in full)
        return {"rain_days": len(full), "rain_hit": sum(f >= WET_DAY and o >= WET_DAY for f, o in full),
                "rain_false": false, "rain_miss": miss,
                "rain_right": round(100 * (len(full) - false - miss) / len(full)),
                "rain_total_fc": r(sum(f for f, _ in full)), "rain_total_obs": r(sum(o for _, o in full))}

    @staticmethod
    def _bias(sums):
        """Error by hour of day from [sum, count] per hour: smoothed over neighbouring hours and pulled towards zero
        when there is little to go on."""
        out = []
        for h in range(24):
            s = n = 0.0
            for j, w in ((-2, .5), (-1, 1), (0, 1), (1, 1), (2, .5)):
                a, b = sums[(h + j) % 24]
                s, n = s + a * w, n + b * w
            out.append(s / (n + 8))
        return out

    def _learn(self, pairs):
        """(bias by hour, weight) from a list of (hour, error), or None with too little to learn from."""
        if len(pairs) < MIN_LEARN * 20:
            return None
        sums = [[0.0, 0] for _ in range(24)]
        for h, e in pairs:
            sums[h][0] += e
            sums[h][1] += 1
        b = self._bias(sums)
        return b, 1 / max(mean([abs(e - b[h]) for h, e in pairs]), 0.2) ** 2

    def _corrections(self, obs, fc):
        since, out = time.time() - LEARN_DAYS * 86400, {}
        for m in NAMES:
            pairs = [(self.local(t).hour, x["temp"] - obs[t]["temp"]) for t, x in fc.get((m, 1), {}).items()
                     if t >= since and x["temp"] is not None]
            got = self._learn(pairs)
            if got:
                out[m] = {"bias": [r(x, 2) for x in got[0]], "weight": got[1], "hours": len(pairs)}
        total = sum(c["weight"] for c in out.values())
        for c in out.values():
            c["weight"] = r(c["weight"] / total, 3)
        return out

    def _backtest(self, obs, fc):
        """Replays the corrections day by day, each day using only what was known before it, so the accuracy shown
        for the local forecast is what it would really have achieved."""
        models = [m for m in NAMES if (m, 1) in fc]
        by_day = defaultdict(list)
        for t in obs:
            by_day[self.local(t).date()].append(t)
        window = {m: deque() for m in models}  # (day, [(hour, error)])
        weekly = defaultdict(lambda: defaultdict(list))
        local_err, raw_err, at = [], defaultdict(list), {}
        for d in sorted(by_day):
            # A forecast for day d is made during d-1, so the last day known in full is d-2.
            last, first, known = d - timedelta(days=2), d - timedelta(days=LEARN_DAYS + 1), {}
            for m in models:
                while window[m] and window[m][0][0] < first:
                    window[m].popleft()
                got = self._learn([p for day, errs in window[m] if day <= last for p in errs])
                if got:
                    known[m] = got
            week = (d - timedelta(days=d.weekday())).isoformat()
            fresh = {m: [] for m in models}
            for t in by_day[d]:
                h, o = self.local(t).hour, obs[t]["temp"]
                got = {m: fc[m, 1][t]["temp"] for m in models if t in fc[m, 1] and fc[m, 1][t]["temp"] is not None}
                for m, f in got.items():
                    fresh[m].append((h, f - o))
                use = [m for m in got if m in known]
                if len(use) < 2:
                    continue
                e = sum((got[m] - known[m][0][h]) * known[m][1] for m in use) / sum(known[m][1] for m in use) - o
                local_err.append(e)
                at[t] = e
                weekly[week]["local"].append(abs(e))
                for m in got:
                    raw_err[m].append(abs(got[m] - o))
                    weekly[week][m].append(abs(got[m] - o))
            for m in models:
                window[m].append((d, fresh[m]))
        if len(local_err) < 100:
            return None, []
        blend = {"mae": r(mean(map(abs, local_err)), 2), "bias": r(mean(local_err), 2), "hours": len(local_err),
                 "within2": round(100 * sum(abs(e) <= 2 for e in local_err) / len(local_err)),
                 "raw": {m: r(mean(v), 2) for m, v in raw_err.items()}, **self._fade(at)}
        rows = [{"week": w, **{k: r(mean(v), 2) for k, v in x.items()}} for w, x in sorted(weekly.items())
                if len(x["local"]) >= 48]
        return blend, rows

    @staticmethod
    def _fade(at):
        """How long the forecast's error at one hour lasts, so that the live reading can correct the next few hours."""
        pairs = [(e, at[t + 10800]) for t, e in at.items() if t + 10800 in at]
        spread = sum(a * a for a, _ in pairs)
        keep = min(max(sum(a * b for a, b in pairs) / spread, 0.05), 0.8) if spread else 0.05
        fade = -3 / math.log(keep)
        after = {k: [(abs(at[t + k * 3600]), abs(at[t + k * 3600] - e * math.exp(-k / fade)))
                     for t, e in at.items() if t + k * 3600 in at] for k in (1, 3, 6)}
        return {"fade": r(fade), "near": {k: [r(mean([a for a, _ in v]), 2), r(mean([b for _, b in v]), 2)]
                                          for k, v in after.items() if v}}

    def _nudge(self, hours, fade):
        """Start from what the station reads now, and let the difference fade into the forecast."""
        now = time.time()
        seen = mean([o["temp"] for o in self.store.minutes(int(now) - 900)])
        i = next((i for i, x in enumerate(hours) if x["ts"] <= now < x["ts"] + 3600), None)
        if seen is None or i is None or i + 1 >= len(hours):
            return None
        f = (now - hours[i]["ts"]) / 3600
        gap = max(-5, min(5, seen - hours[i]["temp"] * (1 - f) - hours[i + 1]["temp"] * f))
        for x in hours[i:i + 25]:
            d = gap * math.exp(-max(0, x["ts"] - now) / 3600 / fade)
            x["temp"] = r(x["temp"] + d)
            if x["feels"] is not None:
                x["feels"] = r(x["feels"] + d)
        return r(gap)

    # ---- the local forecast
    def forecast(self):
        return self.cached("forecast", 120, self._forecast)

    def _forecast(self):
        f, at = self.store.get("forecast")
        models, _ = self.store.get("models")
        other, other_at = self.store.get("backup")
        source = "open-meteo"
        if other and time.time() - (at or 0) > STALE and other_at > (at or 0):
            # The backup's hours, with the old forecast before and beyond them. The models are as old, so they are left out.
            f, at, source, models = self._join(f, other), other_at, "bright-sky", None
        if not f:
            return None
        tempest, _ = self.store.get("tempest_forecast")
        corr = self.scores()["corrections"]
        idx = {t: i for i, t in enumerate(models["time"])} if models else {}
        tp = {x["ts"]: x for x in tempest or []}
        hours = []
        for i, t in enumerate(f["time"]):
            g = {k: v[i] for k, v in f.items()}
            if g["temperature_2m"] is None:
                continue
            lh = self.local(t).hour
            each, num, den = {}, 0.0, 0.0
            for m in NAMES:
                if m == "tempest":
                    v = tp.get(t, {}).get("temp")
                else:
                    v = models[f"temperature_2m_{m}"][idx[t]] if t in idx else None
                if v is None:
                    continue
                each[m] = v
                if m in corr:
                    num += (v - corr[m]["bias"][lh]) * corr[m]["weight"]
                    den += corr[m]["weight"]
            local = den > 0.3
            temp = num / den if local else g["temperature_2m"]
            wet = [models[f"precipitation_{m}"][idx[t]] for m in MODELS] if t in idx else []
            wet = [x for x in wet if x is not None]
            feels = g["apparent_temperature"]
            hours.append({
                "ts": t, "temp": r(temp), "raw": g["temperature_2m"], "local": local,
                "feels": None if feels is None else r(feels + temp - g["temperature_2m"]),
                "dew": g["dew_point_2m"], "rh": g["relative_humidity_2m"], "rain": g["precipitation"],
                "pop": g["precipitation_probability"], "code": g["weather_code"],
                "text": code_info(g["weather_code"])[0], "icon": code_info(g["weather_code"])[1],
                "cloud": g["cloud_cover"], "pres": g["pressure_msl"], "wind": g["wind_speed_10m"],
                "gust": g["wind_gusts_10m"], "dir": g["wind_direction_10m"], "solar": g["shortwave_radiation"],
                "uv": g["uv_index"], "vis": g["visibility"], "day": g["is_day"], "sun": g["sunshine_duration"],
                "snow": g["snowfall"], "et0": g["et0_fao_evapotranspiration"], "models": each,
                "wet_models": sum(x >= 0.1 for x in wet), "n_models": len(wet)})
        ens, _ = self.store.get("ensemble")
        blend = self.scores()["blend"]
        nudge = self._nudge(hours, blend["fade"]) if blend else None
        return {"at": at, "source": source, "nudge": nudge, "hours": hours, "days": self._days(hours, {e["d"]: e for e in ens or []}, models, idx),
                "corrected": bool(corr), "wind_ratio": self.wind_ratio(), "names": NAMES}

    @staticmethod
    def _join(old, new):
        if not old:
            return new
        first, last = new["time"][0], new["time"][-1]
        early = [i for i, t in enumerate(old["time"]) if t < first]
        late = [i for i, t in enumerate(old["time"]) if t > last]
        return {k: [v[i] for i in early] + new[k] + [v[i] for i in late] for k, v in old.items()}

    def wind_ratio(self):
        return self.scores()["wind"]

    @staticmethod
    def _wind_ratio(models):
        """How much of the forecast wind the station really feels, from the past day-ahead forecasts."""
        s = [x for x in models
             if x["lead"] == 1 and x.get("wind_ratio") and x["hours"] >= 24 * MIN_LEARN]
        if not s:
            return None
        best = next((x for x in s if x["model"] == "ukmo_seamless"), s[0])
        return {"wind": best["wind_ratio"], "gust": best.get("gust_ratio"), "model": best["name"]}

    def _days(self, hours, ens, models, idx):
        groups, out = defaultdict(list), []
        now, today = time.time(), self.today()
        for h in hours:
            groups[self.local(h["ts"]).date()].append(h)
        for d, hs in sorted(groups.items()):
            if d < today or len(hs) < 20 or len(out) == DAYS:
                continue
            ahead = [h for h in hs if h["ts"] + 3600 > now]
            highs, lows, rain = [h["temp"] for h in ahead], [h["temp"] for h in ahead], sum(h["rain"] or 0 for h in ahead)
            if d == today:  # what has happened counts as well as what is still to come
                seen = self.summarise(d, self.store.hours(self.day_start(d)))
                highs, lows, rain = highs + [seen["max"]], lows + [seen["min"]], rain + (seen["rain"] or 0)
            code = self._day_code([h for h in ahead if h["day"]] or ahead)
            rise, sset = sun_times(d, self.cfg.lat, self.cfg.lon)
            per_model = []
            for m in MODELS if models else []:
                v = [models[f"temperature_2m_{m}"][idx[h["ts"]]] for h in hs if h["ts"] in idx]
                v = [x for x in v if x is not None]
                if len(v) >= 20:
                    per_model.append(max(v))
            e = ens.get(d.isoformat())
            spread = e["max"][2] - e["max"][0] if e and e["max"] else None
            n = self.normal(d)
            out.append({
                "d": d.isoformat(), "max": r(top(highs)), "min": r(bottom(lows)), "rain": r(rain),
                "pop": top(h["pop"] for h in ahead), "code": code, "text": code_info(code)[0], "icon": code_info(code)[1],
                "gust": top(h["gust"] for h in ahead), "wind": r(mean([h["wind"] for h in ahead])),
                "dir": r(mean_dir([(h["wind"], h["dir"]) for h in ahead]), 0), "uv": top(h["uv"] for h in hs),
                "sun": r(sum(h["sun"] or 0 for h in hs) / 3600), "snow": r(sum(h["snow"] or 0 for h in ahead)),
                "rise": rise, "set": sset, "ens": e, "spread": r(spread),
                "model_spread": r(max(per_model) - min(per_model)) if len(per_model) > 1 else None,
                "sure": None if spread is None else "high" if spread < 2.5 else "medium" if spread < 5 else "low",
                "normal_max": n["max"]["avg"] if n else None, "normal_min": n["min"]["avg"] if n else None})
        return out

    @staticmethod
    def _day_code(hs):
        """The worst weather that lasts at least two hours (or any storm or snow), otherwise the usual sky."""
        codes = [h["code"] for h in hs if h["code"] is not None]
        if not codes:
            return None
        bad = [c for c in codes if code_info(c)[2] >= 6]
        if len(bad) >= 2 or any(code_info(c)[2] >= 14 for c in bad):
            return max(bad, key=lambda c: code_info(c)[2])
        dry = [c for c in codes if code_info(c)[2] < 6] or codes
        return max(sorted(set(dry)), key=dry.count)

    # ---- against real measurements nearby
    def compare(self, days: int):
        return self.cached(f"compare{days}", 900, lambda: self._compare(days))

    def _compare(self, days):
        start = self.day_start(self.today() - timedelta(days=days))
        mine = {h["ts"]: {**h, "pres": sea_level(h["pres"], self.cfg.elevation)} for h in map(dict, self.store.hours(start))}
        ranked = sorted((m for m in self.scores()["models"] if m["lead"] == 1), key=lambda m: m["mae"])
        best = ranked[0]["model"] if ranked else None
        ahead = {x["ts"]: dict(x) for x in self.store.q("SELECT * FROM fc WHERE model=? AND lead=1 AND ts>=? AND ts<?", best, start, time.time())}
        modelled = {x["ts"]: dict(x) for x in self.store.air(start, int(time.time()))}
        out = nearby.compare(self.store.get("sites")[0] or [], self.store.near(start), mine, ahead, modelled, self.cfg.elevation,
                             (lambda t: self.day_start(self.local(t).date())) if days > 31 else None)
        return {"days": days, "from": start, "daily": days > 31, "forecast": NAMES.get(best), **out}

    # ---- best times for things
    def activities(self):
        f = self.forecast()
        if not f:
            return []
        now = time.time()
        hs = [h for h in f["hours"] if h["ts"] + 1800 > now]
        fallen = sum(h["rain"] or 0 for h in self.store.hours(int(now) - 43200))
        rain_at = {h["ts"]: h["rain"] or 0 for h in hs}

        def recent_rain(t, n):
            return sum(rain_at.get(t - j * 3600, 0) for j in range(1, n + 1)) + (fallen if t - now < n * 3600 else 0)

        def dry(h):
            if (h["rain"] or 0) >= 0.1 or (h["pop"] or 0) >= 45:
                return 0
            return 1 if (h["pop"] or 0) < 25 else 0.5

        def washing(h):
            if not h["day"] or h["rh"] is None:
                return 0
            power = vpd(h["temp"], h["rh"]) * (0.35 + 0.12 * min(h["wind"] or 0, 9)) + (h["solar"] or 0) / 250
            return dry(h) * min(1, power / 5)

        def walk(h):
            if not h["day"]:
                return 0
            t = h["feels"] if h["feels"] is not None else h["temp"]
            comfort = max(0, 1 - max(0, 12 - t) / 22 - max(0, t - 22) / 12)
            return dry(h) * comfort * max(0, 1 - max(0, (h["gust"] or 0) - 9) / 12)

        def mow(h):
            if not h["day"] or h["temp"] < 6:
                return 0
            wet = recent_rain(h["ts"], 12)
            dewy = 0.4 if h["dew"] is not None and h["raw"] - h["dew"] < 2 else 1
            return dry(h) * dewy * (1 if wet < 0.5 else 0.5 if wet < 2 else 0)

        def stars(h):
            if h["day"] or h["cloud"] is None:
                return 0
            return max(0, 1 - h["cloud"] / 60) * dry(h) * (1 - 0.4 * moon(h["ts"])["lit"] / 100)

        out = []
        for key, name, length, score in (("washing", "Dry washing outside", 4, washing), ("walk", "Walk or run", 2, walk),
                                         ("mow", "Cut the grass", 2, mow), ("stars", "Look at the stars", 2, stars)):
            if key == "mow" and self.today().month in (12, 1, 2):
                continue
            days = defaultdict(list)
            vals = [score(h) for h in hs]
            for i in range(len(hs) - length + 1):
                win = vals[i:i + length]
                # A night belongs to the evening it starts in.
                d = self.local(hs[i]["ts"] - (12 * 3600 if key == "stars" else 0)).date()
                days[d].append((mean(win) if min(win) > 0 else 0, hs[i]["ts"]))
            row = []
            for d in sorted(x for x in days if x >= self.today())[:6]:
                val, start = max(days[d], key=lambda x: x[0])
                row.append({"d": d.isoformat(), "score": round(val * 100), "from": start, "to": start + length * 3600,
                            "rating": "good" if val >= 0.6 else "fair" if val >= 0.3 else "poor"})
            out.append({"key": key, "name": name, "hours": length, "days": row})
        return out

    # ---- analysis tab
    def report(self, days: int):
        return self.cached(f"report{days}", 600, lambda: self._report(days))

    def _report(self, days):
        all_days = self.daily()
        since = self.today() - timedelta(days=days - 1) if days else date(1970, 1, 2)
        ds = [x for x in all_days if x["d"] >= since.isoformat()]
        hours = self.store.hours(self.day_start(since))
        n = self.normals()
        return {"days": ds, "normals": [self._normal_row(x["d"]) for x in ds], "records": self._records(ds),
                "rose": self._rose(hours), "profile": self._profile(hours), "months": self._months(all_days),
                "spells": self._spells(ds), "totals": self._totals(ds), "pressure_rain": self._pressure(hours),
                "heat": self._heat(hours), "offset": n["offset"] if n else None, "overlap": n["overlap"] if n else None,
                "rain_factor": n["rain_factor"] if n else None, "rain_measured": n["rain_measured"] if n else None}

    def _normal_row(self, d):
        n = self.normal(date.fromisoformat(d))
        return n and {"lo": n["min"]["avg"], "hi": n["max"]["avg"], "p10": n["min"]["p10"], "p90": n["max"]["p90"]}

    @staticmethod
    def _records(ds):
        full, out = [x for x in ds if x["full"]], []

        def add(name, k, unit, best, rows, at=None):
            rows = [x for x in rows if x[k] is not None]
            if rows:
                x = best(rows, key=lambda x: x[k])
                if x[k] or unit == "temp":
                    out.append({"name": name, "value": x[k], "unit": unit, "d": x["d"], "ts": x[at] if at else None})

        add("Hottest", "max", "temp", max, ds)
        add("Coldest", "min", "temp", min, ds)
        add("Warmest night", "min", "temp", max, full)
        add("Coldest day", "max", "temp", min, full)
        add("Wettest day", "rain", "rain", max, ds)
        add("Wettest hour", "rain_max_h", "rain", max, ds)
        add("Strongest gust", "gust", "wind", max, ds, "gust_at")
        add("Sunniest day", "solar", "kWh/m²", max, ds)
        add("Highest UV", "uv", "", max, ds)
        add("Highest pressure", "pres", "hPa", max, full)
        add("Lowest pressure", "pres", "hPa", min, full)
        add("Biggest day-night swing", "swing", "delta", max, [{**x, "swing": r(x["max"] - x["min"])} for x in full])
        add("Most lightning", "strikes", "strikes", max, ds)
        return out

    @staticmethod
    def _rose(hours):
        bins = [1, 2, 4, 6, 999]  # m/s
        rose, calm, total = [[0] * len(bins) for _ in range(16)], 0, 0
        for h in hours:
            if h["wx"] is None or h["wind"] is None:
                continue
            total += 1
            if h["wind"] < 0.3:
                calm += 1
                continue
            s = int((math.degrees(math.atan2(h["wx"], h["wy"])) % 360 + 11.25) % 360 // 22.5)
            rose[s][next(i for i, b in enumerate(bins) if h["wind"] < b)] += 1
        main = max(range(16), key=lambda i: sum(rose[i])) if total > calm else None
        return {"bins": bins[:-1], "counts": rose, "calm": calm, "hours": total,
                "main": compass(main * 22.5) if main is not None else None}

    def _profile(self, hours):
        out, groups = [], defaultdict(list)
        for h in hours:
            groups[self.local(h["ts"]).hour].append(h)
        for i in range(24):
            g = groups[i]
            rainy = [float(h["rain"] >= 0.1) for h in g if h["rain"] is not None]
            temps = [h["temp"] for h in g]
            out.append({"h": i, "temp": r(mean(temps), 2), "p10": r(quantile(temps, .1)), "p90": r(quantile(temps, .9)),
                        "rh": r(mean([h["rh"] for h in g])), "wind": r(mean([h["wind"] for h in g]), 2),
                        "solar": r(mean([h["solar"] for h in g]), 0), "wet": r(100 * mean(rainy)) if rainy else None})
        return out

    def _heat(self, hours):
        """Mean temperature by day and hour."""
        rows = defaultdict(lambda: [None] * 24)
        for h in hours:
            t = self.local(h["ts"])
            rows[t.date().isoformat()][t.hour] = r(h["temp"])
        return [{"d": d, "v": v} for d, v in sorted(rows.items())][-366:]

    def _months(self, ds):
        groups, n, out = defaultdict(list), self.normals(), []
        for x in ds:
            groups[x["d"][:7]].append(x)
        for m, g in sorted(groups.items()):
            y, mm = map(int, m.split("-"))
            length = (date(y + mm // 12, mm % 12 + 1, 1) - date(y, mm, 1)).days
            full = [x for x in g if x["full"]]
            rain = [x["rain"] for x in g if x["rain"] is not None]
            norm = [self.normal(date.fromisoformat(x["d"])) for x in full] if n else []
            out.append({
                "m": m, "days": len(full), "length": length, "max": r(mean([x["max"] for x in full])),
                "min": r(mean([x["min"] for x in full])), "hi": top(x["max"] for x in g), "lo": bottom(x["min"] for x in g),
                "rain": r(sum(rain)), "wet": sum(x >= WET_DAY for x in rain), "rain_normal": n["rain"][mm] if n else None,
                # A fair comparison scales the normal to the days measured.
                "rain_expected": r(n["rain"][mm] * len(rain) / length) if n else None,
                "max_normal": r(mean([x["max"]["avg"] for x in norm])), "min_normal": r(mean([x["min"]["avg"] for x in norm])),
                "gust": top(x["gust"] for x in g), "solar": r(sum(x["solar"] or 0 for x in g)),
                "frost": sum(x["min"] is not None and x["min"] < 0 for x in g),
                "hdd": r(sum(max(0, 15.5 - x["mean"]) for x in full), 0), "strikes": sum(x["strikes"] for x in g)})
        return out

    @staticmethod
    def _spells(ds):
        """Longest runs of dry and wet days. A missing day ends a run."""
        best, run, prev = {"dry": None, "wet": None}, None, None
        for x in ds:
            d = date.fromisoformat(x["d"])
            if x["rain"] is None:
                run = None
                continue
            kind = "wet" if x["rain"] >= WET_DAY else "dry"
            if run and run["kind"] == kind and d - prev == timedelta(days=1):
                run = {**run, "n": run["n"] + 1, "to": x["d"]}
            else:
                run = {"kind": kind, "n": 1, "from": x["d"], "to": x["d"]}
            if not best[kind] or run["n"] > best[kind]["n"]:
                best[kind] = run
            prev = d
        return {**best, "now": run}

    @staticmethod
    def _totals(ds):
        rain, full = [x["rain"] for x in ds if x["rain"] is not None], [x for x in ds if x["full"]]
        span = (date.fromisoformat(ds[-1]["d"]) - date.fromisoformat(ds[0]["d"])).days + 1 if ds else 0
        return {"days": len(ds), "full": len(full), "missing": span - len(full), "rain": r(sum(rain)),
                "wet": sum(x >= WET_DAY for x in rain), "rain_days": len(rain), "mean": r(mean([x["mean"] for x in full])),
                "frost": sum(x["min"] is not None and x["min"] < 0 for x in ds), "solar": r(sum(x["solar"] or 0 for x in ds)),
                "hdd": r(sum(max(0, 15.5 - x["mean"]) for x in full), 0), "strikes": sum(x["strikes"] for x in ds),
                "wet_hours": sum(x["wet_hours"] for x in ds)}

    @staticmethod
    def _pressure(hours):
        """How often rain followed in the next 12 hours, by what the pressure had done over the last three."""
        at = {h["ts"]: h for h in hours if h["pres"] is not None}
        cls = {k: [0, 0] for k in ("Falling quickly", "Falling", "Steady", "Rising", "Rising quickly")}
        for t, h in at.items():
            if t - 10800 not in at:
                continue
            nxt = [at[t + j * 3600]["rain"] for j in range(1, 13) if t + j * 3600 in at]
            nxt = [x for x in nxt if x is not None]
            if len(nxt) < 11:
                continue
            c = h["pres"] - at[t - 10800]["pres"]
            k = ("Falling quickly" if c <= -2.5 else "Falling" if c <= -0.8 else "Rising quickly" if c >= 2.5
                 else "Rising" if c >= 0.8 else "Steady")
            cls[k][1] += 1
            cls[k][0] += sum(nxt) >= 0.5
        return [{"name": k, "wet": round(100 * a / n) if n >= 24 else None, "hours": n} for k, (a, n) in cls.items()]

    # ---- history tab
    def history(self, start: int, end: int):
        span = end - start
        step = 300 if span <= 26 * 3600 else 900 if span <= 4 * 86400 else 3600 if span <= 62 * 86400 else 86400
        cols = ["ts", "temp", "tmin", "tmax", "dew", "feels", "rh", "pres", "wind", "gust", "dir", "solar", "uv", "rain",
                "strikes"]
        rows = []
        if step == 86400:
            for x in self.daily():
                t = self.day_start(date.fromisoformat(x["d"]))
                if start <= t < end:
                    solar = None if x["solar"] is None else round(x["solar"] / 24 * 1000)
                    rows.append([t, x["mean"], x["min"], x["max"], None, None, x["rh"], x["pres"], x["wind"], x["gust"],
                                 None, solar, x["uv"], x["rain"], x["strikes"]])
            return {"step": step, "cols": cols, "rows": rows}
        covered = set()
        if step < 3600:  # older hours have no minutes behind them; show everything hourly if they matter here
            whole = len(self.store.hours(start // 3600 * 3600, end))
            minutes = self.store.one("SELECT COUNT(DISTINCT ts/3600) AS n FROM obs WHERE ts>=? AND ts<?", start, end)["n"]
            if minutes < whole * 0.9:
                step = 3600
        if step < 3600:
            groups = defaultdict(list)
            for o in self.store.minutes(start, end):
                groups[o["ts"] // step * step].append(o)
                covered.add(o["ts"] // 3600 * 3600)
            rows = [self._point(t, g) for t, g in groups.items()]
        for h in self.store.hours(start // 3600 * 3600, end):
            if h["ts"] in covered:
                continue
            d = math.degrees(math.atan2(h["wx"], h["wy"])) % 360 if h["wx"] is not None and h["wind"] else None
            rows.append([h["ts"], r(h["temp"], 2), h["tmin"], h["tmax"], r(dew_point(h["temp"], h["rh"])),
                         r(feels_like(h["temp"], h["rh"], h["wind"])), r(h["rh"]),
                         r(sea_level(h["pres"], self.cfg.elevation)), r(h["wind"], 2), h["gust"], r(d, 0), r(h["solar"], 0),
                         h["uv"], h["rain"], h["strikes"]])
        rows.sort(key=lambda x: x[0])
        return {"step": step, "cols": cols, "rows": rows}

    def _point(self, t, g):
        def col(k):
            return [o[k] for o in g if o[k] is not None]

        temp, rh, wind, rain = mean(col("temp")), mean(col("rh")), mean(col("wind")), col("rain")
        return [t, r(temp, 2), bottom(col("temp")), top(col("temp")), r(dew_point(temp, rh)), r(feels_like(temp, rh, wind)),
                r(rh), r(sea_level(mean(col("pres")), self.cfg.elevation)), r(wind, 2), top(col("gust")),
                r(mean_dir([(o["wind"], o["dir"]) for o in g]), 0), r(mean(col("solar")), 0), top(col("uv")),
                r(sum(rain), 3) if rain else None, int(sum(col("strikes")))]

    # ---- right now
    def now(self):
        o = self.store.last()
        if not o:
            return None
        o, now = dict(o), time.time()
        start = self.day_start(self.today())
        day, today = self.store.minutes(start), self.summarise(self.today(), self.store.hours(start))
        recent = self.store.minutes(o["ts"] - 10800 - 600)
        old = [x["pres"] for x in recent if abs(x["ts"] - (o["ts"] - 10800)) <= 600 and x["pres"] is not None]
        if not old:  # the station has only just been connected, so use the hourly record
            h = self.store.one("SELECT pres FROM hourly WHERE ts=?", (o["ts"] - 10800) // 3600 * 3600)
            old = [h["pres"]] if h and h["pres"] is not None else []
        change = o["pres"] - mean(old) if old and o["pres"] is not None else None
        hour = [x for x in recent if x["ts"] > o["ts"] - 3600]
        ten = [x for x in recent if x["ts"] > o["ts"] - 600]
        hi = max((x for x in day if x["temp"] is not None), key=lambda x: x["temp"], default=None)
        lo = min((x for x in day if x["temp"] is not None), key=lambda x: x["temp"], default=None)
        one, lat, lon = timedelta(days=1), self.cfg.lat, self.cfg.lon
        rise, sset = sun_times(self.today(), lat, lon)
        before_rise, before_set = sun_times(self.today() - one, lat, lon)
        dawn, dusk = sun_times(self.today(), lat, lon, 96)
        yest = self.store.one("SELECT temp FROM hourly WHERE ts=?", (o["ts"] - 86400) // 3600 * 3600)
        sky = clear_sky(o["ts"], lat, lon)
        month = [x["rain"] or 0 for x in self.daily() if x["d"][:7] == today["d"][:7] and x["d"] != today["d"]]
        strikes = self.store.events(now - 10800, "strike")
        return {
            **{k: o[k] for k in ("ts", "temp", "rh", "wind", "gust", "lull", "dir", "uv", "solar", "lux", "batt")},
            "age": int(now - o["ts"]), "pres": r(sea_level(o["pres"], self.cfg.elevation)), "pres3h": r(change),
            "feels": r(feels_like(o["temp"], o["rh"], mean([x["wind"] for x in ten]))), "dew": r(dew_point(o["temp"], o["rh"])),
            "water": r(abs_humidity(o["temp"], o["rh"])), "raining": bool(o["rain"]) and now - o["ts"] < 300,
            "rain_rate": r((o["rain"] or 0) * 60), "rain_hour": r(sum(x["rain"] or 0 for x in hour), 2),
            "rain_today": today["rain"], "rain_month": r(sum(month) + (today["rain"] or 0)), "gust_today": today["gust"],
            "gust_at": today["gust_at"], "max": today["max"], "min": today["min"],
            "max_at": hi["ts"] if hi and hi["temp"] == today["max"] else None,
            "min_at": lo["ts"] if lo and lo["temp"] == today["min"] else None, "solar_today": today["solar"],
            "uv_today": today["uv"],
            "clear": round(100 * min(1, o["solar"] / sky)) if sky > 60 and o["solar"] is not None else None,
            "wind10": r(mean([x["wind"] for x in ten]), 2), "gust10": top(x["gust"] for x in ten),
            "yesterday": r(yest["temp"]) if yest and yest["temp"] is not None else None,
            "strikes3h": len(strikes) or int(sum(x["strikes"] or 0 for x in recent)), "strike": strikes[0] if strikes else None,
            "sun": {"rise": rise, "set": sset, "dawn": dawn, "dusk": dusk,
                    "change": (sset - rise) - (before_set - before_rise) if rise and before_rise else None},
            "moon": moon(now)}
