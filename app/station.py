"""The Tempest station: live broadcasts on the home network, and (with a token) its history from Tempest's servers."""

from __future__ import annotations

import collections
import json
import logging
import math
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("station")
PORT = 50222
# Plausible range for each reading; anything outside is dropped.
LIMITS = {"lull": (0, 110), "wind": (0, 110), "gust": (0, 110), "dir": (0, 360), "pres": (800, 1100), "temp": (-50, 55),
          "rh": (0, 100), "lux": (0, 250000), "uv": (0, 20), "solar": (0, 1800), "rain": (0, 30), "ptype": (0, 3),
          "ldist": (0, 63), "strikes": (0, 1000), "batt": (0, 4)}
# Position of each reading in an obs_st row.
INDEX = {"lull": 1, "wind": 2, "gust": 3, "dir": 4, "pres": 6, "temp": 7, "rh": 8, "lux": 9, "uv": 10, "solar": 11,
         "rain": 12, "ptype": 13, "ldist": 14, "strikes": 15, "batt": 16}
SENSOR_FAULTS = {0x1: "lightning sensor failed", 0x2: "lightning sensor noise", 0x4: "lightning sensor disturbed",
                 0x8: "pressure sensor failed", 0x10: "temperature sensor failed", 0x20: "humidity sensor failed",
                 0x40: "wind sensor failed", 0x80: "rain sensor failed", 0x100: "light sensor failed"}


def number(x):
    return isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x)


def parse(row) -> list | None:
    """An obs_st row as a storage row, or None if it isn't one."""
    if not isinstance(row, list) or len(row) < 17 or not number(row[0]):
        return None
    out = [int(row[0])]
    for k, i in INDEX.items():
        lo, hi = LIMITS[k]
        out.append(row[i] if number(row[i]) and lo <= row[i] <= hi else None)
    return out


class Listener(threading.Thread):
    def __init__(self, store, serial: str = "", port: int = PORT):
        super().__init__(name="tempest-udp", daemon=True)
        self.store, self.serial = store, serial
        self.rapid = collections.deque(maxlen=400)  # (time, speed, direction) every 3 s
        self.hub: dict = {}
        self.device: dict = {}
        self.heard = 0.0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)  # shared with Wattson on the same machine
        self.sock.bind(("", port))

    def run(self):
        while True:
            try:
                data, _ = self.sock.recvfrom(8192)
                self.receive(data)
            except Exception:  # one bad packet must not end the thread
                log.exception("Couldn't handle a broadcast")
                time.sleep(0.1)

    def receive(self, data: bytes, now: float | None = None) -> None:
        now = now or time.time()
        try:
            m = json.loads(data)
        except ValueError:
            return
        if not isinstance(m, dict):
            return
        kind, sn = m.get("type"), str(m.get("serial_number"))
        if kind == "hub_status":
            if not self.device or m.get("serial_number") == self.device.get("hub_sn"):
                self.hub = {k: m.get(k) for k in ("serial_number", "firmware_revision", "uptime", "rssi", "timestamp")}
            return
        if not sn.startswith("ST-"):
            return
        if not self.serial:
            self.serial = sn
            log.info("Using station %s", sn)
        if sn != self.serial:
            return
        if kind == "rapid_wind":
            ob = m.get("ob")
            if isinstance(ob, list) and len(ob) >= 3 and all(map(number, ob[:3])) and 0 <= ob[1] < 110:
                if abs(ob[0] - now) < 120 and (not self.rapid or ob[0] > self.rapid[-1][0]):  # each can arrive twice
                    self.rapid.append((int(ob[0]), ob[1], ob[2] % 360))
                    self.heard = now
        elif kind == "obs_st":
            rows = [parse(r) for r in m.get("obs") or []]
            rows = [r for r in rows if r and now - 86400 < r[0] < now + 300]
            self.store.add_obs(rows)
            self.heard = now
        elif kind == "device_status":
            self.device = {k: m.get(k) for k in ("serial_number", "hub_sn", "uptime", "voltage", "firmware_revision",
                                                 "rssi", "hub_rssi", "sensor_status", "timestamp")}
        elif kind in ("evt_strike", "evt_precip"):
            e = m.get("evt")
            if isinstance(e, list) and e and number(e[0]) and abs(e[0] - now) < 3600:
                if kind == "evt_strike" and len(e) >= 2 and number(e[1]):
                    self.store.add_event(int(e[0]), "strike", {"km": e[1]})
                elif kind == "evt_precip":
                    self.store.add_event(int(e[0]), "rain", {})

    def faults(self) -> list[str]:
        s = self.device.get("sensor_status")
        return [name for bit, name in SENSOR_FAULTS.items() if isinstance(s, int) and s & bit]


class Cloud:
    """Tempest's own web service. Only used when a token is set."""

    BASE = "https://swd.weatherflow.com/swd/rest"

    def __init__(self, token: str):
        self.token = token
        self.station = self.device = None
        self.created = None

    def get(self, path, **params):
        url = f"{self.BASE}{path}?{urllib.parse.urlencode({**params, 'token': self.token})}"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "weather-station"}),
                                        timeout=40) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Tempest answered {e.code} for {path}") from None  # the address holds the token

    def discover(self, serial: str = "") -> None:
        for st in self.get("/stations").get("stations") or []:
            for d in st.get("devices") or []:
                if d.get("device_type") == "ST" and (not serial or d.get("serial_number") == serial):
                    self.station, self.device, self.created = st["station_id"], d["device_id"], st.get("created_epoch")
                    return
        raise RuntimeError("No Tempest station found for this token")

    def observations(self, start: int, end: int) -> list[list]:
        """At most a day at a time, which is the limit for one-minute readings."""
        body = self.get(f"/observations/device/{self.device}", time_start=start, time_end=end)
        return [r for r in map(parse, body.get("obs") or []) if r]

    def forecast(self) -> list[dict]:
        body = self.get("/better_forecast", station_id=self.station, units_temp="c", units_wind="mps",
                        units_pressure="mb", units_precip="mm", units_distance="km")
        return (body.get("forecast") or {}).get("hourly") or []


def gaps(store, start: int, end: int) -> list[int]:
    """Start times of the UTC days in the range that have fewer than 98% of their minutes."""
    have = {r["d"]: r["n"] for r in store.q(
        "SELECT ts/86400 AS d, COUNT(*) AS n FROM obs WHERE ts>=? AND ts<? GROUP BY 1", start // 86400 * 86400, end)}
    out = []
    for d in range(start // 86400, (end - 1) // 86400 + 1):
        due = (min(end, (d + 1) * 86400) - d * 86400) / 60
        if have.get(d, 0) < due * 0.98:
            out.append(d * 86400)
    return out
