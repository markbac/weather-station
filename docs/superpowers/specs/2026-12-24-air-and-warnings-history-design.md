# Air quality and warnings history: design

Date: 2026-12-24. Status: waiting for approval. Size: small change.

## Why

Weather Station fetches air quality, pollen and Met Office warnings, but each fetch overwrites the last, so nothing is
kept. History lost now can't be rebuilt from our own data. LumaBoard and homelab-unified also fetch these themselves.
Weather Station should be the one place that fetches and keeps them, and the displays should only show them.

## Goals

- Keep hourly air quality, pollutants and pollen permanently.
- Keep every weather warning, with when it first and last appeared.
- Offer both through the API, in a form LumaBoard can switch to later without losing anything it shows today.
- Show both on Weather Station's History tab.

## Not included

- Switching LumaBoard, homelab-unified or LumaStrip over. That is a later step.
- Rain radar and rain arrival time. They get their own design.
- Fetching air quality or warnings from before this change, beyond the 7 days described below.
- Breaking news. It isn't weather and stays in LumaBoard.

## Approaches

| Approach | Trade-off |
|---|---|
| **New tables in Weather Station's database (picked)** | One place for all weather data, included in its nightly copy. Needs a small code change. |
| Home Assistant's long-term statistics | Little code, but warnings are text and don't fit, and displays would depend on Home Assistant. |
| Keep every fetched document whole | Simplest to write, but mostly repeated data and slow to chart. |

The user picked Weather Station as the home for this data in conversation.

## Air quality and pollen

- New table `air`, one row per hour, keyed by the hour's start time. Columns are the existing fields (`AIR` in
  `app/sources.py`) plus `olive_pollen`, which LumaBoard shows and Weather Station doesn't fetch yet.
- The hourly job asks for the past 7 days instead of 1. It saves hours up to now, replacing rows already there so later
  corrections are kept. It never replaces a value with an empty one. Forecast hours are not saved as history.
- This fills in the first 7 days at once, and repairs gaps if the service is off for less than a week.
- The stored `air` document is still used for the current value and forecast. `/api/forecast` must keep returning the
  same span as today (1 past day), so the existing page does not change.
- The page and API say these are modelled figures for the area, not station measurements.

`GET /api/air?from=&to=` (Unix seconds). With no range: the past 7 days and the next 4, which is what LumaBoard's Pollen
& Air screen shows. The reply has:

- `time`, and one list of values per field, with `null` for missing hours
- `forecastFrom`, the time from which values are forecast
- `daily: true` when the range is over 31 days; values are then each local day's highest
- `fields`: name, unit and band limits for each field, taken from LumaBoard's `airquality.py`, so displays share one set

## Weather warnings

- New table `warnings`: region, colour, type (such as rain), title, text, link, first seen, last seen.
- On each successful 10-minute fetch, a warning with the same region, title and text as one seen in the last 2 hours
  has its last-seen time moved on. Anything else is a new row.
- If the Met Office changes a warning's times or areas, that is a new row. Linking versions together is not attempted.
- A failed fetch changes nothing, so an outage never looks like a warning ending.
- A title whose colour can't be read is kept with an empty colour, not guessed.

`GET /api/warnings`: current warnings, red first, then amber, yellow and unknown. `?area=` keeps only those whose title
or text contains that word, as LumaBoard does now. `?from=&to=` returns every warning seen in that period, newest first.

`/api/now` keeps its `warnings` shape. Each item gains `level` and the list is sorted the same way.

## History tab

- An air quality chart, with a choice of index, pollutant or pollen, following the tab's existing date range.
- A list of warnings in that range: colour, title, dates seen, and the text when tapped.
- If the range starts before collection began, say "Collected since <date>" rather than show a misleading gap.

## Errors and safety

- The API stays read-only. Bad ranges get the existing 400 reply.
- Warning text comes from outside, so the page shows it as plain text, and links only go to metoffice.gov.uk (the
  existing check).
- New tables are created with `CREATE TABLE IF NOT EXISTS`. Existing tables are not touched. Take a copy of
  `weather.db` before the first deploy.

## Tests

Added to `tests/test_weather.py`, with made-up replies and no network:

- fetching twice gives one row per hour, a corrected value replaces the old one, and an empty value does not
- forecast hours are not saved
- `/api/forecast` returns the same air quality span as before
- a warning seen repeatedly is one row; changed text, or a return after more than 2 hours, is a new row
- a failed fetch leaves the last-seen time alone
- colour order, unreadable colour and area filter
- daily highest values across a clock change

## Done when

The tests pass, it is deployed to 195, `/api/air` returns at least 7 past days there, and a second hourly fetch has added
to the history. There are no active warnings today, so the live warnings check has to wait for the next one.

## Left to the builder

Exact chart layout, SQL, and function names.
