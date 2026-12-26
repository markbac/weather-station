# Displays use Weather Station: design

Date: 2026-12-26. Status: approved in conversation, with two changes asked for: a 14-day forecast and a backup forecast.

## Why

LumaBoard and homelab-unified each fetch and work out the same weather. Weather Station should do it once, so that every
screen shows the same figures, and the displays only show them.

## Approaches

| Approach | Trade-off |
|---|---|
| **Weather Station serves everything, displays keep only a basic backup (picked)** | One set of figures. The backup is a little duplicate code, kept because the user asked for it. |
| No backup in the displays | Least code, but no forecast when Weather Station is off. The user turned this down. |
| Shared code copied into each project | The duplicates stay, only tidier. |

## Weather Station

- Forecast, models and ensemble cover 14 days. Two of the five models reach that far, so later days are less certain.
- Backup provider: Bright Sky (German weather service, no key). Fetched only once Open-Meteo's forecast is over 3 hours old. Its hours
  replace the old ones, and old Open-Meteo hours are used beyond its 10 days. `/api/forecast` gives `source`: `open-meteo` or `bright-sky`.
- The pressure and rain map for LumaStrip moves here from LumaBoard: `/api/map?f=0..3` and `/api/map/anim`, with the same replies.
  The rain uses the radar pictures already fetched.

- Asked for while building: full air quality (carbon monoxide, sulphur dioxide, nitrogen monoxide, ammonia and dust added) and a Compare
  page: forecast against station, and station against real airports, rain gauges and air monitors nearby (`app/nearby.py`).

## Displays

- LumaBoard: forecast, air, pollen, warnings and strip maps come from Weather Station. `/api/strip*` keep their addresses and
  shapes, so the strip needs no new firmware. The direct Tempest option goes.
- homelab-unified: its server passes on a fixed list of Weather Station replies; the browser no longer contacts weather sites. Its
  Tempest, Met Office and weather history code goes. The old history file is left on disk.
- Backup: when Weather Station doesn't answer, each display's server asks Open-Meteo for a basic forecast and says so.

## Not included

LumaStrip talking to Weather Station itself (needs flashing by USB), flights, LumaBoard's place search and breaking news.

## Done when

Tests pass in each project, live replies match what the displays showed before (apart from the corrected forecast), each is
deployed with a rollback copy, and the backup has been seen working with Weather Station unreachable.
