"""Weather Station: web page and read-only JSON for the home network."""

from __future__ import annotations

import csv
import gzip
import io
import json
import logging
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from analysis import Analysis
from calc import beaufort, compass, tendency
from insights import Insights
from sources import Sources
from station import Listener
from store import HOUR, Store

log = logging.getLogger("server")
WEB = Path(__file__).parent / "web"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".webmanifest": "application/manifest+json"}
STATIC = {"/" + p.name: p for p in WEB.iterdir() if p.suffix in TYPES} if WEB.is_dir() else {}
STATIC["/"] = WEB / "index.html"


def config(env=os.environ):
    tz = env.get("TZ") or "Europe/London"
    region = env.get("WARNINGS_REGION", "")
    return SimpleNamespace(
        lat=round(float(env["LATITUDE"]), 1), lon=round(float(env["LONGITUDE"]), 1),
        elevation=float(env.get("ELEVATION") or 0), tz=ZoneInfo(tz), tz_name=tz, token=env.get("TEMPEST_TOKEN", "").strip(),
        serial=env.get("STATION_SERIAL", "").strip(), warnings_region=region if region.isalpha() else "",
        score_days=int(env.get("SCORE_DAYS") or 180), data=env.get("DATA") or "/data", port=int(env.get("PORT") or 8093))


class App:
    def __init__(self, cfg, listen=True):
        self.cfg = cfg
        self.store = Store(str(Path(cfg.data) / "weather.db"))
        self.listener = Listener(self.store, cfg.serial) if listen else SimpleNamespace(
            rapid=[], hub={}, device={}, heard=0, serial="", faults=lambda: [])
        self.sources = Sources(self.store, cfg, self.listener)
        self.analysis = Analysis(self.store, cfg)
        self.insights = Insights(self.analysis, self.store, self.sources, self.listener)
        self.lock = threading.Lock()  # one calculation at a time; results are cached
        self.routes = {"/api/live": self.live, "/api/now": self.now, "/api/forecast": self.forecast,
                       "/api/history": self.history, "/api/analysis": self.report, "/api/accuracy": self.accuracy,
                       "/api/station": self.station, "/api/health": self.health}

    def start(self):
        self.listener.start()
        self.sources.start()

    # ---- answers
    def live(self, q):
        """Polled every three seconds, so it only touches memory and the latest row."""
        o = self.store.last()
        rapid = list(self.listener.rapid)
        since = time.time() - 600
        recent = [x for x in rapid if x[0] > since]
        w = rapid[-1] if rapid and time.time() - rapid[-1][0] < 60 else None
        return {"now": int(time.time()), "ts": o["ts"] if o else None, "temp": o["temp"] if o else None,
                "wind": w and {"ts": w[0], "speed": w[1], "dir": w[2], "from": compass(w[2]), "force": beaufort(w[1])},
                "trail": [[x[0], x[1], x[2]] for x in recent[-200:]], "heard": int(self.listener.heard)}

    def now(self, q):
        n = self.analysis.now()
        if n:
            n["tendency"] = tendency(n["pres3h"])
            n["from"] = compass(n["dir"])
        f = self.analysis.forecast()
        t = time.time()
        hours = [h for h in f["hours"] if h["ts"] + 3600 > t][:36] if f else []
        air, _ = self.store.get("air")
        warnings, at = self.store.get("warnings")
        nowcast, _ = self.store.get("nowcast")
        quality = None
        if air:
            i = min(range(len(air["time"])), key=lambda i: abs(air["time"][i] + 1800 - t))
            if abs(air["time"][i] - t) < 7200:
                quality = {k: v[i] for k, v in air.items()}
        return {"now": n, "insights": self.insights.all(), "hours": hours, "today": f["days"][0] if f and f["days"] else None,
                "day": self.analysis.history(int(t) - 86400, int(t) + 60), "air": quality, "nowcast": nowcast,
                "warnings": {**warnings, "at": at} if warnings else None, "place": self.cfg.tz_name}

    def forecast(self, q):
        f = self.analysis.forecast()
        if not f:
            return {"days": [], "hours": [], "activities": []}
        start = self.analysis.day_start(self.analysis.today())
        air, _ = self.store.get("air")
        return {**f, "hours": [h for h in f["hours"] if h["ts"] >= start], "activities": self.analysis.activities(),
                "seen": self.analysis.history(start, int(time.time()) + 60), "air": air}

    def span(self, q):
        end = int(q.get("to") or time.time())
        start = int(q.get("from") or end - 86400)
        if not 0 <= start < end <= time.time() + 86400 * 2:
            raise ValueError("bad range")
        return start, end

    def history(self, q):
        start, end = self.span(q)
        first = self.store.one("SELECT MIN(ts) AS t FROM hourly")["t"]
        out = self.analysis.history(max(start, first or start), end)
        detail = self.store.one("SELECT MIN(ts) AS t FROM obs")["t"]
        return {**out, "first": first, "detail": detail, "from": start, "to": end}

    def report(self, q):
        days = int(q.get("days") or 0)
        if days not in (0, 30, 90, 365):
            raise ValueError("bad range")
        return self.analysis.report(days)

    def accuracy(self, q):
        return self.analysis.scores()

    def station(self, q):
        s = self.store
        counts = s.one("SELECT COUNT(*) AS n, MIN(ts) AS a, MAX(ts) AS b FROM obs")
        hours = s.one("SELECT COUNT(*) AS n, MIN(ts) AS a, SUM(src='import') AS imported FROM hourly")
        day = s.one("SELECT COUNT(*) AS n FROM obs WHERE ts>?", int(time.time()) - 86400)["n"]
        batt = s.q("SELECT ts/3600*3600 AS t, AVG(batt) AS v FROM obs WHERE ts>? AND batt IS NOT NULL GROUP BY 1 ORDER BY 1",
                   int(time.time()) - 30 * 86400)
        size = sum(p.stat().st_size for p in Path(self.cfg.data).glob("weather.db*"))
        return {"serial": self.listener.serial, "device": self.listener.device, "hub": self.listener.hub,
                "faults": self.listener.faults(), "heard": int(self.listener.heard), "minutes": dict(counts),
                "hours": dict(hours), "day": day, "battery": [[b["t"], round(b["v"], 3)] for b in batt], "size": size,
                "sources": self.sources.status(), "token": bool(self.cfg.token), "lat": self.cfg.lat, "lon": self.cfg.lon,
                "elevation": self.cfg.elevation, "events": s.events(int(time.time()) - 30 * 86400)[:50]}

    def health(self, q):
        o = self.store.last()
        return {"ok": bool(o and time.time() - o["ts"] < 900), "last": o["ts"] if o else None}

    def export(self, q):
        start, end = self.span(q)
        h = self.analysis.history(start, end)
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["time", "temp_c", "temp_min_c", "temp_max_c", "dew_point_c", "feels_like_c", "humidity_pct",
                    "pressure_hpa", "wind_ms", "gust_ms", "wind_dir", "solar_wm2", "uv", "rain_mm", "lightning"])
        for x in h["rows"]:
            w.writerow([self.analysis.local(x[0]).isoformat(), *x[1:]])
        return out.getvalue().encode()


def handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version, sys_version = "weather", ""

        def do_GET(self):
            url = urlsplit(self.path)
            q = {k: v[-1] for k, v in parse_qs(url.query).items()}
            try:
                if url.path in STATIC:
                    p = STATIC[url.path]
                    return self.reply(200, p.read_bytes(), TYPES[p.suffix])
                if url.path == "/api/export.csv":
                    with app.lock:
                        body = app.export(q)
                    return self.reply(200, body, "text/csv; charset=utf-8",
                                      {"Content-Disposition": 'attachment; filename="weather.csv"'})
                route = app.routes.get(url.path)
                if not route:
                    return self.reply(404, b'{"error":"not found"}')
                if url.path in ("/api/live", "/api/health"):
                    body = route(q)
                else:
                    with app.lock:
                        body = route(q)
                code = 503 if url.path == "/api/health" and not body["ok"] else 200
                self.reply(code, json.dumps(body, separators=(",", ":")).encode())
            except (ValueError, OverflowError, OSError) as e:
                if isinstance(e, ConnectionError):
                    return
                if not isinstance(e, ValueError | OverflowError):
                    log.exception("Request failed")
                self.reply(400, b'{"error":"bad request"}')
            except Exception:
                log.exception("Request failed: %s", url.path)
                self.reply(500, b'{"error":"something went wrong"}')

        do_HEAD = do_GET

        def reply(self, code, body, kind="application/json", headers=None):
            zipped = len(body) > 1000 and "gzip" in self.headers.get("Accept-Encoding", "")
            if zipped:
                body = gzip.compress(body, 5)
            self.send_response(code)
            for k, v in {"Content-Type": kind, "Content-Length": len(body), "Cache-Control": "no-cache",
                         "Vary": "Accept-Encoding", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                         "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                    "base-uri 'none'; form-action 'none'", **(headers or {})}.items():
                self.send_header(k, str(v))
            if zipped:
                self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def log_message(self, *a):
            pass

    return Handler


def backups(app):
    """A copy of the database every night, the last seven kept."""
    folder = Path(app.cfg.data) / "backup"
    folder.mkdir(exist_ok=True)
    while True:
        try:
            dest = folder / f"weather-{app.analysis.today().isoformat()}.db"
            if not dest.exists():
                part = folder / "part.tmp"
                part.unlink(missing_ok=True)
                app.store.backup(str(part))
                part.rename(dest)
                for old in sorted(folder.glob("weather-*.db"))[:-7]:
                    old.unlink()
        except Exception:
            log.exception("Backup failed")
        time.sleep(3600)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cfg = config()
    if len(sys.argv) > 1 and sys.argv[1] == "import":
        # Hourly summaries as JSON on stdin, made by tools/import_ha.py
        rows = [{k: x.get(k) for k in HOUR} for x in json.load(sys.stdin)]
        print(Store(str(Path(cfg.data) / "weather.db")).import_hours(rows), "hours imported")
        return
    app = App(cfg)
    app.start()
    threading.Thread(target=backups, args=(app,), daemon=True, name="backups").start()
    log.info("Listening on port %d", cfg.port)
    ThreadingHTTPServer(("", cfg.port), handler(app)).serve_forever()


if __name__ == "__main__":
    main()
