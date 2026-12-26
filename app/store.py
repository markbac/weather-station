"""SQLite storage: minute readings, hourly summaries, past forecasts and fetched documents."""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time

OBS = ["ts", "lull", "wind", "gust", "dir", "pres", "temp", "rh", "lux", "uv", "solar", "rain", "ptype", "ldist",
       "strikes", "batt"]
HOUR = ["ts", "temp", "tmin", "tmax", "rh", "pres", "wind", "gust", "wx", "wy", "solar", "uv", "rain", "wet", "strikes",
        "ldist", "n", "src"]
FC = ["ts", "model", "lead", "temp", "rain", "wind", "gust"]
AIR = ["european_aqi", "pm2_5", "pm10", "ozone", "nitrogen_dioxide", "alder_pollen", "birch_pollen", "grass_pollen",
       "mugwort_pollen", "ragweed_pollen", "olive_pollen",
       "carbon_monoxide", "sulphur_dioxide", "nitrogen_monoxide", "ammonia", "dust"]  # new ones go at the end
FULL_HOUR = 45  # minutes of live readings that outrank an imported hour

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS obs({",".join(OBS)}, PRIMARY KEY(ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS hourly({",".join(HOUR)}, PRIMARY KEY(ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS fc({",".join(FC)}, PRIMARY KEY(model, lead, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS events(ts, kind, data, PRIMARY KEY(ts, kind)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS air(ts,{",".join(AIR)}, PRIMARY KEY(ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS warnings(id INTEGER PRIMARY KEY, region, level, kind, title, text, link, first, last);
CREATE INDEX IF NOT EXISTS warnings_last ON warnings(last);
CREATE TABLE IF NOT EXISTS near(site, field, ts, value, PRIMARY KEY(site, field, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS docs(name PRIMARY KEY, at, body) WITHOUT ROWID;
"""


class Store:
    def __init__(self, path: str):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        have = {x["name"] for x in self.db.execute("PRAGMA table_info(air)")}
        for k in AIR:  # a database from an older version
            if k not in have:
                self.db.execute(f"ALTER TABLE air ADD COLUMN {k}")
        self.version = 0  # goes up whenever hourly data or past forecasts change

    def q(self, sql, *args):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def one(self, sql, *args):
        rows = self.q(sql, *args)
        return rows[0] if rows else None

    # ---- readings
    def add_obs(self, rows: list[list]) -> None:
        """Rows in OBS order. Re-summarises every hour they touch."""
        if not rows:
            return
        with self.lock, self.db:
            self.db.executemany(f"INSERT OR REPLACE INTO obs VALUES({','.join('?' * len(OBS))})", rows)
            for h in sorted({r[0] // 3600 * 3600 for r in rows}):
                self._roll(h)
            self.version += 1

    def _roll(self, h: int) -> None:
        rows = self.db.execute("SELECT * FROM obs WHERE ts>=? AND ts<?", (h, h + 3600)).fetchall()
        old = self.db.execute("SELECT src FROM hourly WHERE ts=?", (h,)).fetchone()
        if not rows or (old and old["src"] == "import" and len(rows) < FULL_HOUR):
            return

        def col(k):
            return [r[k] for r in rows if r[k] is not None]

        def avg(k):
            v = col(k)
            return round(sum(v) / len(v), 3) if v else None

        winds = [(r["wind"], math.radians(r["dir"])) for r in rows if r["wind"] is not None and r["dir"] is not None]
        wx = sum(w * math.sin(d) for w, d in winds) / len(winds) if winds else None
        wy = sum(w * math.cos(d) for w, d in winds) / len(winds) if winds else None
        t, rain = col("temp"), col("rain")
        near = [r["ldist"] for r in rows if r["strikes"] and r["ldist"]]
        self.db.execute(
            f"INSERT OR REPLACE INTO hourly VALUES({','.join('?' * len(HOUR))})",
            (h, avg("temp"), min(t, default=None), max(t, default=None), avg("rh"), avg("pres"), avg("wind"),
             max(col("gust"), default=None), wx, wy, avg("solar"), max(col("uv"), default=None),
             round(sum(rain), 3) if rain else None, sum(1 for x in rain if x > 0), sum(col("strikes")),
             min(near, default=None), len(rows), "station"))

    def import_hours(self, rows: list[dict]) -> int:
        """Hourly summaries from elsewhere (Home Assistant). Never replaces a full hour of the station's own."""
        done = 0
        with self.lock, self.db:
            for r in rows:
                old = self.db.execute("SELECT n, src FROM hourly WHERE ts=?", (r["ts"],)).fetchone()
                if old and old["src"] == "station" and old["n"] >= FULL_HOUR:
                    continue
                r = {**r, "src": "import", "n": 60}
                self.db.execute(f"INSERT OR REPLACE INTO hourly VALUES({','.join('?' * len(HOUR))})",
                                [r.get(k) for k in HOUR])
                done += 1
            self.version += 1
        return done

    def hours(self, start=0, end=1 << 40):
        return self.q("SELECT * FROM hourly WHERE ts>=? AND ts<? ORDER BY ts", start, end)

    def minutes(self, start, end=1 << 40):
        return self.q("SELECT * FROM obs WHERE ts>=? AND ts<? ORDER BY ts", start, end)

    def last(self):
        return self.one("SELECT * FROM obs ORDER BY ts DESC LIMIT 1")

    # ---- events
    def add_event(self, ts, kind, data) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO events VALUES(?,?,?)", (ts, kind, json.dumps(data)))

    def events(self, since, kind=None):
        rows = self.q("SELECT * FROM events WHERE ts>=? ORDER BY ts DESC LIMIT 500", since)
        return [{"ts": r["ts"], "kind": r["kind"], **json.loads(r["data"])} for r in rows if kind in (None, r["kind"])]

    # ---- air quality and pollen (modelled)
    def add_air(self, hourly: dict, now: int) -> None:
        """Keep the hours up to now. Later figures replace earlier ones, but a blank never does."""
        rows = []
        for i, t in enumerate(hourly["time"]):
            vals = [hourly[k][i] if k in hourly else None for k in AIR]
            if t <= now and any(v is not None for v in vals):
                rows.append((t, *vals))
        with self.lock, self.db:
            self.db.executemany(f"INSERT INTO air VALUES({','.join('?' * (len(AIR) + 1))}) ON CONFLICT(ts) DO UPDATE SET "
                                + ",".join(f"{k}=COALESCE(excluded.{k},{k})" for k in AIR), rows)

    def air(self, start, end):
        return self.q("SELECT * FROM air WHERE ts>=? AND ts<? ORDER BY ts", start, end)

    # ---- measurements nearby
    def add_near(self, rows: list[tuple]) -> None:
        """Rows of (site, hour, field, value)."""
        with self.lock, self.db:
            self.db.executemany("INSERT OR REPLACE INTO near(site,ts,field,value) VALUES(?,?,?,?)", rows)

    def near(self, start) -> dict:
        out = {}
        for r in self.q("SELECT site,field,ts,value FROM near WHERE ts>=?", start):
            out.setdefault((r["site"], r["field"]), {})[r["ts"]] = r["value"]
        return out

    # ---- weather warnings
    def log_warnings(self, region: str, items: list[dict], now: int, previous: int | None) -> None:
        """Note the warnings in force. One already seen recently, or at the previous successful fetch however long
        ago that was, is the same warning; anything else is a new row."""
        since = min(now - 7200, (previous or now) - 60)
        with self.lock, self.db:
            for w in items:
                old = self.db.execute("SELECT id FROM warnings WHERE region=? AND title=? AND text=? AND last>=? "
                                      "ORDER BY last DESC LIMIT 1", (region, w["title"], w["text"], since)).fetchone()
                if old:
                    self.db.execute("UPDATE warnings SET last=? WHERE id=?", (now, old["id"]))
                else:
                    self.db.execute("INSERT INTO warnings(region,level,kind,title,text,link,first,last) "
                                    "VALUES(?,?,?,?,?,?,?,?)",
                                    (region, w["level"], w["kind"], w["title"], w["text"], w["link"], now, now))

    def warnings(self, start, end) -> list[dict]:
        rows = self.q("SELECT level,kind,title,text,link,first,last FROM warnings WHERE last>=? AND first<? "
                      "ORDER BY first DESC, id DESC LIMIT 500", start, end)
        return [dict(r) for r in rows]

    # ---- past forecasts
    def add_fc(self, rows: list[tuple]) -> None:
        with self.lock, self.db:
            self.db.executemany("INSERT OR REPLACE INTO fc VALUES(?,?,?,?,?,?,?)", rows)
            self.version += 1

    # ---- fetched documents
    def put(self, name, body) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO docs VALUES(?,?,?)", (name, int(time.time()), json.dumps(body)))

    def get(self, name):
        r = self.one("SELECT * FROM docs WHERE name=?", name)
        return (json.loads(r["body"]), r["at"]) if r else (None, None)

    def backup(self, path: str) -> None:
        with self.lock:
            out = sqlite3.connect(path)
            self.db.backup(out)
            out.close()
