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
| `backend/ads.py` | Ad placement engine — slots, creatives, targeting, caps, rotation, serving |
| `backend/media.py` | Creative validation + real image/video resizing (Pillow / FFmpeg) |
| `backend/database.py` | SQLite persistence (price history, saved queries) |
| `scrapers/engine.py` | Orchestrates a search across platforms, merges + ranks results |
| `scrapers/base.py` | Base scraper: shared Playwright plumbing, currency/price parsing |
| `scrapers/models.py` | Pydantic models (`Product`, `Offer`, …) |
| `scrapers/<platform>.py` | One file per storefront (noon, carrefour, lulu, …) |
| `scrapers/engine.py` | **Platform registry** (`ALL_SCRAPERS` / `ALL_FOOD_SCRAPERS`) — the enabled/disabled list |
| `scrapers/run_cron_scraper.py` | Scheduled scraping entry point |
| `cli.py` | Rich terminal UI |
| `frontend/` | Web UI (dark-first) — `index.html` + `public/` |
| `dev_settings.json` | Runtime/dev toggles |
| `test_*.py` | Live scraper + engine tests (many hit the network) |

## Where to edit

| I want to change… | Edit |
|---|---|
| Add / fix / disable a storefront | `scrapers/<platform>.py` and register it in `scrapers/engine.py` (`ALL_SCRAPERS`) |
| How results from platforms are combined/ranked | `scrapers/engine.py` |
| Which ads appear where, their caps/targeting/rotation | `backend/ads.py` (`default_inventory()`, `serve`, `serve_page`) |
| How an ad is drawn on the page (slots, labels, impression tracking) | `frontend/index.html` — the `PPAds` module at the end of the script; slot elements carry `data-ad-slot` |
| Ad creative sizing / validation | `backend/media.py` + the presets in `backend/ads.py` |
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
venv/Scripts/python.exe test_engine_fixes.py              # offline: timeouts, best-value, serialization, shared browser, cache, circuit breaker
venv/Scripts/python.exe test_ads_media_donations_legal.py # offline: ads/serving/caps, media resizing, donations, legal, API wiring
```

The `test_*live*.py` / `test_<platform>.py` scripts hit the real storefronts and
need network + Playwright browsers; they are not part of the offline suite.

## Gotchas

- **Never fake data.** If a platform is down or returns nothing, say so — see the
  "honest platform coverage" rule and the disabled list in `scrapers/__init__.py`.
  This applies to ads too: an unfilled slot is hidden with a reason, never filled
  with an invented creative, and every shot ad carries its sponsorship label.
- **Search cache and circuit breaker are labelled, not silent.** A cached
  `SearchResult` has `cached=true` and `cache_age_seconds`; a paused platform is
  reported in `errors` as skipped. Do not turn either into a silent empty result.
- **Ad writes are optional-token protected.** Set `ADS_ADMIN_TOKEN` in production;
  the dev panel still edits locally when it is unset. Never commit
  `ads_metrics.json`, `ads_inventory.json` churn from testing, or `uploads/`.
- Prices are **AED only**; non-AED currencies are rejected by the parsers.
- Delivery area affects pricing (default M44, Mussafah) — keep the location
  parameter flowing through `engine` → scrapers when touching search.

## Release rule (mandatory)

No packaged EXE: this ships as a server plus a CLI.

1. **Version** - one source: `backend/__init__.py` `__version__`, surfaced by
   `cli.py --version` and `GET /api/version`. Bump it with every update.
2. **Verify** - `venv/Scripts/python.exe cli.py --list-platforms`.
3. **Push** - commit, then `git push origin master` (this repo uses `master`).
