# Weather Station

Live readings from the Tempest, a forecast corrected with the station's own history, and analysis of both.

- The station is heard directly: its hub broadcasts on UDP 50222. No account or internet needed for live readings.
- Hourly history from August 2026 was imported from Home Assistant with `tools/import_ha.py`.
- Forecasts, past forecasts, air quality and the 1991 to 2020 climate come from Open-Meteo (free, no key). It is sent the
  position rounded to 0.1 degree, about 10 km. Warnings come from the Met Office's public feed for the region.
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

`LATITUDE`, `LONGITUDE` (rounded again when read), `ELEVATION` in metres, `TZ`, `STATION_SERIAL`, `WARNINGS_REGION`
(Met Office region code, such as `nw`), and optionally `TEMPEST_TOKEN`.

With a token the page also fetches the station's whole minute-by-minute history, fills gaps and scores Tempest's own
forecast. To add one: run `tools/set-token.sh` from the folder with `compose.yaml` in it

## How the local forecast works

For each model, the usual error at each hour of the day over the last 30 days is removed, then the models are averaged
with the more accurate ones counting for more. The next few hours also start from the live reading. The Accuracy tab
scores this by replaying each past day with only what was known beforehand.

Temperature normals are moved, and rain normals scaled, by the difference between the station and ERA5 on shared days.

## For other displays

- `/api/air`: air quality and pollen, the past 7 days and next 4. `?from=&to=` (Unix seconds) for other ranges; over 31 days
  gives each day's highest. `forecastFrom` is where the forecast starts, and `fields` has names, units and band limits.
- `/api/warnings`: warnings in force, worst first. `?area=` filters by a word in the text, `?from=&to=` gives past ones.
- `/api/now` and `/api/forecast`: everything on the Now and Forecast pages.

## Develop

Tests: `python tests/test_weather.py`. To update a machine over SSH, from Git Bash:

    git archive HEAD | ssh user@docker-host 'tar xf - -C weather-station && cd weather-station && docker compose up -d --build'
