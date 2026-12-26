# Weather Station

Live readings from the Tempest, a forecast corrected with the station's own history, and analysis of both.

- The station is heard directly: its hub broadcasts on UDP 50222. No account or internet needed for live readings.
- Hourly history from August 2026 was imported from Home Assistant with `tools/import_ha.py`.
- Forecasts, past forecasts, air quality and the 1991 to 2020 climate come from Open-Meteo (free, no key). It is sent the
  position rounded to 0.1 degree, about 10 km. Warnings come from the Met Office's public feed for the region.
- Forecasts run 14 days ahead. If Open-Meteo is down for 3 hours, [Bright Sky](https://brightsky.dev/) (German weather service, free, no key,
  10 days) takes over until it is back. It is sent the same rounded position.
- Rain radar comes from [RainViewer](https://www.rainviewer.com/) (free for personal use, credit needed), through this server so
  every screen shares the same pictures.
- Air quality and pollen (hourly) and every weather warning are kept from 24 December 2026 on. Air quality is modelled for
  the area, not measured here.
- `data/weather.db` holds everything. A copy is made nightly in `data/backup`, the last seven kept, on the same disk.
- Read only, with no login. Keep it on the home network.

## Run it

On any Linux machine with Docker, on any network:

    git clone https://github.com/markbac/weather-station.git && cd weather-station
    mkdir -p data && cp .env.example .env      # then put your position in .env
    docker compose up -d --build

Then open `http://<that machine>:8093/`. It must be on the same network as the Tempest hub to hear it. Set `PUID` and
`PGID` in `.env` if your user is not 1000.

## Settings (`.env`)

`LATITUDE`, `LONGITUDE` (give 3 or more decimals: the radar uses them here, and everything sent out is rounded), `ELEVATION` in metres, `TZ`, `STATION_SERIAL`, `WARNINGS_REGION`
(Met Office region code, such as `nw`), and optionally `TEMPEST_TOKEN`.

With a token the page also fetches the station's whole minute-by-minute history, fills gaps and scores Tempest's own
forecast. To add one: run `tools/set-token.sh` from the folder with `compose.yaml` in it

## When will it rain?

The last half hour of radar shows which way the rain is moving. The newest picture is moved along that way for the next hour, and
the forecast covers the three hours after. The station itself decides whether it is raining now. Showers can grow or fade on the
way, so the first half hour is the most reliable. If the rain has no clear direction, the forecast is used throughout.

## How the local forecast works

For each model, the usual error at each hour of the day over the last 30 days is removed, then the models are averaged
with the more accurate ones counting for more. The next few hours also start from the live reading. The Accuracy tab
scores this by replaying each past day with only what was known beforehand.

## Checking against real measurements

The Compare tab puts the station, the day-ahead forecast and real measurements nearby side by side, over 7 to 180 days: two or three
airports (within 60 km, worldwide, from the [Iowa Environmental Mesonet](https://mesonet.agron.iastate.edu/)), three
[Environment Agency](https://environment.data.gov.uk/hydrology/) rain gauges (within 25 km, England) and three
[UK-AIR](https://uk-air.defra.gov.uk/) air quality monitors (within 40 km, UK). They are found automatically, need no key, and
`SCORE_DAYS` of history is fetched the first time. Rain and air data are under the Open Government Licence.

Temperature normals are moved, and rain normals scaled, by the difference between the station and ERA5 on shared days.

## For other displays

- `/api/air`: air quality and pollen, the past 7 days and next 4. `?from=&to=` (Unix seconds) for other ranges; over 31 days
  gives each day's highest. `forecastFrom` is where the forecast starts, and `fields` has names, units and band limits.
  `measured` has the latest real reading of each pollutant, with where it is from.
- `/api/compare?days=7`, `30`, `90` or `180`: everything on the Compare tab. Hourly up to 31 days, then daily.
- `/api/warnings`: warnings in force, worst first. `?area=` filters by a word in the text, `?from=&to=` gives past ones.
- `/api/rain/next`: under 300 bytes, for ESP devices. `raining`, `in` (minutes until rain, `null` if none is expected in four
  hours), `stops` (minutes), `level` (2 light to 5 very heavy), `source` (`radar` or `forecast`), `text`, `age` of the radar in seconds.
- `/api/rain`: the same with times, the way the rain is moving, and the next four hours in five-minute steps.
- `/radar.html`: the radar map on its own, to show inside other pages.
- `/api/now` and `/api/forecast`: everything on the Now and Forecast pages. `source` in the forecast is `open-meteo` or `bright-sky`.
- `/api/map?f=0` to `3`: isobars, highs, lows, estimated fronts, coast, land and rain, as lines on a 392 x 172 pixel map, for now, +12, +24 and
  +48 hours. `/api/map/anim`: the same every half hour for two days. The Rain and pressure page plays it.
  For land and coast, run `tools/make_coast.py` once with your position: it writes `data/map_coast.json`. Without it the map still works.

## Develop

Tests: `python tests/test_weather.py`. To update a machine over SSH, from Git Bash:

    git archive HEAD | ssh user@docker-host 'tar xf - -C weather-station && cd weather-station && docker compose up -d --build'
