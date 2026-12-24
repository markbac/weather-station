# Air Quality and Warnings History Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep hourly air quality and pollen, and every Met Office warning, and show both in the API and History tab.

**Architecture:** Two new SQLite tables filled by the existing `air` and `warnings` jobs. The `air` document keeps its
present span, so current pages don't change. Two new read-only routes serve the history.

**Tech Stack:** Python 3.13 standard library, SQLite, plain JavaScript. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-24-air-and-warnings-history-design.md`

## Global Constraints

- Existing tables and existing API fields are unchanged; new fields are only added.
- Forecast hours are never saved as history. An empty value never replaces a stored one.
- Warning text is shown as plain text; links only to `https://www.metoffice.gov.uk/`.
- Tests use no network and made-up coordinates.

## Review Focus

- Weather Station offline for hours during a warning: still one row, not two.
- Air fetch failing for a few hours: hours after the last saved one are marked as forecast, not history.
- First page load straight after the upgrade, when the stored warnings have no colour yet: no error.
- A range from before collection began: the page says when collection started.
- Either new request failing: the rest of the History tab still appears.

### Task 1: Store and collect

**Files:** `app/store.py`, `app/sources.py`, `tests/test_weather.py`

**Produces:**
- `AIR` moves to `app/store.py` with `olive_pollen` added; `sources.py` imports it
- `Store.add_air(hourly: dict, now: int) -> None`, `Store.air(start, end) -> list[Row]`
- `Store.log_warnings(region: str, items: list[dict], now: int, previous: int | None) -> None`
- `Store.warnings(start, end) -> list[dict]`, newest first, at most 500
- `sources.read_warning(title, text, link) -> dict` with `title, text, link, level, kind`; `sources.LEVELS`

- [ ] Tests: one row per hour, corrections, empty values, no forecast rows, same span in the `air` document, one row for a
  repeated warning, new row for changed text or a return, outage, failed fetch, colour order and unknown colour
- [ ] Run and see them fail, implement, run and see them pass, commit

### Task 2: API

**Files:** `app/server.py`, `tests/test_weather.py`

**Produces:** `GET /api/air` (`time`, `values`, `fields`, `daily`, `forecastFrom`, `first`) and `GET /api/warnings` (`region`,
`at`, `items`, `since`). `values` is one list per field, kept in its own object so field names can't clash with the rest.

- [ ] Tests: default range, missing hours as `null`, `forecastFrom`, daily highest across a clock change, bad ranges,
  area filter, history range
- [ ] Run and see them fail, implement, run and see them pass, commit

### Task 3: History tab, README, deploy

**Files:** `app/web/app.js`, `app/web/style.css`, `README.md`

- [ ] Air quality chart with Index, Pollutants and Pollen choices; list of warnings that open to show their text
- [ ] Check in a browser with sample data: desktop, phone, dark, and each request failing
- [ ] Copy `weather.db` on 195, deploy, check `/api/air` has 7 past days, then check again after the next hourly fetch
