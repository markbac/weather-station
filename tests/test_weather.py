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
from analysis import Analysis  # noqa: E402
from sources import Sources, shift_back  # noqa: E402
from station import Cloud, Listener, gaps, parse  # noqa: E402
from store import Store  # noqa: E402

OBS = [1796371229, 0.12, 0.44, 0.71, 113, 15, 1027.34, 7.33, 94.74, 161, 0.0, 1, 0.5, 1, 0, 0, 2.528, 1]


def cfg(**k):
    return SimpleNamespace(**{"lat": 51.5, "lon": -0.1, "elevation": 20, "tz": ZoneInfo("Europe/London"), "token": "",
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
