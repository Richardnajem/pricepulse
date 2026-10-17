# AGENTS.md — UAE Grocery Price Scanner (PricePulse)

> **AI/human orientation.** What this is and **which file to edit**. Platform list
> and setup live in [`README.md`](./README.md).

## What this is

Compares grocery prices across UAE storefronts in real time. A Playwright scraper
per platform returns real prices, the engine merges them into a cheapest-first
comparison with deals, and the result is served by a FastAPI backend, a web UI and
a Rich CLI. **Real data only** — defunct/broken storefronts are excluded rather
than silently returning zero results.

**Stack:** Python · FastAPI + Uvicorn (`sse-starlette` streaming) · Playwright
(Chromium) · Pydantic · SQLite (`grocery_prices.db`) · Rich CLI · vanilla HTML/JS
frontend.

## Layout

| Path | What it is |
|---|---|
| `backend/app.py` | FastAPI app — routes, streaming endpoints, serves `frontend/` |
| `backend/database.py` | SQLite persistence (price history, saved queries) |
| `scrapers/engine.py` | Orchestrates a search across platforms, merges + ranks results |
| `scrapers/base.py` | Base scraper: shared Playwright plumbing, currency/price parsing |
| `scrapers/models.py` | Pydantic models (`Product`, `Offer`, …) |
| `scrapers/<platform>.py` | One file per storefront (noon, carrefour, lulu, …) |
| `scrapers/__init__.py` | **Platform registry** — the enabled/disabled list |
| `scrapers/run_cron_scraper.py` | Scheduled scraping entry point |
| `cli.py` | Rich terminal UI |
| `frontend/` | Web UI (dark-first) — `index.html` + `public/` |
| `dev_settings.json` | Runtime/dev toggles |
| `test_*.py` | Live scraper + engine tests (many hit the network) |

## Where to edit

| I want to change… | Edit |
|---|---|
| Add / fix / disable a storefront | `scrapers/<platform>.py` and register it in `scrapers/__init__.py` |
| How results from platforms are combined/ranked | `scrapers/engine.py` |
| Price / currency parsing, shared scraping behaviour | `scrapers/base.py` |
| Data shapes returned to the UI | `scrapers/models.py` |
| HTTP/streaming API, static serving | `backend/app.py` |
| Saved data, price history queries | `backend/database.py` |
| CLI commands/flags | `cli.py` |
| Web UI | `frontend/index.html`, `frontend/public/` |

## Run it

```bash
# Uses the existing venv (Python 3.12):
venv/Scripts/python.exe cli.py --list-platforms
venv/Scripts/python.exe cli.py "milk 1l" -p noon,carrefour

# Web app:
venv/Scripts/python.exe -m uvicorn backend.app:app --reload
#   (or double-click live.bat for the one-click launcher)
```

## Error logging

A logger named `pricepulse` writes structured logs (see `pricepulse.log` and the
`[pricepulse]` lines in engine tests). Scrapers must catch and report failures
per-platform — a failed platform should be surfaced, never counted as "0 results".

## Tests

```bash
venv/Scripts/python.exe test_engine_fixes.py    # offline, deterministic engine tests (timeouts, best-value, serialization)
```

The `test_*live*.py` / `test_<platform>.py` scripts hit the real storefronts and
need network + Playwright browsers; they are not part of the offline suite.

## Gotchas

- **Never fake data.** If a platform is down or returns nothing, say so — see the
  "honest platform coverage" rule and the disabled list in `scrapers/__init__.py`.
- Prices are **AED only**; non-AED currencies are rejected by the parsers.
- Delivery area affects pricing (default M44, Mussafah) — keep the location
  parameter flowing through `engine` → scrapers when touching search.
