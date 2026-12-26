"""Plain-language findings. Each one is only shown when the data behind it is there and it says something useful.

Text goes out with temperatures in °C and wind as {w:METRES_PER_SECOND}, which the page turns into the chosen unit.
"""

from __future__ import annotations

import time
from datetime import timedelta

from calc import compass, mean, tendency
from radar import outlook, words
from sources import MODELS

ORDER = {"warn": 0, "watch": 1, "good": 2, "info": 3}


def t(x):
    return f"{x:.0f}°C" if round(x) else "0°C"


def many(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


class Insights:
    def __init__(self, analysis, store, sources, listener):
        self.a, self.store, self.sources, self.listener = analysis, store, sources, listener

    def clock(self, ts):
        d, today = self.a.local(ts), self.a.today()
        at = d.strftime("%H:%M")
        if d.date() == today:
            return at
        return f"{at} tomorrow" if d.date() == today + timedelta(days=1) else f"{at} on {d.strftime('%A')}"

    def all(self):
        return self.a.cached("insights", 60, self._all)

    def _all(self):
        self.out = []
        now, f = self.a.now(), self.a.forecast()
        ahead = [h for h in f["hours"] if h["ts"] + 3600 > time.time()] if f else []
        for part in (self.rain, self.cold, self.wind, self.storms, self.fog, self.heat):
            if now and ahead:
                part(now, ahead)
        if now:
            self.pressure(now)
            self.against_normal(now)
        if f:
            self.week(f)
            self.disagreement(f)
            self.garden(f)
        self.windows()
        self.rainfall()
        self.accuracy()
        self.air()
        self.health(now)
        return sorted(self.out, key=lambda x: ORDER[x["level"]])

    def add(self, level, icon, title, text, tab=None):
        self.out.append({"level": level, "icon": icon, "title": title, "text": text, "tab": tab})

    # ---- the next hours
    def rain(self, now, ahead):
        n, secs = self.store.get("nowcast")[0], int(time.time())
        soon = [(x, y) for x, y in zip(n["time"], n["rain"], strict=True) if x + 900 > secs] if n else []
        o = outlook(secs, now["raining"], self.store.get("radar")[0], n)
        if now["raining"]:
            stop = o["stop"]
            self.add("info", "rain", "It's raining", f"Falling at {now['rain_rate']:.1f} mm an hour, "
                     f"{now['rain_today'] or 0:.1f} mm so far today. "
                     + (f"It should ease by about {self.clock(stop)}." if stop else
                        "No break is in sight." if o["source"] else ""), "rain")
            return
        if o["start"]:
            how = "Seen on the radar, moving this way. " if o["source"] == "radar" else ""
            self.add("watch", "rain", words(o, self.clock),
                     f"{how}About {sum(y or 0 for _, y in soon):.1f} mm is forecast over the next four hours.", "rain")
            return
        wet = next((h for h in ahead if (h["rain"] or 0) >= 0.2 or (h["pop"] or 0) >= 60), None)
        if wet:
            hours = (wet["ts"] - time.time()) / 3600
            if hours > 3:
                self.add("good" if hours > 24 else "info", "partly", f"Dry until {self.clock(wet['ts'])}",
                         f"The first rain in the forecast is {wet['rain'] or 0:.1f} mm that hour, with a "
                         f"{wet['pop'] or 0:.0f}% chance.", "forecast")
        else:
            self.add("good", "clear", "No rain in sight", "Nothing is forecast in the next two weeks.", "forecast")

    def cold(self, now, ahead):
        night = [h for h in ahead if h["ts"] < time.time() + 36 * 3600]
        low = min(night, key=lambda h: h["temp"])
        if low["temp"] <= 3:
            wet = sum(h["rain"] or 0 for h in night if low["ts"] - 12 * 3600 <= h["ts"] <= low["ts"])
            if low["temp"] <= 0:
                ice = " Surfaces will be wet first, so expect ice." if wet >= 0.3 else ""
                self.add("warn", "snow", f"Frost likely around {self.clock(low['ts'])}",
                         f"The local forecast bottoms out at {low['temp']:.0f}°C.{ice}", "forecast")
            elif (low["cloud"] or 0) < 60 and (low["wind"] or 0) < 4:
                self.add("watch", "snow", f"Ground frost possible around {self.clock(low['ts'])}",
                         f"Air temperature falls to {t(low['temp'])} under fairly clear skies with little wind, "
                         "and the ground gets colder than the air.", "forecast")
        snow = [h for h in ahead if h["ts"] < time.time() + 4 * 86400 and (h["snow"] or 0) >= 0.1]
        if snow:
            self.add("warn", "snow", f"Snow possible from {self.clock(snow[0]['ts'])}",
                     f"About {sum(h['snow'] for h in snow):.1f} cm in the forecast over four days.", "forecast")

    def wind(self, now, ahead):
        near = [h for h in ahead if h["ts"] < time.time() + 48 * 3600 and h["gust"] is not None]
        if not near:
            return
        top = max(near, key=lambda h: h["gust"])
        if top["gust"] >= 15.6:  # 35 mph
            here = self.a.forecast()["wind_ratio"]
            local = (f" Your station usually records about {here['gust'] * 100:.0f}% of the forecast gust, so roughly "
                     f"{{w:{top['gust'] * here['gust']:.1f}}} there.") if here and here["gust"] else ""
            self.add("warn" if top["gust"] >= 22 else "watch", "wind", f"Gusts of {{w:{top['gust']:.1f}}} around "
                     f"{self.clock(top['ts'])}", f"From the {compass(top['dir'])}.{local}", "forecast")

    def storms(self, now, ahead):
        if now["strikes3h"]:
            s = now["strike"]
            self.add("warn", "thunder", f"{many(now['strikes3h'], 'lightning strike')} in the last three hours",
                     f"The latest was about {s['km']:.0f} km away at {self.clock(s['ts'])}." if s else "", None)
        th = next((h for h in ahead if h["code"] in (95, 96, 99) and h["ts"] < time.time() + 48 * 3600), None)
        if th:
            self.add("watch", "thunder", f"Thunderstorms possible from {self.clock(th['ts'])}", "", "forecast")

    def fog(self, now, ahead):
        x = next((h for h in ahead[:24] if h["code"] in (45, 48) or (h["vis"] is not None and h["vis"] < 1000)), None)
        if x:
            self.add("watch", "fog", f"Fog possible around {self.clock(x['ts'])}", "", "forecast")

    def heat(self, now, ahead):
        day = [h for h in ahead if h["ts"] < time.time() + 36 * 3600]
        top = max(day, key=lambda h: h["temp"])
        if top["temp"] >= 27:
            self.add("watch", "clear", f"Hot: {t(top['temp'])} around {self.clock(top['ts'])}",
                     "Open the windows overnight and close them, with the curtains, before it warms up.", "forecast")
        uv = max(day, key=lambda h: h["uv"] or 0)
        if (uv["uv"] or 0) >= 5.5:
            self.add("watch", "clear", f"Strong sun: UV {uv['uv']:.0f} around {self.clock(uv['ts'])}", "", "forecast")

    # ---- what the station says
    def pressure(self, now):
        c = now["pres3h"]
        if c is None or now["pres"] is None:
            return
        words = tendency(c)
        kind = "Falling quickly" if c <= -2.5 else "Falling" if c <= -0.8 else None
        if kind:
            row = next((x for x in self.a.report(0)["pressure_rain"] if x["name"] == kind), None)
            past = f" Here, rain followed within 12 hours {row['wet']}% of the times it did this." if row and row["wet"] else ""
            self.add("watch" if c <= -3.6 else "info", "pressure", f"Pressure is {words}",
                     f"Down {-c:.1f} hPa in three hours to {now['pres']:.0f}.{past}", "analysis")
        elif c >= 2.5:
            self.add("info", "pressure", f"Pressure is {words}", f"Up {c:.1f} hPa in three hours to {now['pres']:.0f}. "
                     "That usually means things are settling, though it can be breezy at first.", "analysis")
        elif now["pres"] >= 1030:
            self.add("info", "pressure", f"High pressure, {now['pres']:.0f} hPa and {words}",
                     "Settled weather. In winter that often means calm, murky or frosty days.", "analysis")

    def against_normal(self, now):
        f = self.a.forecast()
        n = self.a.normal(self.a.today())
        if not f or not f["days"] or not n:
            return
        d, hi, lo = f["days"][0], n["max"], n["min"]
        diff = d["max"] - hi["avg"]
        if d["max"] >= hi["p90"]:
            self.add("info", "temp", f"Unusually mild: {diff:.0f}° above normal", f"Today's high of {t(d['max'])} is in the "
                     f"warmest tenth for the time of year; the average is {t(hi['avg'])}.", "analysis")
        elif d["max"] <= hi["p10"]:
            self.add("info", "temp", f"Unusually cold: {-diff:.0f}° below normal", f"Today's high of {t(d['max'])} is in the "
                     f"coldest tenth for the time of year; the average is {t(hi['avg'])}.", "analysis")
        else:
            near = "close to" if abs(diff) < 1 else f"{abs(diff):.0f}° {'above' if diff > 0 else 'below'}"
            self.add("info", "temp", f"Today is {near} normal", f"High {t(d['max'])} and low {t(d['min'])}, against "
                     f"averages of {t(hi['avg'])} and {t(lo['avg'])} for the time of year.", "analysis")
        if now["yesterday"] is not None and abs(now["temp"] - now["yesterday"]) >= 4:
            c = now["temp"] - now["yesterday"]
            self.add("info", "temp", f"{abs(c):.0f}° {'warmer' if c > 0 else 'colder'} than this time yesterday", "", "history")

    # ---- the days ahead
    def week(self, f):
        days = f["days"]
        if len(days) < 7:
            return
        a, b = mean([d["max"] for d in days[:3]]), mean([d["max"] for d in days[4:7]])
        if abs(b - a) >= 3:
            self.add("info", "temp", f"Turning {'milder' if b > a else 'colder'} next week",
                     f"Highs average {t(a)} over the next three days and {t(b)} from "
                     f"{self.a.local(self.a.day_start(self.a.today() + timedelta(days=4))).strftime('%A')}.", "forecast")
        wet = sum(d["rain"] for d in days[:7])
        big = max(days[:7], key=lambda d: d["rain"])
        if wet >= 25:
            name = self.a.local(big["rise"] or time.time()).strftime("%A")
            self.add("watch", "rain", f"A wet week: {wet:.0f} mm forecast", f"{name} looks wettest with {big['rain']:.0f} mm.",
                     "forecast")

    def disagreement(self, f):
        x = next((d for d in f["days"][1:5] if (d["model_spread"] or 0) >= 3.5), None)
        if x:
            day = self.a.local(x["rise"] or time.time()).strftime("%A")
            self.add("info", "compare", f"The forecasts disagree about {day}", f"Their highs are {x['model_spread']:.0f}° apart, "
                     "so check again nearer the time.", "forecast")

    def garden(self, f):
        now = time.time()
        past = [h for h in f["hours"] if now - 7 * 86400 <= h["ts"] < now]
        out = sum(h["et0"] or 0 for h in past)
        fell = sum(h["rain"] or 0 for h in self.store.hours(int(now) - 7 * 86400))
        nxt = sum(h["rain"] or 0 for h in f["hours"] if now <= h["ts"] < now + 3 * 86400)
        if len(past) > 160 and out - fell >= 12 and nxt < 5:
            self.add("watch", "drop", "The garden needs water", f"Plants and soil lost about {out:.0f} mm in a week and only "
                     f"{fell:.0f} mm fell. {nxt:.0f} mm is due in the next three days.", "analysis")

    def windows(self):
        for x in self.a.activities():
            if x["key"] == "washing":
                best = next((d for d in x["days"][:3] if d["rating"] == "good"), None)
                if best:
                    self.add("good", "shirt", f"Good drying from {self.clock(best['from'])}",
                             "Four dry hours with enough wind or sun to dry washing outside.", "forecast")
            elif x["key"] == "stars" and x["days"] and x["days"][0]["rating"] == "good":
                self.add("good", "moon", f"Clear sky tonight from {self.clock(x['days'][0]['from'])}", "", "forecast")

    # ---- longer view
    def rainfall(self):
        rep = self.a.report(0)
        run = rep["spells"]["now"]
        if run and run["n"] >= 5:
            self.add("info", "drop", f"{run['n']} {run['kind']} days in a row", "", "analysis")
        m = rep["months"][-1] if rep["months"] else None
        if m and m["rain_expected"] and self.a.today().day >= 8:
            pct = round(100 * m["rain"] / m["rain_expected"])
            if pct >= 140 or pct <= 60:
                self.add("info", "drop", f"A {'wet' if pct > 100 else 'dry'} month so far: {pct}% of normal rain",
                         f"{m['rain']:.0f} mm, against {m['rain_expected']:.0f} mm expected by now.", "analysis")

        n = self.a.normals()
        if n and n["rain_measured"] and not 0.75 <= n["rain_factor"] <= 1.33:
            mine, theirs = n["rain_measured"]
            less = n["rain_factor"] < 1
            self.add("info", "drop", f"Your gauge records {'less' if less else 'more'} rain than expected",
                     f"{mine} mm, where the ERA5 weather record estimates {theirs} mm for the same days. "
                     + ("The Tempest can miss fine drizzle, and ERA5 can overstate rain, so a cheap manual gauge would settle it."
                        if less else "Splash or vibration can add false rain."), "analysis")

    def accuracy(self):
        s = self.a.scores()
        b = s["blend"]
        if b and b["raw"]:
            best = min(b["raw"], key=b["raw"].get)
            gain = round(100 * (1 - b["mae"] / b["raw"][best]))
            if gain >= 5:
                self.add("info", "target", f"Local forecast beats the best model by {gain}%",
                         f"Correcting the models with your station's readings gives a typical error of {b['mae']:.1f}° a day "
                         f"ahead. {s['names'][best]}, the best on its own, is out by {b['raw'][best]:.1f}°.", "accuracy")
        rain = [x for x in s["models"] if x["lead"] == 1 and x.get("rain_days", 0) >= 20 and x["model"] in MODELS]
        if len(rain) > 1:
            best = max(rain, key=lambda x: x["rain_right"])
            self.add("info", "target", f"{best['name']} is the best rain forecaster here", f"It called wet or dry correctly on "
                     f"{best['rain_right']}% of {best['rain_days']} days, a day ahead.", "accuracy")
        w = self.a.wind_ratio()
        if w and w["wind"] < 0.6:
            self.add("info", "wind", "Your station is sheltered", f"It records about {w['wind'] * 100:.0f}% of the forecast "
                     "average wind. Forecasts are for open ground 10 m up, so use them, not the station, for exposed places.",
                     "accuracy")

    def air(self):
        a, _ = self.store.get("air")
        if not a:
            return
        soon = [i for i, x in enumerate(a["time"]) if time.time() - 3600 < x < time.time() + 86400]
        aqi = max((a["european_aqi"][i] or 0 for i in soon), default=0)
        if aqi >= 60:
            self.add("watch", "air", f"Poor air quality, index {aqi:.0f}", "The European index peaks at this level in the next "
                     "24 hours. Over 60 is poor.", "forecast")
        for k, name, high in (("grass_pollen", "Grass", 50), ("birch_pollen", "Birch", 80), ("alder_pollen", "Alder", 80)):
            v = max((a[k][i] or 0 for i in soon), default=0)
            if v >= high:
                self.add("watch", "air", f"{name} pollen is high", f"{v:.0f} grains/m³ in the next 24 hours.", "forecast")

    def health(self, now):
        if not now:
            self.add("warn", "station", "Nothing heard from the station yet", "Its hub broadcasts once a minute.", "station")
            return
        if now["age"] > 600:
            self.add("warn", "station", "The station has gone quiet", f"The last reading was {now['age'] // 60} minutes ago.",
                     "station")
        if now["batt"] and now["batt"] < 2.41:
            self.add("watch", "station", f"Station battery is low: {now['batt']:.2f} V", "Below 2.41 V it measures wind less "
                     "often to save power. It needs a few bright days.", "station")
        for x in self.listener.faults():
            self.add("warn", "station", f"The station reports: {x}", "", "station")
        late = [s["name"] for s in self.sources.status()
                if s["name"] in ("forecast", "models") and s["at"] and time.time() - s["at"] > 4 * 3600]
        if late:
            self.add("watch", "station", "The forecast is out of date", "Open-Meteo hasn't answered for over four hours.",
                     "station")
