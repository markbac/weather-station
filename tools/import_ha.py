"""Turn Home Assistant's long-term statistics for the Tempest into hourly rows for `server.py import`.

    python tools/import_ha.py ws://HOST:8123 TOKEN_FILE [sensor prefix] > hours.json

Needs `pip install websockets`. Run it where the Home Assistant token is kept; the token never goes to the server.
"""

import asyncio
import json
import sys
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

import websockets

FIELDS = {"temperature": "temp", "relative_humidity": "rh", "pressure_barometric": "pres", "wind_speed_avg": "wind",
          "wind_gust": "gust", "solar_radiation": "solar", "uv_index": "uv", "precipitation_today": "total",
          "lightning_count_last_1_hr": "strikes"}


def hourly_rain(total: dict, tz) -> dict:
    """Rain per hour from the running daily total's hourly {ts: (min, max)}.

    The total resets a little after midnight, so the first hour is taken from where the second one starts. Rain that
    fell while Home Assistant wasn't recording is added to the next hour it has.
    """
    days = defaultdict(list)
    for ts in sorted(total):
        days[datetime.fromtimestamp(ts, tz).date()].append(ts)
    out = {}
    for hours in days.values():
        level = 0.0  # running total at the start of this hour
        for i, ts in enumerate(hours):
            lo, hi = total[ts]
            nxt = hours[i + 1] if i + 1 < len(hours) else None
            first = datetime.fromtimestamp(ts, tz).hour == 0
            end = total[nxt][0] if nxt == ts + 3600 else (lo if first else hi)
            out[ts] = round(max(0.0, end - level), 3)
            level = max(level, end)
    return out


async def read(url, token, prefix):
    async with websockets.connect(url + "/api/websocket", max_size=None) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "auth", "access_token": token}))
        if json.loads(await ws.recv())["type"] != "auth_ok":
            raise SystemExit("Home Assistant refused the token")
        n = 0

        async def call(**k):
            nonlocal n
            n += 1
            await ws.send(json.dumps({"id": n, **k}))
            while (m := json.loads(await ws.recv())).get("id") != n:
                pass
            if not m["success"]:
                raise SystemExit(m["error"])
            return m["result"]

        tz = ZoneInfo((await call(type="get_config"))["time_zone"])
        ids = {f"sensor.{prefix}_{k}": v for k, v in FIELDS.items()}
        return tz, {ids[k]: v for k, v in (await call(
            type="recorder/statistics_during_period", start_time="2015-01-01T00:00:00Z", period="hour",
            statistic_ids=list(ids), units={"speed": "m/s", "temperature": "°C", "pressure": "hPa"})).items()}


def rows(tz, stats):
    out = defaultdict(dict)
    total = {}
    for name, vals in stats.items():
        for x in vals:
            ts = int(x["start"] / 1000)
            if name == "total":
                total[ts] = (x["min"], x["max"])
            elif name == "strikes":
                out[ts]["strikes"] = int(x.get("state") or 0)  # as it stood at the end of the hour
            elif x.get("mean") is not None:
                out[ts][name] = round(x["max"] if name in ("gust", "uv") else x["mean"], 3)
                if name == "temp":
                    out[ts]["tmin"], out[ts]["tmax"] = x["min"], x["max"]
    for ts, v in hourly_rain(total, tz).items():
        out[ts]["rain"] = v
        out[ts]["wet"] = None
    return [{"ts": ts, "strikes": 0, **v} for ts, v in sorted(out.items()) if v.get("temp") is not None]


if __name__ == "__main__":
    with open(sys.argv[2]) as f:
        secret = f.read().strip()
    json.dump(rows(*asyncio.run(read(sys.argv[1], secret, sys.argv[3] if len(sys.argv) > 3 else "1lg"))), sys.stdout)
