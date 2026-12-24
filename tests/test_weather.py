"""python tests/test_weather.py"""
import json
import sys
import tempfile
import time
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

sys.path[:0] = [str(Path(__file__).parent.parent / "app"), str(Path(__file__).parent.parent / "tools")]
import calc  # noqa: E402
import radar  # noqa: E402
from analysis import Analysis  # noqa: E402
from server import App  # noqa: E402
from sources import Sources, order, read_warning, shift_back  # noqa: E402
from station import Cloud, Listener, gaps, parse  # noqa: E402
from store import AIR, Store  # noqa: E402

OBS = [1796371229, 0.12, 0.44, 0.71, 113, 15, 1027.34, 7.33, 94.74, 161, 0.0, 1, 0.5, 1, 0, 0, 2.528, 1]


def cfg(**k):
    return SimpleNamespace(**{"here": (51.5, -0.1), "lat": 51.5, "lon": -0.1, "elevation": 20, "tz": ZoneInfo("Europe/London"), "token": "",
                              "tz_name": "Europe/London", "score_days": 180, "warnings_region": "", **k})


class Formulas(unittest.TestCase):
    def test_known_values(self):
        self.assertAlmostEqual(calc.dew_point(20, 50), 9.3, 1)
        self.assertAlmostEqual(calc.feels_like(0, 80, 5.56), -5.2, 0)  # 20 km/h
        self.assertAlmostEqual(calc.sea_level(1027.2, 65), 1035.2, delta=0.1)
        self.assertEqual(calc.compass(350), "N")
        self.assertEqual(calc.tendency(-4), "falling quickly")

    def test_sun(self):
        rise, sset = calc.sun_times(date(2026, 6, 21), 51.5, -0.1)  # London: 04:43 and 21:21 BST
        self.assertLess(abs(rise - datetime(2026, 6, 21, 3, 43, tzinfo=UTC).timestamp()), 120)
        self.assertLess(abs(sset - datetime(2026, 6, 21, 20, 21, tzinfo=UTC).timestamp()), 120)
        self.assertEqual(calc.sun_times(date(2026, 6, 21), 75, 0), (None, None))

    def test_moon(self):
        self.assertEqual(calc.moon(datetime(2024, 1, 25, 17, tzinfo=UTC).timestamp())["name"], "Full moon")


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = Store(self.dir.name + "/t.db")
        self.addCleanup(self.dir.cleanup)
        self.addCleanup(self.store.db.close)


class Storage(Base):
    def listener(self):
        x = Listener.__new__(Listener)
        import collections
        x.store, x.serial, x.rapid, x.hub, x.device, x.heard = self.store, "", collections.deque(maxlen=9), {}, {}, 0
        return x

    def test_broadcasts(self):
        x = self.listener()

        def send(m, now=1796371240):
            x.receive(json.dumps(m).encode(), now)
        send({"type": "obs_st", "serial_number": "ST-1", "obs": [OBS]})
        send({"type": "obs_st", "serial_number": "ST-2", "obs": [[1796371230, *OBS[1:]]]})  # someone else's station
        send({"type": "obs_st", "serial_number": "ST-1", "obs": [[1, *OBS[1:]], ["x"], None, [1796371231, 1]]})
        x.receive(b"\xff nonsense", 1)
        for _ in range(2):
            send({"type": "rapid_wind", "serial_number": "ST-1", "ob": [1796371239, 2.0, 90]})
        self.assertEqual(len(self.store.minutes(0)), 1)
        self.assertEqual(len(x.rapid), 1)
        self.assertEqual(self.store.last()["temp"], 7.33)

    def test_impossible_values_dropped(self):
        r = parse([*OBS[:7], 99, float("nan"), *OBS[9:]])
        self.assertEqual((r[6], r[7]), (None, None))

    def test_import_never_replaces_a_full_hour(self):
        h = 1796371200
        self.store.import_hours([{"ts": h, "temp": 1.0, "rain": 9}])
        self.store.add_obs([parse([h + i * 60, *OBS[1:]]) for i in range(10)])
        self.assertEqual(self.store.hours()[0]["temp"], 1.0)  # ten minutes don't outrank the imported hour
        self.store.add_obs([parse([h + i * 60, *OBS[1:]]) for i in range(60)])
        self.assertEqual(self.store.hours()[0]["temp"], 7.33)
        self.assertAlmostEqual(self.store.hours()[0]["rain"], 30)
        self.assertEqual(self.store.import_hours([{"ts": h, "temp": 1.0}]), 0)

    def test_gaps(self):
        self.store.add_obs([parse([86400 + i * 60, *OBS[1:]]) for i in range(1440)])
        self.assertEqual(gaps(self.store, 0, 3 * 86400), [0, 2 * 86400])

    def test_fill_from_tempest(self):
        s = Sources(self.store, cfg(token="secret"), SimpleNamespace(serial="ST-1"))
        now = int(time.time())
        asked = []

        def get(path, **p):
            if path == "/stations":
                return {"stations": [{"station_id": 5, "created_epoch": now - 86400 * 2, "devices": [
                    {"device_id": 1, "device_type": "HB"}, {"device_id": 2, "device_type": "ST", "serial_number": "ST-1"}]}]}
            if path == "/better_forecast":
                return {"forecast": {"hourly": [{"time": now + 86400 + 100, "air_temperature": 4, "precip": 0, "wind_avg": 1}]}}
            asked.append(p["time_start"])
            return {"obs": [[p["time_start"], *OBS[1:]]]}
        s.cloud.get = get
        s.fill()
        n = len(asked)
        self.assertGreaterEqual(n, 3)
        s.fill()  # only recent days are asked for again
        self.assertLess(len(asked) - n, n)
        s.tempest_forecast()
        self.assertEqual(self.store.q("SELECT model, lead FROM fc")[0]["lead"], 1)

    def test_token_not_in_errors(self):
        c = Cloud("secret")
        c.BASE = "http://127.0.0.1:9"
        with self.assertRaises(Exception) as e:
            c.get("/stations")
        self.assertNotIn("secret", str(e.exception))


HOUR = 3600
NOW = 1796385600 + 1800  # half past an hour


def air(start, n, **k):
    return {"time": [start + i * HOUR for i in range(n)], **{f: [1.0] * n for f in AIR}, **k}


WARNING = ("Yellow warning of wind affecting North West England", "Lancashire valid from 0600 to 2100", "")


class AirHistory(Base):
    def test_only_past_hours_are_kept_once(self):
        t = NOW - 1800
        self.store.add_air(air(t - 2 * HOUR, 6), NOW)
        self.store.add_air(air(t - 2 * HOUR, 6), NOW)
        self.assertEqual([x["ts"] for x in self.store.air(0, 1 << 40)], [t - 2 * HOUR, t - HOUR, t])

    def test_corrections_replace_but_blanks_do_not(self):
        t = NOW - 1800
        self.store.add_air(air(t, 1), NOW)
        self.store.add_air(air(t, 1, ozone=[7.0], pm10=[None]), NOW)
        x = self.store.air(t, t + 1)[0]
        self.assertEqual((x["ozone"], x["pm10"]), (7.0, 1.0))

    def test_fetch_keeps_the_page_document_as_it_was(self):
        s = Sources(self.store, cfg(), SimpleNamespace(serial=""))
        day = int(time.time()) // 86400 * 86400
        asked = {}

        def om(host, path, **p):
            asked.update(p)
            return {"hourly": air(day - 7 * 86400, 12 * 24)}
        s.om = om
        s.air()
        doc = self.store.get("air")[0]
        self.assertEqual((asked["past_days"], doc["time"][0], len(doc["time"])), (7, day - 86400, 6 * 24))
        self.assertEqual(len(doc["ozone"]), 6 * 24)
        self.assertGreaterEqual(len(self.store.air(0, 1 << 40)), 7 * 24)


class WarningHistory(Base):
    def log(self, now, *items, previous=None):
        self.store.log_warnings("nw", [read_warning(*x) for x in items], now, previous)

    def rows(self):
        return self.store.warnings(0, 1 << 40)

    def test_repeats_are_one_row(self):
        for i in range(4):
            self.log(NOW + i * 600, WARNING)
        self.assertEqual([(x["first"], x["last"], x["level"], x["kind"]) for x in self.rows()],
                         [(NOW, NOW + 1800, "yellow", "wind")])

    def test_changed_text_or_a_return_is_a_new_row(self):
        self.log(NOW, WARNING)
        self.log(NOW + 600, (WARNING[0], "Cumbria", ""), previous=NOW)
        self.assertEqual(len(self.rows()), 2)
        self.log(NOW + 4 * HOUR, WARNING, previous=NOW + 4 * HOUR - 600)
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(self.rows()[0]["first"], NOW + 4 * HOUR)

    def test_an_outage_does_not_split_a_warning(self):
        self.log(NOW, WARNING)
        self.log(NOW + 6 * HOUR, WARNING, previous=NOW)
        self.assertEqual([(x["first"], x["last"]) for x in self.rows()], [(NOW, NOW + 6 * HOUR)])

    def test_a_failed_fetch_changes_nothing(self):
        import sources
        s = Sources(self.store, cfg(warnings_region="nw"), SimpleNamespace(serial=""))
        real = sources.fetch
        self.addCleanup(setattr, sources, "fetch", real)
        sources.fetch = lambda *a, **k: (f"<rss><channel><title>NW</title><item><title>{WARNING[0]}</title><description>"
                                         f"{WARNING[1]}</description><link>https://bad.example/</link></item></channel></rss>").encode()
        s.warnings()
        before = self.rows()
        self.assertEqual((len(before), before[0]["link"]), (1, ""))
        sources.fetch = lambda *a, **k: 1 / 0
        with self.assertRaises(ZeroDivisionError):
            s.warnings()
        self.assertEqual(self.rows(), before)

    def test_worst_first_and_unknown_colour_last(self):
        w = [read_warning(f"{c} warning of rain affecting X", "", "") for c in ("Purple", "Yellow", "Red", "Amber")]
        self.assertEqual([x["level"] for x in order(w)], ["red", "amber", "yellow", ""])


class Api(Base):
    def setUp(self):
        super().setUp()
        self.app = App(cfg(data=self.dir.name, port=0), listen=False)
        self.addCleanup(self.app.store.db.close)
        self.t = int(time.time()) // HOUR * HOUR

    def test_air_default_range(self):
        t, st = self.t, self.app.store
        st.add_air(air(t - 9 * 24 * HOUR, 9 * 24), t)  # up to an hour ago
        st.db.execute("DELETE FROM air WHERE ts=?", (t - 5 * HOUR,))
        st.put("air", air(t - 24 * HOUR, 6 * 24, ozone=[9.0] * 144))
        d = self.app.air({})
        self.assertFalse(d["daily"])
        self.assertLessEqual(abs(d["time"][0] - (time.time() - 7 * 86400)), HOUR)
        self.assertLessEqual(abs(d["time"][-1] - (time.time() + 4 * 86400)), HOUR)
        self.assertEqual({b - a for a, b in zip(d["time"], d["time"][1:], strict=False)}, {HOUR})
        at = dict(zip(d["time"], d["values"]["ozone"], strict=True))
        self.assertEqual((at[t - 5 * HOUR], at[t - HOUR], at[t + HOUR]), (None, 1.0, 9.0))
        self.assertEqual(d["forecastFrom"], t)  # not fetched since, so this hour is still a forecast
        self.assertEqual({f["key"] for f in d["fields"]}, set(AIR))

    def test_air_daily_highest_across_a_clock_change(self):
        # 25 October 2026 lasts 25 hours in the UK
        day = int(datetime(2026, 10, 25, tzinfo=ZoneInfo("Europe/London")).timestamp())
        self.app.store.add_air(air(day, 26, ozone=[1.0] * 24 + [8.0, 5.0]), day + 30 * HOUR)
        d = self.app.air({"from": day - 40 * 86400, "to": day + 2 * 86400})
        self.assertEqual((d["daily"], d["time"], d["values"]["ozone"]), (True, [day, day + 25 * HOUR], [8.0, 5.0]))
        self.assertIsNone(d["forecastFrom"])

    def test_air_with_nothing_stored(self):
        d = self.app.air({})
        self.assertEqual((d["time"], d["first"], d["forecastFrom"]), ([], None, None))

    def test_bad_ranges(self):
        for q in ({"from": 5, "to": 5}, {"from": -1, "to": 5}, {"from": 0, "to": 1 << 50}, {"from": "x"}):
            for route in (self.app.air, self.app.warnings):
                with self.assertRaises(ValueError):
                    route(q)

    def test_warnings(self):
        w = [read_warning(*WARNING), read_warning("Red warning of snow affecting X", "Cumbria", "")]
        self.app.store.put("warnings", {"region": "NW", "items": w})
        self.app.store.log_warnings("nw", w, self.t, None)
        self.assertEqual([x["level"] for x in self.app.warnings({})["items"]], ["red", "yellow"])
        self.assertEqual([x["level"] for x in self.app.warnings({"area": "lancashire"})["items"]], ["yellow"])
        self.assertEqual(len(self.app.warnings({"from": self.t - 60, "to": self.t + 60})["items"]), 2)
        self.assertEqual(self.app.warnings({"from": self.t - 600, "to": self.t - 60})["items"], [])

    def test_warnings_stored_before_the_upgrade(self):
        self.app.store.put("warnings", {"region": "NW", "items": [{"title": WARNING[0], "text": "", "link": ""}]})
        self.assertEqual(self.app.warnings({})["items"][0]["level"], "yellow")
        self.assertEqual(self.app.now({})["warnings"]["items"][0]["level"], "yellow")


class Findings(Base):
    def test_correction_learns_a_bias(self):
        t0 = int(time.time()) // 3600 * 3600 - 40 * 86400
        hours, fc = [], []
        for i in range(40 * 24 - 2):
            t, temp = t0 + i * 3600, 10 + (i % 24) / 4
            hours.append({"ts": t, "temp": temp, "rain": 0, "wind": 1, "gust": 2})
            fc += [(t, "ukmo_seamless", 1, temp + 2, 0, 4, 8), (t, "ecmwf_ifs025", 1, temp - 1, 0, 4, 8)]
        self.store.import_hours(hours)
        self.store.add_fc(fc)
        s = Analysis(self.store, cfg()).scores()
        self.assertEqual(s["blend"]["raw"], {"ukmo_seamless": 2.0, "ecmwf_ifs025": 1.0})
        self.assertLess(s["blend"]["mae"], 0.2)
        self.assertEqual(s["wind"]["wind"], 0.25)

    def test_spells_stop_at_missing_days(self):
        d = [{"d": f"2026-01-{x:02}", "rain": y} for x, y in ((1, 0), (2, 0), (4, 0), (5, 3), (6, 4))]
        s = Analysis._spells(d)
        self.assertEqual((s["dry"]["n"], s["wet"]["n"], s["now"]["kind"]), (2, 2, "wet"))

    def test_rain_moves_to_the_start_of_its_hour(self):
        self.assertEqual(shift_back({"time": [0, 1, 2], "rain": [9, 5, 7]}, {"rain"}), {"time": [0, 1], "rain": [5, 7]})

    def test_empty_database(self):
        a = Analysis(self.store, cfg())
        self.assertIsNone(a.now())
        self.assertIsNone(a.forecast())
        a.report(0)
        a.history(0, 10**6)


def blobs(shift, level=3):
    """Showers of different shapes, moved by (cells east, cells south)."""
    g = bytearray(radar.SIDE ** 2)
    for cx, cy, rx, ry in ((50, 78, 9, 5), (40, 50, 6, 11), (70, 110, 14, 4), (100, 60, 5, 5), (90, 95, 4, 9)):
        for y in range(radar.SIDE):
            for x in range(radar.SIDE):
                if ((x - cx - shift[0]) / rx) ** 2 + ((y - cy - shift[1]) / ry) ** 2 <= 1:
                    g[y * radar.SIDE + x] = level
    return bytes(g)


def png(w, h, px, kind=6):
    import struct
    import zlib
    chunk = lambda k, b: struct.pack(">I", len(b)) + k + b + struct.pack(">I", zlib.crc32(k + b))  # noqa: E731
    raw = b"".join(b"\0" + bytes(v for p in px[y * w:(y + 1) * w] for v in p) for y in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, kind, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class Rain(Base):
    NOW = 1798000200  # on a quarter hour

    def dry(self, **k):
        t = self.NOW // 900 * 900
        return {"time": [t + i * 900 for i in range(17)], "rain": [k.get(f"q{i}", 0) for i in range(17)]}

    def test_motion_and_arrival(self):
        frames = [(self.NOW - 1800 + i * 600, blobs((4 * i, 0))) for i in range(4)]  # east, 4 cells in ten minutes
        r = radar.read(frames, 53)
        self.assertEqual(r["from"], 270)
        self.assertAlmostEqual(r["speed"], 4 * 6 * radar.cell_km(53), delta=4)
        # The nearest edge is at 50 + 9 + 12 = 71, so 9 cells away: about 22 minutes.
        o = radar.outlook(self.NOW, False, r, self.dry())
        self.assertEqual((o["source"], o["level"]), ("radar", 3))
        self.assertAlmostEqual((o["start"] - self.NOW) / 60, 22, delta=6)
        self.assertGreater(o["stop"], o["start"] + 1200)
        self.assertTrue(radar.words(o, str).startswith("Rain in about 2"), radar.words(o, str))

    def test_rain_going_away_is_not_announced(self):
        frames = [(self.NOW - 1800 + i * 600, blobs((-4 * i, 0))) for i in range(4)]
        frames = [(t, bytes(v if i % radar.SIDE < 78 else 0 for i, v in enumerate(g))) for t, g in frames]
        self.assertIsNone(radar.outlook(self.NOW, False, radar.read(frames, 53), self.dry())["start"])

    def test_no_clear_way_uses_the_forecast(self):
        import random
        rnd = random.Random(1)
        frames = [(self.NOW - 1200 + i * 600, bytes(3 if rnd.random() < 0.03 else 0 for _ in range(radar.SIDE ** 2))) for i in range(3)]
        r = radar.read(frames, 53)
        self.assertIsNone(r["steps"])
        o = radar.outlook(self.NOW, False, r, self.dry(q2=0.4, q3=0.3))
        self.assertEqual((o["start"], o["stop"], o["source"]), (self.dry()["time"][2], self.dry()["time"][4], "forecast"))

    def test_old_radar_and_no_data(self):
        r = {"ts": self.NOW - 3600, "steps": [[self.NOW, 5, 1.0]]}
        self.assertIsNone(radar.outlook(self.NOW, False, r, self.dry())["start"])
        o = radar.outlook(self.NOW, False, None, None)
        self.assertEqual((o["steps"], radar.words(o, str)), ([], "No rain forecast has arrived yet"))

    def test_station_decides_about_now(self):
        wet = {"ts": self.NOW, "steps": [[self.NOW + i * 300, 3 if i < 5 else 0, 1.0 if i < 5 else 0] for i in range(14)]}
        o = radar.outlook(self.NOW, True, wet, self.dry())
        self.assertEqual((o["start"], o["stop"]), (self.NOW, self.NOW + 1500))
        o = radar.outlook(self.NOW, True, None, self.dry())  # the forecast sees no rain at all, so it can't say
        self.assertEqual((o["stop"], radar.words(o, str)), (None, "Raining"))

    def test_png_and_grid(self):
        cyan, clear = (0, 100, 230, 255), (0, 0, 0, 0)
        tile = png(256, 256, [cyan] * 256 * 256)
        g = radar.grid(lambda x, y: tile, 53, -2)
        self.assertEqual((len(g), set(g)), (radar.SIDE ** 2, {2}))
        self.assertEqual(set(radar.grid(lambda x, y: png(256, 256, [clear] * 256 * 256), 53, -2)), {0})
        for bad in (b"", b"<html>", tile[:200]):
            with self.assertRaises(Exception):
                radar.decode_png(bad)

    def test_tiles_are_shared_and_limited(self):
        asked = []
        t = radar.Tiles(lambda url: asked.append(url) or b"\x89PNG", lambda: ("https://x", {100: "/p"}))
        self.assertEqual((t.tile(100, 7, 1, 2), t.tile(100, 7, 1, 2)), (b"\x89PNG",) * 2)
        self.assertEqual(asked, ["https://x/p/256/7/1/2/2/0_0.png"])
        for bad in ((101, 7, 1, 2), (100, 8, 1, 2), (100, 7, 128, 2)):
            with self.assertRaises(ValueError):
                t.tile(*bad)
        got = [t.tile(100, 7, i, 9) for i in range(80)]
        self.assertEqual((got.count(None), len(asked)), (11, 70))

    def test_api(self):
        app = App(cfg(data=self.dir.name, port=0), listen=False)
        self.addCleanup(app.store.db.close)
        self.assertEqual(app.rain_next({})["text"], "No rain forecast has arrived yet")
        now = int(time.time())
        app.store.put("radar", {"ts": now - 300, "steps": [[now // 300 * 300 + i * 300, 2 if 3 <= i < 6 else 0, 0.9] for i in range(-1, 14)],
                                "speed": 40, "from": 270, "px": [1, 0], "host": "h", "frames": []})
        small = app.rain_next({})
        self.assertEqual((small["raining"], small["level"], small["source"]), (False, 2, "radar"))
        self.assertTrue(9 <= small["in"] <= 15, small)
        self.assertLess(len(json.dumps(small)), 300)
        self.assertEqual(app.rain({})["radar"]["from"], "W")


class Import(unittest.TestCase):
    def test_hourly_rain(self):
        try:
            from import_ha import hourly_rain
        except ImportError:
            self.skipTest("needs websockets")
        day = int(datetime(2026, 11, 30, tzinfo=UTC).timestamp())
        # Yesterday's 0.38 lingers after midnight; hours 3 and 4 are missing while 2 mm fell.
        total = {0: (0, 0.38), 1: (0, 0), 2: (0, 1), 5: (3, 3.5), 6: (3.5, 3.5)}
        got = hourly_rain({day + k * 3600: v for k, v in total.items()}, ZoneInfo("Europe/London"))
        self.assertEqual([got[day + k * 3600] for k in total], [0, 0, 1, 2.5, 0])


if __name__ == "__main__":
    unittest.main()
