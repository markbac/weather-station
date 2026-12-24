"""Weather formulas, plus sun and moon. Temperatures in °C, wind in m/s, pressure in hPa, rain in mm."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta

COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
BEAUFORT = [(0.5, "Calm"), (1.6, "Light air"), (3.4, "Light breeze"), (5.5, "Gentle breeze"), (8.0, "Moderate breeze"),
            (10.8, "Fresh breeze"), (13.9, "Strong breeze"), (17.2, "Near gale"), (20.8, "Gale"), (24.5, "Severe gale"),
            (28.5, "Storm"), (32.7, "Violent storm"), (999, "Hurricane force")]


def mean(vals):
    v = [x for x in vals if x is not None]
    return sum(v) / len(v) if v else None


def quantile(vals, q):
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    k = (len(v) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def compass(deg):
    return None if deg is None else COMPASS[int((deg + 11.25) % 360 // 22.5)]


def beaufort(ms):
    for i, (top, name) in enumerate(BEAUFORT):
        if ms < top:
            return i, name
    return 12, BEAUFORT[-1][1]


def sat_vp(t):
    """Saturation vapour pressure, hPa."""
    return 6.112 * math.exp(17.62 * t / (243.12 + t))


def dew_point(t, rh):
    if t is None or not rh:
        return None
    g = math.log(rh / 100) + 17.62 * t / (243.12 + t)
    return 243.12 * g / (17.62 - g)


def vpd(t, rh):
    """Vapour pressure deficit, hPa: how strongly the air dries things."""
    return None if t is None or rh is None else sat_vp(t) * (1 - rh / 100)


def abs_humidity(t, rh):
    """Grams of water per cubic metre of air."""
    return None if t is None or rh is None else 216.7 * sat_vp(t) * rh / 100 / (273.15 + t)


def wet_bulb(t, rh):
    """Stull (2011)."""
    if t is None or rh is None:
        return None
    return (t * math.atan(0.151977 * math.sqrt(rh + 8.313659)) + math.atan(t + rh) - math.atan(rh - 1.676331)
            + 0.00391838 * rh**1.5 * math.atan(0.023101 * rh) - 4.686035)


def feels_like(t, rh, wind):
    """Wind chill when cold and breezy, heat index when hot, otherwise the air temperature."""
    if t is None:
        return None
    kmh = (wind or 0) * 3.6
    if t <= 10 and kmh > 4.8:
        return 13.12 + 0.6215 * t - 11.37 * kmh**0.16 + 0.3965 * t * kmh**0.16
    if t >= 26.7 and rh is not None and rh >= 40:
        f = t * 9 / 5 + 32
        hi = (-42.379 + 2.04901523 * f + 10.14333127 * rh - 0.22475541 * f * rh - 6.83783e-3 * f * f
              - 5.481717e-2 * rh * rh + 1.22874e-3 * f * f * rh + 8.5282e-4 * f * rh * rh - 1.99e-6 * f * f * rh * rh)
        return (hi - 32) * 5 / 9
    return t


def sea_level(p, elevation):
    return None if p is None else p * math.exp(elevation / 8434)


def tendency(change):
    """Met Office wording for a three-hour pressure change."""
    if change is None:
        return None
    a = abs(change)
    if a < 0.1:
        return "steady"
    way = "rising" if change > 0 else "falling"
    if a < 1.6:
        return f"{way} slowly"
    if a < 3.6:
        return way
    return f"{way} quickly" if a <= 6 else f"{way} very rapidly"


def sun_times(day: date, lat: float, lon: float, zenith=90.833):
    """Sunrise and sunset as unix seconds (NOAA), or None where the sun doesn't cross the horizon."""
    out = []
    for rising in (True, False):
        frac = 0.25 if rising else 0.75
        for _ in range(3):
            n = day.toordinal() - date(2000, 1, 1).toordinal() - 0.5 + frac
            g = math.radians((357.529 + 0.98560028 * n) % 360)
            q = (280.459 + 0.98564736 * n) % 360
            lam = math.radians(q + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))
            e = math.radians(23.439 - 3.6e-7 * n)
            dec = math.asin(math.sin(e) * math.sin(lam))
            ra = math.degrees(math.atan2(math.cos(e) * math.sin(lam), math.cos(lam)))
            eot = ((q - ra + 180) % 360 - 180) / 360  # days
            c = (math.cos(math.radians(zenith)) - math.sin(math.radians(lat)) * math.sin(dec)) / (
                math.cos(math.radians(lat)) * math.cos(dec))
            if not -1 <= c <= 1:
                return None, None
            h = math.degrees(math.acos(c)) / 360
            frac = 0.5 - lon / 360 - eot + (-h if rising else h)
        midnight = datetime(day.year, day.month, day.day, tzinfo=UTC)
        out.append(int((midnight + timedelta(days=frac)).timestamp()))
    return out[0], out[1]


def clear_sky(ts, lat, lon):
    """Rough clear-sky sunlight on level ground, W/m² (Haurwitz)."""
    n = ts / 86400 + 2440587.5 - 2451545.0
    g = math.radians((357.529 + 0.98560028 * n) % 360)
    q = (280.459 + 0.98564736 * n) % 360
    lam = math.radians(q + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))
    e = math.radians(23.439)
    dec = math.asin(math.sin(e) * math.sin(lam))
    ra = math.degrees(math.atan2(math.cos(e) * math.sin(lam), math.cos(lam)))
    gmst = (280.46062 + 360.98564737 * n) % 360
    ha = math.radians(gmst + lon - ra)
    la = math.radians(lat)
    cosz = math.sin(la) * math.sin(dec) + math.cos(la) * math.cos(dec) * math.cos(ha)
    return 1098 * cosz * math.exp(-0.057 / cosz) if cosz > 0.01 else 0.0


MOONS = ["New moon", "Waxing crescent", "First quarter", "Waxing gibbous", "Full moon", "Waning gibbous",
         "Last quarter", "Waning crescent"]


def moon(ts):
    age = ((ts - 947182440) / 86400 / 29.530588853) % 1
    return {"phase": round(age, 3), "lit": round((1 - math.cos(2 * math.pi * age)) / 2 * 100),
            "name": MOONS[int((age * 8 + 0.5) % 8)], "days_to_full": round(((0.5 - age) % 1) * 29.53, 1)}


# WMO weather codes: (words, icon, how bad it is when choosing one code for a whole day)
CODES = {0: ("Clear", "clear", 0), 1: ("Mostly clear", "clear", 1), 2: ("Partly cloudy", "partly", 2),
         3: ("Cloudy", "cloud", 3), 45: ("Fog", "fog", 4), 48: ("Freezing fog", "fog", 5),
         51: ("Light drizzle", "drizzle", 6), 53: ("Drizzle", "drizzle", 7), 55: ("Heavy drizzle", "drizzle", 8),
         56: ("Freezing drizzle", "sleet", 14), 57: ("Freezing drizzle", "sleet", 15),
         61: ("Light rain", "rain", 9), 63: ("Rain", "rain", 11), 65: ("Heavy rain", "rain", 13),
         66: ("Freezing rain", "sleet", 16), 67: ("Freezing rain", "sleet", 17), 71: ("Light snow", "snow", 18),
         73: ("Snow", "snow", 19), 75: ("Heavy snow", "snow", 20), 77: ("Snow grains", "snow", 18),
         80: ("Light showers", "rain", 8), 81: ("Showers", "rain", 10), 82: ("Heavy showers", "rain", 13),
         85: ("Snow showers", "snow", 18), 86: ("Heavy snow showers", "snow", 20),
         95: ("Thunderstorm", "thunder", 21), 96: ("Thunder with hail", "thunder", 22),
         99: ("Thunder with hail", "thunder", 23)}


def code_info(code):
    return CODES.get(code, ("Unknown", "cloud", 3))
