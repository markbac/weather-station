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
FULL_HOUR = 45  # minutes of live readings that outrank an imported hour

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS obs({",".join(OBS)}, PRIMARY KEY(ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS hourly({",".join(HOUR)}, PRIMARY KEY(ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS fc({",".join(FC)}, PRIMARY KEY(model, lead, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS events(ts, kind, data, PRIMARY KEY(ts, kind)) WITHOUT ROWID;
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
