import os
import re
import sys
# Setup system path to find parent directories (scrapers/ etc.)
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import asyncio
import datetime
import hmac
import json
import logging
import time
import traceback
from contextlib import AsyncExitStack
from enum import Enum
from typing import List, Optional

import base64
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, Query, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from scrapers.engine import GroceryScraperEngine, FoodDeliveryEngine
from backend.database import (
    get_price_history, get_price_trends, get_cheapest_over_time,
    get_price_stats, get_all_tracked_queries, get_platform_comparison
)
# Placement, media, donation and legal services. Each module owns one concern and
# is importable on its own, so a failure in one cannot take the API down with it.
from backend import ads as ad_engine
from backend import donations as donation_service
from backend import legal as legal_service
from backend import media as media_service
# One version source: backend/__init__.py.
from backend import __version__ as APP_VERSION

APP_NAME = "PricePulse"

# ── Environment-aware host/port ────────────────────────────────────
import os
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "*").split(",")

# ── Logging configuration ──────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("pricepulse.log", mode="a", encoding="utf-8"),
    ],
)
logger = logging.getLogger("pricepulse")
logger.info(f"Starting {APP_NAME} v{APP_VERSION}")

# Swagger/OpenAPI is handy locally and pure reconnaissance on a public host, so
# it is exposed only for the default wildcard-origin dev setup or when
# ENABLE_DOCS=1 is set explicitly at deploy time.
_DOCS_ENABLED = (
    os.getenv("ENABLE_DOCS", "").strip().lower() in ("1", "true", "yes")
    or ALLOWED_ORIGINS == ["*"]
)
app = FastAPI(
    title=f"{APP_NAME} — UAE Grocery Price Scanner",
    version=APP_VERSION,
    docs_url="/docs" if _DOCS_ENABLED else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _DOCS_ENABLED else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def _report_legal_identity() -> None:
    """Say out loud when the legal identity is still a placeholder.

    The policy pages name the operator and its contact route. A silent default
    would mean a public privacy notice claiming an entity and an inbox that do
    not exist, so the gap is logged here as well as reported by
    /api/legal/overview and shown on every policy page.
    """
    warning = legal_service.identity_warning()
    if warning:
        logger.warning(warning)
        if not ALLOWED_ORIGINS == ["*"]:
            logger.warning(
                "This deployment is serving a public origin (%s) with placeholder legal "
                "details. Fix this before taking traffic or money.",
                ", ".join(ALLOWED_ORIGINS),
            )
    else:
        logger.info(
            "Legal identity configured: %s — contact %s",
            legal_service.LEGAL_ENTITY, legal_service.CONTACT_EMAIL,
        )

# ── Serve Frontend Static Files locally ────────────────────────────
_frontend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "frontend"))
if os.path.isdir(_frontend_dir):
    from fastapi.staticfiles import StaticFiles as _SF
    app.mount("/static", _SF(directory=_frontend_dir), name="static")


# ── Security headers middleware ─────────────────────────────────────
@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if not ALLOWED_ORIGINS == ["*"]:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


# ── Health check endpoint ───────────────────────────────────────────
@app.get("/health")
async def health_check():
    """Lightweight health check endpoint for Render ping keep-alives."""
    return {
        "status": "healthy",
        "app": APP_NAME,
        "version": APP_VERSION,
    }


# ── Scraper health check — tests each platform individually ────────
@app.get("/api/health/scrapers")
async def scraper_health_check(
    query: str = Query("milk", description="Test query to run on each platform"),
    timeout: int = Query(60, description="Per-platform timeout in seconds"),
):
    """Test each scraper individually and report its health status.

    Runs a real search on each platform with a short timeout and reports
    whether it succeeded, how many products it returned, and how long it took.
    """
    from scrapers.engine import ALL_SCRAPERS, _launch_browser
    from playwright.async_api import async_playwright

    results = []
    start_all = time.time()

    async with async_playwright() as p:
        browser = await asyncio.wait_for(
            _launch_browser(p), timeout=45
        )

        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 900},
            locale="en-AE",
            timezone_id="Asia/Dubai",
            geolocation={"latitude": 24.3508, "longitude": 54.4777},
            permissions=["geolocation"],
            ignore_https_errors=True,
        )

        for key, cls in ALL_SCRAPERS.items():
            scraper = cls()
            platform_name = scraper.platform_name
            start = time.time()
            status = "ok"
            product_count = 0
            error_msg = ""

            try:
                result = await asyncio.wait_for(
                    scraper.scrape(context, query),
                    timeout=timeout,
                )
                product_count = len(result)
                if product_count == 0:
                    status = "empty"
                    error_msg = "No products returned (site may be blocking or offline)"
            except asyncio.TimeoutError:
                status = "timeout"
                error_msg = f"Timed out after {timeout}s"
            except Exception as e:
                status = "error"
                error_msg = str(e)[:200]

            elapsed = round(time.time() - start, 2)
            results.append({
                "key": key,
                "platform": platform_name,
                "status": status,
                "products": product_count,
                "elapsed_seconds": elapsed,
                "error": error_msg,
            })
            logger.info(
                f"Health check: {platform_name} = {status} "
                f"({product_count} products, {elapsed}s)"
            )

        try:
            await asyncio.wait_for(browser.close(), timeout=10)
        except Exception:
            pass

    total_elapsed = round(time.time() - start_all, 2)
    working = sum(1 for r in results if r["status"] == "ok")
    empty = sum(1 for r in results if r["status"] == "empty")
    failed = sum(1 for r in results if r["status"] in ("error", "timeout"))

    return {
        "query": query,
        "total": len(results),
        "working": working,
        "empty": empty,
        "failed": failed,
        "elapsed_seconds": total_elapsed,
        "results": sorted(results, key=lambda r: (-r["products"], r["elapsed_seconds"])),
    }


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Catch-all exception handler with full logging."""
    logger.error(
        f"Unhandled exception on {request.method} {request.url}: {exc}\n"
        f"{traceback.format_exc()}"
    )
    return JSONResponse(
        status_code=500,
        content={"error": str(exc), "detail": "Internal server error. Check pricepulse.log for details."},
    )


class Location(BaseModel):
    name: str = ""
    latitude: float
    longitude: float


class SearchRequest(BaseModel):
    queries: List[str]
    platforms: Optional[List[str]] = None
    location: Optional[Location] = None


def _safe_dump(obj):
    """Serialize a Pydantic model / datetime / enum to a JSON-safe structure.

    Belt-and-suspenders: pydantic v2's model_dump(mode="json") normally handles
    datetimes, but this also covers plain datetimes, enums and nested containers
    so json.dumps can never blow up mid-stream.
    """
    if isinstance(obj, BaseModel):
        try:
            return obj.model_dump(mode="json")
        except Exception:
            try:
                return json.loads(obj.model_dump_json())
            except Exception:
                return str(obj)
    if isinstance(obj, dict):
        return {k: _safe_dump(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_safe_dump(v) for v in obj]
    if isinstance(obj, (datetime.datetime, datetime.date, datetime.time)):
        return obj.isoformat()
    if isinstance(obj, Enum):
        return obj.value
    return obj


def _json_default(o):
    """json.dumps fallback for any leftover non-serializable objects."""
    if isinstance(o, (datetime.datetime, datetime.date, datetime.time)):
        return o.isoformat()
    if isinstance(o, Enum):
        return o.value
    if isinstance(o, (set, tuple)):
        return list(o)
    return str(o)


@app.get("/", response_class=HTMLResponse)
async def root():
    """Serve the frontend UI locally; on Render the CDN handles this."""
    index_file = os.path.join(_frontend_dir, "index.html")
    if os.path.exists(index_file):
        with open(index_file, "r", encoding="utf-8") as fh:
            return HTMLResponse(content=fh.read())
    # API-only fallback (e.g. Render where Vercel serves the frontend)
    return JSONResponse({
        "app": APP_NAME,
        "version": APP_VERSION,
        "status": "online",
        "message": "PricePulse REST API. Browse /docs for Swagger UI.",
    })


@app.get("/api/version")
async def get_version():
    """Return app version and metadata."""
    return {
        "app": APP_NAME,
        "version": APP_VERSION,
        "scrapers": len(GroceryScraperEngine.get_available_platforms()),
        "legal_identity_configured": not legal_service.IDENTITY_PROBLEMS,
        "legal_identity_missing": sorted(legal_service.IDENTITY_PROBLEMS),
    }


@app.get("/api/platforms")
async def get_platforms():
    return {"platforms": GroceryScraperEngine.get_available_platforms()}


def _coords(req: SearchRequest):
    """Extract delivery coordinates from a request, if provided."""
    if req.location:
        return {"latitude": req.location.latitude, "longitude": req.location.longitude}
    return None


@app.post("/api/search")
async def search_groceries(req: SearchRequest):
    """Search for grocery items across platforms. Returns JSON results."""
    engine = GroceryScraperEngine(scraper_keys=req.platforms)
    coords = _coords(req)

    if len(req.queries) == 1:
        result = await engine.search_single(req.queries[0], coords=coords)
        return {
            "results": {req.queries[0]: _safe_dump(result)},
            "best_value": [],
        }
    else:
        results = await engine.search_multiple(req.queries, coords=coords)
        # Best value is computed from the results we already scraped — never
        # re-scrape every query a second time.
        best = engine.compute_best_value(results)
        return {
            "results": {k: _safe_dump(v) for k, v in results.items()},
            "best_value": [_safe_dump(bv) for bv in best],
        }


@app.post("/api/search/stream")
async def search_stream(req: SearchRequest):
    """Stream search results as they come in via SSE."""

    async def event_generator():
        import asyncio

        engine = GroceryScraperEngine(scraper_keys=req.platforms)
        coords = _coords(req)
        total_platforms = max(len(engine.scrapers), 1)

        # Send initial status
        yield f"data: {json.dumps({'type': 'status', 'message': f'Searching {len(req.queries)} item(s) across {len(engine.scrapers)} platforms...', 'total_queries': len(req.queries), 'total_platforms': total_platforms}, default=_json_default)}\n\n"

        streamed_results = {}
        # One browser for every item in this request: a launch costs several
        # seconds, so re-launching per query was pure latency. Each query still
        # gets its own page inside the shared context.
        async with AsyncExitStack() as stack:
            session = None
            try:
                session = await stack.enter_async_context(engine.browser_session(coords))
            except Exception as exc:
                logger.error(f"Could not open a browser session: {exc}")
                session_error = str(exc)[:300]
            else:
                session_error = ""

            for query in req.queries:
                yield f"data: {json.dumps({'type': 'searching', 'query': query, 'total_platforms': total_platforms}, default=_json_default)}\n\n"

                if session is None:
                    yield f"data: {json.dumps({'type': 'error', 'query': query, 'message': session_error or 'Browser unavailable'}, default=_json_default)}\n\n"
                    continue

                # Stream per-platform progress via an asyncio queue
                queue = asyncio.Queue()

                async def progress_cb(platform, status, payload):
                    await queue.put({"platform": platform, "status": status, "payload": payload})

                search_task = asyncio.create_task(
                    engine.search_with_context(
                        session, query, coords=coords, progress_cb=progress_cb
                    )
                )

                while not search_task.done() or not queue.empty():
                    try:
                        ev = await asyncio.wait_for(queue.get(), timeout=0.5)
                    except asyncio.TimeoutError:
                        continue
                    yield f"data: {json.dumps({'type': 'platform', **ev}, default=_json_default)}\n\n"

                try:
                    result = await search_task
                except Exception as e:
                    logger.error(f"Stream search error for '{query}': {e}")
                    yield f"data: {json.dumps({'type': 'error', 'query': query, 'message': str(e)[:300]}, default=_json_default)}\n\n"
                    continue

                streamed_results[query] = result
                yield f"data: {json.dumps({'type': 'result', 'query': query, 'data': _safe_dump(result)}, default=_json_default)}\n\n"

        # Final best value — computed from results already streamed, no re-scraping
        if len(req.queries) > 1:
            best = engine.compute_best_value(streamed_results)
            yield f"data: {json.dumps({'type': 'best_value', 'data': [_safe_dump(bv) for bv in best]}, default=_json_default)}\n\n"

        yield f"data: {json.dumps({'type': 'done', 'version': APP_VERSION}, default=_json_default)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ═══════════════════════════════════════════════════════════════════
# Food Delivery API Endpoints
# ═══════════════════════════════════════════════════════════════════

@app.get("/api/food/platforms")
async def get_food_platforms():
    """Return available food delivery platforms."""
    return {"platforms": FoodDeliveryEngine.get_available_platforms()}


@app.post("/api/food/search")
async def search_food(req: SearchRequest):
    """Search for food items across restaurant delivery platforms."""
    engine = FoodDeliveryEngine(scraper_keys=req.platforms)
    coords = _coords(req)

    if len(req.queries) == 1:
        result = await engine.search_single(req.queries[0], coords=coords)
        return {
            "results": {req.queries[0]: _safe_dump(result)},
            "best_value": [],
        }
    else:
        results = await engine.search_multiple(req.queries, coords=coords)
        best = engine.compute_best_value(results)
        return {
            "results": {k: _safe_dump(v) for k, v in results.items()},
            "best_value": [_safe_dump(bv) for bv in best],
        }


@app.post("/api/food/search/stream")
async def search_food_stream(req: SearchRequest):
    """Stream food search results as they come in via SSE."""

    async def event_generator():
        engine = FoodDeliveryEngine(scraper_keys=req.platforms)
        coords = _coords(req)
        total_platforms = max(len(engine.scrapers), 1)

        yield f"data: {json.dumps({'type': 'status', 'message': f'Searching {len(req.queries)} food item(s) across {len(engine.scrapers)} platforms...', 'total_queries': len(req.queries), 'total_platforms': total_platforms}, default=_json_default)}\n\n"

        streamed_results = {}
        for query in req.queries:
            yield f"data: {json.dumps({'type': 'searching', 'query': query, 'total_platforms': total_platforms}, default=_json_default)}\n\n"

            queue = asyncio.Queue()

            async def progress_cb(platform, status, payload):
                await queue.put({"platform": platform, "status": status, "payload": payload})

            search_task = asyncio.create_task(
                engine.search_single(query, coords=coords, progress_cb=progress_cb)
            )

            while not search_task.done() or not queue.empty():
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue
                yield f"data: {json.dumps({'type': 'platform', **ev}, default=_json_default)}\n\n"

            try:
                result = await search_task
            except Exception as e:
                logger.error(f"[Food] Stream search error for '{query}': {e}")
                yield f"data: {json.dumps({'type': 'error', 'query': query, 'message': str(e)[:300]}, default=_json_default)}\n\n"
                continue

            streamed_results[query] = result
            yield f"data: {json.dumps({'type': 'result', 'query': query, 'data': _safe_dump(result)}, default=_json_default)}\n\n"

        if len(req.queries) > 1:
            best = engine.compute_best_value(streamed_results)
            yield f"data: {json.dumps({'type': 'best_value', 'data': [_safe_dump(bv) for bv in best]}, default=_json_default)}\n\n"

        yield f"data: {json.dumps({'type': 'done', 'version': APP_VERSION}, default=_json_default)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/health/scrapers/stream")
async def scraper_health_check_stream(
    query: str = Query("milk", description="Test query to run on each platform"),
    timeout: int = Query(60, description="Per-platform timeout in seconds"),
):
    """Stream scraper health check results in real-time via SSE."""

    async def event_generator():
        from scrapers.engine import ALL_SCRAPERS, _launch_browser
        from playwright.async_api import async_playwright

        results = []
        start_all = time.time()
        total = len(ALL_SCRAPERS)

        yield f"data: {json.dumps({'type': 'start', 'total': total, 'query': query})}\n\n"

        try:
            async with async_playwright() as p:
                browser = await asyncio.wait_for(
                    _launch_browser(p), timeout=45
                )

                context = await browser.new_context(
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/126.0.0.0 Safari/537.36"
                    ),
                    viewport={"width": 1280, "height": 900},
                    locale="en-AE",
                    timezone_id="Asia/Dubai",
                    geolocation={"latitude": 24.3508, "longitude": 54.4777},
                    permissions=["geolocation"],
                    ignore_https_errors=True,
                )

                for i, (key, cls) in enumerate(ALL_SCRAPERS.items()):
                    scraper = cls()
                    platform_name = scraper.platform_name

                    yield f"data: {json.dumps({'type': 'testing', 'platform': platform_name, 'key': key, 'index': i + 1, 'total': total})}\n\n"

                    start = time.time()
                    status = "ok"
                    product_count = 0
                    error_msg = ""

                    try:
                        result = await asyncio.wait_for(
                            scraper.scrape(context, query),
                            timeout=timeout,
                        )
                        product_count = len(result)
                        if product_count == 0:
                            status = "empty"
                            error_msg = "No products returned"
                    except asyncio.TimeoutError:
                        status = "timeout"
                        error_msg = f"Timed out after {timeout}s"
                    except Exception as e:
                        status = "error"
                        error_msg = str(e)[:200]

                    elapsed = round(time.time() - start, 2)
                    entry = {
                        "key": key,
                        "platform": platform_name,
                        "status": status,
                        "products": product_count,
                        "elapsed_seconds": elapsed,
                        "error": error_msg,
                    }
                    results.append(entry)

                    yield f"data: {json.dumps({'type': 'result', **entry, 'done': i + 1, 'total': total})}\n\n"

                try:
                    await asyncio.wait_for(browser.close(), timeout=10)
                except Exception:
                    pass

        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)[:300]})}\n\n"

        total_elapsed = round(time.time() - start_all, 2)
        working = sum(1 for r in results if r["status"] == "ok")
        empty = sum(1 for r in results if r["status"] == "empty")
        failed = sum(1 for r in results if r["status"] in ("error", "timeout"))

        yield f"data: {json.dumps({
            'type': 'done',
            'working': working,
            'empty': empty,
            'failed': failed,
            'elapsed_seconds': total_elapsed,
            'results': sorted(results, key=lambda r: (-r["products"], r["elapsed_seconds"])),
        })}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# --- Price History API Endpoints ---

@app.get("/api/history")
async def get_history(
    platform: Optional[str] = Query(None, description="Filter by platform"),
    query: Optional[str] = Query(None, description="Filter by search query"),
    days: int = Query(30, description="Number of days to look back"),
    limit: int = Query(100, description="Max results"),
):
    """Get price history records."""
    return {
        "history": get_price_history(platform, query, days, limit),
    }


@app.get("/api/history/trends")
async def get_trends(
    product: str = Query(..., description="Product title to track"),
    platform: Optional[str] = Query(None, description="Filter by platform"),
    days: int = Query(30, description="Number of days to look back"),
):
    """Get price trends for a specific product."""
    return {
        "product": product,
        "trends": get_price_trends(product, platform, days),
    }


@app.get("/api/history/cheapest")
async def get_cheapest(
    query: str = Query(..., description="Search query"),
    days: int = Query(30, description="Number of days to look back"),
):
    """Get cheapest option over time for a query."""
    return {
        "query": query,
        "cheapest": get_cheapest_over_time(query, days),
    }


@app.get("/api/history/stats")
async def get_stats(
    query: str = Query(..., description="Search query"),
    days: int = Query(30, description="Number of days to look back"),
):
    """Get price statistics for a query."""
    return {
        "query": query,
        "stats": get_price_stats(query, days),
    }


@app.get("/api/history/queries")
async def list_queries():
    """List all tracked search queries."""
    return {
        "queries": get_all_tracked_queries(),
    }


@app.get("/api/history/platforms")
async def platform_comparison(
    query: str = Query(..., description="Search query"),
    days: int = Query(30, description="Number of days to look back"),
):
    """Compare average prices across platforms for a query."""
    return {
        "query": query,
        "platforms": get_platform_comparison(query, days),
    }


# --- Version ---

@app.get("/api/version")
async def app_version():
    """Report the single version source (backend/__init__.py __version__)."""
    from backend import __version__ as version
    return {"name": "PricePulse", "version": version}


# --- Log Viewer API ---

@app.get("/api/logs")
async def get_logs(
    lines: int = Query(200, description="Number of recent log lines to return"),
    level: Optional[str] = Query(None, description="Filter by log level (INFO, WARNING, ERROR)"),
    search: Optional[str] = Query(None, description="Search term to filter log lines"),
):
    """Return recent log lines from pricepulse.log with optional filtering."""
    import re
    from pathlib import Path

    log_path = Path(__file__).parent / "pricepulse.log"
    if not log_path.exists():
        return {"logs": [], "total": 0, "file": str(log_path)}

    try:
        all_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception as e:
        return {"logs": [], "total": 0, "error": str(e)}

    # Filter by level
    if level:
        level_upper = level.upper()
        all_lines = [l for l in all_lines if f"[{level_upper}]" in l or level_upper in l]

    # Filter by search term
    if search:
        search_lower = search.lower()
        all_lines = [l for l in all_lines if search_lower in l.lower()]

    # Take last N lines
    recent = all_lines[-lines:]

    return {
        "logs": recent,
        "total": len(all_lines),
        "returned": len(recent),
        "file": str(log_path),
    }


@app.get("/api/logs/stream")
async def stream_logs():
    """Stream log lines in real-time via SSE."""
    import asyncio
    from pathlib import Path

    log_path = Path(__file__).parent / "pricepulse.log"

    async def tail_generator():
        if not log_path.exists():
            yield f"data: {json.dumps({'type': 'info', 'message': 'No log file yet'})}\n\n"
            return

        # Send existing lines first
        try:
            existing = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            for line in existing[-50:]:
                yield f"data: {json.dumps({'type': 'log', 'line': line})}\n\n"
        except Exception:
            pass

        # Then tail new lines
        try:
            import subprocess
            # Use tail -f equivalent on Windows
            proc = await asyncio.create_subprocess_exec(
                "tail", "-f", "-n", "0", str(log_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                yield f"data: {json.dumps({'type': 'log', 'line': line.decode('utf-8', errors='replace').rstrip()})}\n\n"
        except FileNotFoundError:
            # Windows fallback: poll every 2 seconds
            last_size = log_path.stat().st_size if log_path.exists() else 0
            while True:
                await asyncio.sleep(2)
                try:
                    if not log_path.exists():
                        continue
                    current_size = log_path.stat().st_size
                    if current_size > last_size:
                        with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
                            f.seek(last_size)
                            new_data = f.read()
                        for line in new_data.splitlines():
                            if line.strip():
                                yield f"data: {json.dumps({'type': 'log', 'line': line})}\n\n"
                        last_size = current_size
                except Exception:
                    pass
        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)[:200]})}\n\n"

    return StreamingResponse(
        tail_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# --- Developer Mode API ---
@app.get("/api/dev/info")
async def dev_info():
    """Return environment / build info for the dev panel."""
    import platform as _platform
    try:
        from importlib.metadata import version as _pkg_version
        pw_ver = _pkg_version("playwright")
    except Exception:
        pw_ver = "unknown"
    return {
        "python": _platform.python_version(),
        "os": _platform.platform(),
        "playwright": pw_ver,
        "port": PORT,
        "host": HOST,
        "allowed_origins": ALLOWED_ORIGINS,
        "scrapers": len(GroceryScraperEngine.get_available_platforms()),
    }


@app.post("/api/dev/feedback")
async def dev_feedback(request: Request):
    """Accept a complaint / feedback item from the dev panel."""
    import re
    from pathlib import Path

    body = await request.json()
    msg = (body.get("message") or "").strip()
    category = (body.get("category") or "general").strip()
    if not msg:
        raise HTTPException(400, "Message is required")

    # Append to feedback.log (one JSON line per entry)
    log_path = Path(__file__).parent.parent / "feedback.log"
    entry = json.dumps({
        "ts": datetime.datetime.now().isoformat(),
        "category": category,
        "message": msg[:2000],
    })
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(entry + "\n")
    logger.info(f"Feedback received [{category}]: {msg[:100]}")
    return {"ok": True, "message": "Feedback recorded"}


# --- Dev Settings (cross-device sync) ---
@app.get("/api/dev/settings")
async def get_dev_settings():
    """Return all saved dev settings for cross-device sync."""
    from pathlib import Path
    settings_path = Path(__file__).parent.parent / "dev_settings.json"
    if settings_path.exists():
        try:
            return json.loads(settings_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


@app.post("/api/dev/settings")
async def save_dev_settings(request: Request):
    """Save dev settings to server for cross-device sync.
    
    Accepts a JSON body with key-value pairs for all dev state:
    - layout: section order array
    - legal: HTML string
    - contact: {email, phone, location, website}
    - feedback_prompt: {title, sub, placeholder}
    - cookie_text: HTML string
    - cookie_collapsed: '1' or '0'
    - simulated_ad: {headline, linkUrl, imgW, imgH, imgPos, targetSlot, slotW, slotH, imgUrl, videoUrl}
    - ad_img_data: base64 string (large, optional)
    - ad_video_data: base64 string (large, optional)
    - theme: 'dark' or 'light'
    - location: {name, latitude, longitude}
    """
    from pathlib import Path
    settings_path = Path(__file__).parent.parent / "dev_settings.json"
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "Request body must be a JSON object")
    
    # Merge with existing settings (partial updates allowed)
    existing = {}
    if settings_path.exists():
        try:
            existing = json.loads(settings_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
    
    existing.update(body)
    existing["_saved_at"] = datetime.datetime.now().isoformat()
    
    settings_path.write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.info(f"Dev settings saved ({len(existing)} keys)")
    return {"ok": True, "keys": list(existing.keys())}


@app.delete("/api/dev/settings")
async def clear_dev_settings():
    """Clear all saved dev settings."""
    from pathlib import Path
    settings_path = Path(__file__).parent.parent / "dev_settings.json"
    if settings_path.exists():
        settings_path.unlink()
    return {"ok": True}


# --- Support / donation links ---------------------------------------
# The operator pastes their own Buy Me a Coffee / Ko-fi / PayPal link in the dev
# panel; it is stored server-side and rendered on the public support card.
# Nothing is invented here: with no link saved the card says so instead of
# sending a visitor's money to a page nobody verified.
_SUPPORT_PATH = Path(__file__).resolve().parent.parent / "support_links.json"


class SupportLinks(BaseModel):
    coffee_url: str = ""
    donate_url: str = ""
    label: str = ""


def _load_support_links() -> dict:
    links = {"coffee_url": "", "donate_url": "", "label": ""}
    if _SUPPORT_PATH.exists():
        try:
            saved = json.loads(_SUPPORT_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                for key in links:
                    value = saved.get(key)
                    if isinstance(value, str):
                        links[key] = value.strip()[:500]
        except Exception as exc:
            logger.warning(f"Could not read support links: {exc}")
    return links


def _check_support_url(value: str, field: str) -> str:
    """Empty is fine. Anything else must be an http(s) URL a browser can open."""
    value = value.strip()[:500]
    if not value:
        return ""
    if not value.lower().startswith(("https://", "http://")):
        raise HTTPException(400, f"{field} must start with https:// (got '{value[:60]}')")
    return value


@app.get("/api/support")
async def get_support_links():
    """Public: the operator's support links, or a clear 'not set up yet'."""
    links = _load_support_links()
    return {
        **links,
        "configured": bool(links["coffee_url"] or links["donate_url"]),
    }


@app.post("/api/support")
async def save_support_links(request: Request):
    """Save the operator's support links (dev panel). Rejects non-http(s) values."""
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "Request body must be a JSON object")

    links = {
        "coffee_url": _check_support_url(str(body.get("coffee_url") or ""), "Buy Me a Coffee link"),
        "donate_url": _check_support_url(str(body.get("donate_url") or ""), "Donate link"),
        "label": str(body.get("label") or "").strip()[:60],
    }
    _SUPPORT_PATH.write_text(json.dumps(links, indent=2), encoding="utf-8")
    logger.info(f"Support links saved (coffee={'yes' if links['coffee_url'] else 'no'}, "
                f"donate={'yes' if links['donate_url'] else 'no'})")
    return {**links, "configured": bool(links["coffee_url"] or links["donate_url"]), "ok": True}


# --- Contact & advertising enquiries --------------------------------
# One server-side record renders the public contact card and its
# "Advertise on PricePulse" block. The operator edits it in the dev panel, so
# the address is the same on every device and in production without a rebuild.
# Nothing is invented: an empty field is hidden rather than filled in, and the
# shipped default address is flagged so the panel can say it is still default.
_CONTACT_PATH = Path(os.getenv(
    "CONTACT_PATH",
    str(Path(__file__).resolve().parent.parent / "contact_links.json"),
))
_CONTACT_DEFAULT_EMAIL = (os.getenv("CONTACT_EMAIL", "").strip()
                          or "support@pricepulse.ae")
_CONTACT_DEFAULT_PITCH = (
    "Reach UAE shoppers while they compare grocery prices — header, in-results, "
    "desktop-rail and phone placements. Contextual targeting only, no "
    "third-party tracking."
)
_CONTACT_TEXT_FIELDS = {
    "ads_email": 200,
    "support_email": 200,
    "phone": 40,
    "location": 120,
    "website": 500,
    "media_kit_url": 500,
    "ad_subject": 140,
}
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,}$")


def _default_contact() -> dict:
    return {
        "ads_email": _CONTACT_DEFAULT_EMAIL,
        "support_email": _CONTACT_DEFAULT_EMAIL,
        "phone": "",
        "location": "United Arab Emirates",
        "website": "",
        "media_kit_url": "",
        "ad_pitch": _CONTACT_DEFAULT_PITCH,
        "ad_subject": "Advertising enquiry — PricePulse",
        "ad_body": (
            "Hi PricePulse team,\n\n"
            "I would like to advertise on PricePulse.\n\n"
            "Company:\nWebsite:\nBudget:\nPreferred placements:\n\n"
            "Thanks,\n"
        ),
        "updated_at": None,
    }


def _load_contact() -> dict:
    """The saved record over the shipped defaults, with derived flags."""
    record = _default_contact()
    saved = {}
    if _CONTACT_PATH.exists():
        try:
            saved = json.loads(_CONTACT_PATH.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning(f"Could not read contact settings: {exc}")
            saved = {}
    if isinstance(saved, dict):
        for key in record:
            value = saved.get(key)
            if isinstance(value, str):
                record[key] = value[:4000]
        if isinstance(saved.get("updated_at"), str):
            record["updated_at"] = saved["updated_at"]
    record["configured"] = bool(record["ads_email"] or record["support_email"])
    record["email_is_default"] = (
        record["ads_email"] == _CONTACT_DEFAULT_EMAIL
        and record["support_email"] == _CONTACT_DEFAULT_EMAIL
    )
    record["ads_enabled"] = bool(record["ads_email"])
    return record


def _clean_email(value: str, field: str) -> str:
    """Empty is allowed (that field is hidden). Anything else must parse."""
    value = str(value or "").strip()[:200]
    if not value:
        return ""
    if not _EMAIL_RE.match(value):
        raise HTTPException(400, f"{field} is not a valid email address (got '{value[:60]}')")
    return value


def _clean_phone(value: str) -> str:
    value = re.sub(r"[\x00-\x1f]", "", str(value or "")).strip()[:40]
    if value and len(re.sub(r"\D", "", value)) < 6:
        raise HTTPException(400, "Phone number needs at least 6 digits")
    return value


def _clean_contact_url(value: str, field: str, allow_relative: bool = False) -> str:
    value = str(value or "").strip()[:500]
    if not value:
        return ""
    if allow_relative and value.startswith("/"):
        return value
    if not value.lower().startswith(("https://", "http://")):
        raise HTTPException(400, f"{field} must start with https:// (got '{value[:60]}')")
    return value


@app.get("/api/contact")
async def get_contact():
    """Public: the contact card and advertising-enquiry record."""
    return _load_contact()


@app.post("/api/contact")
async def save_contact(request: Request):
    """Save the contact / advertising record from the dev panel.

    Partial updates are allowed, so a single field can be corrected without
    resending the rest. Validation runs before anything is written: a malformed
    address is refused with what to fix rather than published to every visitor.
    """
    _require_ads_admin(request)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "Request body must be a JSON object")

    record = _load_contact()
    for key, limit in _CONTACT_TEXT_FIELDS.items():
        if key in body:
            record[key] = re.sub(r"[\r\n\t]+", " ", str(body.get(key) or "")).strip()[:limit]
    if "ad_pitch" in body:
        record["ad_pitch"] = str(body.get("ad_pitch") or "").strip()[:600]
    if "ad_body" in body:
        record["ad_body"] = str(body.get("ad_body") or "").strip()[:2000]

    record["ads_email"] = _clean_email(record["ads_email"], "Advertising email")
    record["support_email"] = _clean_email(record["support_email"], "Support email")
    record["phone"] = _clean_phone(record["phone"])
    record["website"] = _clean_contact_url(record["website"], "Website")
    record["media_kit_url"] = _clean_contact_url(
        record["media_kit_url"], "Media kit link", allow_relative=True)
    record["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")

    saved = {k: v for k, v in record.items()
             if k not in ("configured", "email_is_default", "ads_enabled")}
    try:
        _CONTACT_PATH.write_text(
            json.dumps(saved, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        logger.error(f"Could not save contact settings: {exc}")
        raise HTTPException(500, f"Could not write contact settings: {exc}")
    logger.info(
        "Contact saved (ads_email=%s, support_email=%s)",
        "yes" if record["ads_email"] else "no",
        "yes" if record["support_email"] else "no",
    )
    return {**_load_contact(), "ok": True}


@app.delete("/api/contact")
async def reset_contact(request: Request):
    """Forget the saved record and fall back to the shipped defaults."""
    _require_ads_admin(request)
    if _CONTACT_PATH.exists():
        _CONTACT_PATH.unlink()
    logger.info("Contact settings reset to defaults")
    return {**_load_contact(), "ok": True}


# --- Ads (persisted config so all devices see the same ad) ----------
# Uploads root — configurable so a deployment can mount a volume for creatives.
_ADS_DIR = Path(os.getenv("UPLOADS_DIR", str(Path(__file__).resolve().parent.parent / "uploads")))
_ADS_SIMULATED_PATH = Path(__file__).resolve().parent.parent / "simulated_ad.json"

# Optional write protection for the ad book. Unset (the default) keeps local dev
# behaviour; set ADS_ADMIN_TOKEN in production and every inventory-changing call
# must then send the same value in the X-Ads-Token header.
ADS_ADMIN_TOKEN = os.getenv("ADS_ADMIN_TOKEN", "").strip()


def _require_ads_admin(request: Request) -> None:
    if not ADS_ADMIN_TOKEN:
        return
    supplied = request.headers.get("x-ads-token", "")
    if not hmac.compare_digest(supplied, ADS_ADMIN_TOKEN):
        raise HTTPException(
            401,
            "Changing the ad inventory requires the X-Ads-Token header on this deployment",
        )


def _media_url(value, field: str) -> str:
    """Only http(s) or same-origin paths may be stored/served as an ad asset."""
    text = str(value or "").strip()
    if not text:
        return ""
    if text.startswith(("http://", "https://", "/")):
        return text
    raise HTTPException(400, f"{field} must be an http(s) URL or a path starting with '/'")


def _store_data_url(data_url: str, prefix: str) -> str:
    """Decode a data: URL into the uploads dir and return its served URL.

    The MIME type is checked against a short allow-list and the decoded size is
    capped, so an upload cannot fill the volume or claim to be an image it isn't.
    """
    try:
        header, b64 = str(data_url).split(",", 1)
        mime = header.split(":", 1)[1].split(";", 1)[0].lower()
        blob = base64.b64decode(b64, validate=False)
    except Exception as exc:
        raise HTTPException(400, f"Upload is not a valid data URL: {exc}")
    ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp",
           "image/gif": "gif", "video/mp4": "mp4", "video/webm": "webm"}.get(mime)
    if not ext:
        raise HTTPException(400, f"Unsupported upload type '{mime}'")
    if not blob:
        raise HTTPException(400, "Upload decoded to an empty file")
    if len(blob) > media_service.MAX_INPUT_BYTES:
        raise HTTPException(
            413,
            f"Upload is {len(blob) / 1048576:.1f} MB — the limit is "
            f"{media_service.MAX_INPUT_BYTES / 1048576:.0f} MB",
        )
    fname = f"{prefix}-{uuid.uuid4().hex[:12]}.{ext}"
    (_ADS_DIR / fname).write_bytes(blob)
    return f"/uploads/{fname}"

# Serve uploaded ad media files
if not _ADS_DIR.exists():
    _ADS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(_ADS_DIR)), name="uploads")


@app.get("/api/ads/config")
async def ads_config():
    """Return ad-slot configuration for the frontend.

    If a simulated ad has been saved server-side (via the dev panel on any
    device), return that instead of the hardcoded defaults so every device
    sees the same ad.
    """
    # Check for a saved simulated ad first
    if _ADS_SIMULATED_PATH.exists():
        try:
            saved = json.loads(_ADS_SIMULATED_PATH.read_text(encoding="utf-8"))
            headline = saved.get("headline", "Sponsored")
            link_url = saved.get("linkUrl", "https://example.com")
            slots = []
            # Build a slot entry for each target
            targets = saved.get("targets", ["header-banner", "footer-leaderboard"])
            # Use the real slot geometry from the ad book. Every simulated slot
            # used to report 728x90, so a phone anchor or sidebar rail came back
            # with leaderboard dimensions and was laid out at the wrong size.
            try:
                _inv = ad_engine.load_inventory()
                _slot_by_id = {s.id: s for s in _inv.slots}
            except Exception:
                _slot_by_id = {}
            for tid in targets:
                _real = _slot_by_id.get(tid)
                slot = {
                    "id": tid,
                    "type": _real.placement if _real else "banner",
                    "size": f"{_real.width}x{_real.height}" if _real else "728x90",
                    "enabled": bool(_real.enabled) if _real else True,
                    "headline": headline,
                    "link_url": link_url,
                }
                if saved.get("videoUrl"):
                    slot["video_url"] = saved["videoUrl"]
                elif saved.get("imageUrl"):
                    slot["image_url"] = saved["imageUrl"]
                slots.append(slot)
            return {
                "slots": slots,
                "network": "pricepulse",
                "publisher_id": "pp-pub-12345",
                "simulated": True,
            }
        except Exception:
            pass  # Fall through to hardcoded defaults

    # Shipped defaults (no simulated ad saved). Creatives are local assets — a
    # placeholder ad must not phone home to a third-party CDN.
    return {
        "slots": [
            {
                "id": "header-banner",
                "type": "banner",
                "size": "728x90",
                "enabled": True,
                "headline": "Special Offer: 20% off Organic Avocados!",
                "image_url": "/static/public/ads/house-avocados.jpg",
                "link_url": "https://example.com/avocados"
            },
            {
                "id": "sidebar-skyscraper",
                "type": "skyscraper",
                "size": "160x600",
                "enabled": False
            },
            {
                "id": "results-native",
                "type": "native",
                "size": "fluid",
                "enabled": False
            },
            {
                "id": "footer-leaderboard",
                "type": "leaderboard",
                "size": "728x90",
                "enabled": True,
                "headline": "Fresh Veggies and Fruits Delivered Free",
                "image_url": "/static/public/ads/house-free-delivery.jpg",
                "link_url": "https://example.com/free-delivery"
            }
        ],
        "network": "pricepulse",
        "publisher_id": "pp-pub-12345",
    }


@app.post("/api/ads/simulate")
async def ads_simulate(request: Request, _admin: None = Depends(_require_ads_admin)):
    """Save a developer ad preview so all devices see the same ad.

    Body: { headline, linkUrl, imgData (base64), vidData (base64),
            imgW, imgH, imgPos, targets (list of slot ids),
            slotW, slotH }

    Every URL is checked (http(s) or same-origin only), target slots must exist
    and uploads are size- and type-checked — the preview can never inject a
    ``javascript:`` link or an arbitrary file into the page.
    """
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "Request body must be a JSON object")

    targets = body.get("targets") or ["header-banner", "footer-leaderboard"]
    if not isinstance(targets, list) or not all(isinstance(t, str) for t in targets):
        raise HTTPException(400, "targets must be a list of slot ids")
    known_slots = {s.id for s in ad_engine.load_inventory().slots}
    unknown = [t for t in targets if t not in known_slots]
    if unknown:
        raise HTTPException(400, f"Unknown ad slot(s): {', '.join(unknown)}")

    # Handle base64 image data -> save as file, reference by URL
    image_url = _media_url(body.get("imgUrl"), "imgUrl")
    if body.get("imgData") and str(body["imgData"]).startswith("data:"):
        image_url = _store_data_url(body["imgData"], "ad-img")

    # Handle base64 video data -> save as file
    video_url = _media_url(body.get("videoUrl"), "videoUrl")
    if body.get("vidData") and str(body["vidData"]).startswith("data:"):
        video_url = _store_data_url(body["vidData"], "ad-vid")

    saved_config = {
        "headline": str(body.get("headline") or "Sponsored")[:200],
        "linkUrl": _media_url(body.get("linkUrl") or "https://example.com", "linkUrl"),
        "imageUrl": image_url,
        "videoUrl": video_url,
        "imgW": body.get("imgW", "80px"),
        "imgH": body.get("imgH", "80px"),
        "imgPos": body.get("imgPos", "left"),
        "targets": targets,
        "slotW": body.get("slotW", "100%"),
        "slotH": body.get("slotH", "90px"),
        "savedAt": datetime.datetime.now().isoformat(),
    }
    _ADS_SIMULATED_PATH.write_text(json.dumps(saved_config, indent=2), encoding="utf-8")
    return {"ok": True, "message": "Ad config saved to server — all devices will see this ad"}


@app.delete("/api/ads/simulate")
async def ads_clear_simulated(_admin: None = Depends(_require_ads_admin)):
    """Clear the server-side simulated ad, reverting to defaults."""
    # Remove saved config
    if _ADS_SIMULATED_PATH.exists():
        _ADS_SIMULATED_PATH.unlink()
    # Clean up uploaded media files
    if _ADS_DIR.exists():
        for f in _ADS_DIR.iterdir():
            if f.name.startswith("ad-img-") or f.name.startswith("ad-vid-"):
                f.unlink(missing_ok=True)
    return {"ok": True, "message": "Simulated ad cleared — reverting to default ads"}


@app.get("/api/ads/simulated")
async def ads_get_simulated():
    """Return the current server-side simulated ad config, if any."""
    if _ADS_SIMULATED_PATH.exists():
        try:
            return {"ok": True, "config": json.loads(_ADS_SIMULATED_PATH.read_text(encoding="utf-8"))}
        except Exception:
            return {"ok": False}
    return {"ok": False}


# ═══════════════════════════════════════════════════════════════════
# Ad placement engine (slots, creatives, targeting, serving, pacing)
# ═══════════════════════════════════════════════════════════════════


class PlacementQuery(BaseModel):
    """The context one page view gives the ad engine. Contextual only."""

    slot: Optional[str] = None
    query: str = ""
    platform: str = ""
    location: str = ""
    device: str = "desktop"
    consent: bool = False
    visitor: str = "anonymous"
    record: bool = False

    def to_context(self) -> "ad_engine.ServeContext":
        device = self.device if self.device in ad_engine.DEVICES else "desktop"
        return ad_engine.ServeContext(
            query=self.query, platform=self.platform, location=self.location,
            device=device, consent=self.consent, visitor=self.visitor or "anonymous",
        )


@app.get("/api/ads/presets")
async def ads_presets():
    """Slot geometry presets and what the media engines can actually do."""
    return {"presets": media_service.list_specs(), "capabilities": media_service.capabilities()}


@app.post("/api/ads/placements")
async def ads_placements(req: PlacementQuery):
    """Resolve the ad placements for one page view.

    Consent-aware: with ``consent=false`` only the site's own house messages are
    eligible, never a paid placement.
    """
    ctx = req.to_context()
    if req.slot:
        return ad_engine.serve(req.slot, ctx, record=req.record)
    return ad_engine.public_config(ctx, record=req.record)


@app.post("/api/ads/impression")
async def ads_impression(req: Request):
    """Count a delivered impression (called by the frontend once the ad is visible)."""
    body = await req.json()
    creative_id = (body.get("creative_id") or "").strip()
    if not creative_id:
        raise HTTPException(400, "creative_id is required")
    # Only real creatives in this deployment's book may be counted — otherwise
    # anyone could inflate (or poison) a campaign's delivery numbers.
    inv = ad_engine.load_inventory()
    creative = next((c for c in inv.creatives if c.id == creative_id), None)
    if creative is None:
        raise HTTPException(404, f"No creative '{creative_id}' — impression not counted")
    slot_id = (body.get("slot_id") or "").strip()
    if slot_id and slot_id != creative.slot_id:
        raise HTTPException(
            409,
            f"Creative '{creative_id}' belongs to slot '{creative.slot_id}', not '{slot_id}'",
        )
    ctx = ad_engine.ServeContext(
        visitor=(body.get("visitor") or "anonymous"),
        query=(body.get("query") or ""),
        platform=(body.get("platform") or ""),
        device=(body.get("device") or "desktop") if (body.get("device") in ad_engine.DEVICES) else "desktop",
    )
    total = ad_engine.metrics.record_impression(creative_id, slot_id or creative.slot_id, ctx)
    return {"ok": True, "creative_id": creative_id, "impressions_total": total}


@app.post("/api/ads/click")
async def ads_click(req: Request):
    """Count a click on a creative."""
    body = await req.json()
    creative_id = (body.get("creative_id") or "").strip()
    if not creative_id:
        raise HTTPException(400, "creative_id is required")
    return {"ok": True, "creative_id": creative_id,
            "clicks": ad_engine.metrics.record_click(creative_id)}


@app.get("/api/ads/admin")
async def ads_admin():
    """The whole ad book plus delivery stats — the admin panel's data source."""
    return ad_engine.admin_snapshot()


@app.get("/api/ads/inventory")
async def ads_inventory():
    return ad_engine.load_inventory().model_dump()


@app.post("/api/ads/slots")
async def ads_upsert_slot(slot: ad_engine.Slot, _admin: None = Depends(_require_ads_admin)):
    """Create or replace a slot."""
    try:
        saved = ad_engine.upsert_slot(slot)
    except ad_engine.InventoryError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "slot": saved.as_dict()}


@app.delete("/api/ads/slots/{slot_id}")
async def ads_delete_slot(slot_id: str, _admin: None = Depends(_require_ads_admin)):
    if not ad_engine.delete_slot(slot_id):
        raise HTTPException(404, f"No slot '{slot_id}'")
    return {"ok": True, "deleted": slot_id}


@app.post("/api/ads/creatives")
async def ads_upsert_creative(creative: ad_engine.Creative, _admin: None = Depends(_require_ads_admin)):
    """Create or replace a creative, reporting anything an editor must fix."""
    try:
        return {"ok": True, **ad_engine.upsert_creative(creative)}
    except ad_engine.InventoryError as exc:
        raise HTTPException(400, str(exc))


@app.delete("/api/ads/creatives/{creative_id}")
async def ads_delete_creative(creative_id: str, _admin: None = Depends(_require_ads_admin)):
    if not ad_engine.delete_creative(creative_id):
        raise HTTPException(404, f"No creative '{creative_id}'")
    return {"ok": True, "deleted": creative_id}


@app.post("/api/ads/creatives/{creative_id}/fit")
async def ads_fit_creative(creative_id: str, req: Request, _admin: None = Depends(_require_ads_admin)):
    """Resize a creative's asset to its slot geometry and point the creative at it."""
    body = await req.json() if await req.body() else {}
    try:
        return {"ok": True, **ad_engine.fit_creative(
            creative_id,
            spec_id=body.get("spec"),
            mode=body.get("mode", "contain"),
            fmt=body.get("fmt", "jpeg"),
            quality=int(body.get("quality", 85)),
        )}
    except ad_engine.InventoryError as exc:
        raise HTTPException(400, str(exc))
    except media_service.MediaError as exc:
        raise HTTPException(422, str(exc))


@app.post("/api/ads/creatives/{creative_id}/validate")
async def ads_validate_creative(creative_id: str):
    """Check a creative against its slot without changing anything."""
    inv = ad_engine.load_inventory()
    creative = next((c for c in inv.creatives if c.id == creative_id), None)
    if creative is None:
        raise HTTPException(404, f"No creative '{creative_id}'")
    slot = next((s for s in inv.slots if s.id == creative.slot_id), None)
    if slot is None:
        raise HTTPException(409, f"Creative '{creative_id}' points at a slot that no longer exists")
    local = ad_engine._local_asset_path(creative.file)
    if local is None or not local.is_file():
        return {"ok": False, "validatable": False,
                "problems": ["Only creatives served from this deployment can be validated"],
                "spec": slot.spec().as_dict()}
    return {"validatable": True, **media_service.validate_creative(local, slot.spec())}


@app.post("/api/ads/reset")
async def ads_reset(_admin: None = Depends(_require_ads_admin)):
    """Restore the shipped house-only inventory."""
    return {"ok": True, "inventory": ad_engine.reset_inventory().model_dump()}


@app.get("/ads.txt", response_class=HTMLResponse)
async def ads_txt_file():
    """IAB ads.txt — who is authorised to sell this inventory."""
    text = ad_engine.ads_txt()
    contact = _load_contact()
    email = contact["ads_email"] or contact["support_email"]
    if email:
        # A buyer who finds the file needs an inbox, not just a publisher id.
        text = text.rstrip("\n") + f"\n# Advertising enquiries: {email}\n"
    return HTMLResponse(content=text, media_type="text/plain; charset=utf-8")


# ═══════════════════════════════════════════════════════════════════
# Media service — real image and video resizing for ad creatives
# ═══════════════════════════════════════════════════════════════════


class MediaPayload(BaseModel):
    """A base64 upload, matching how the existing dev panel already sends media."""

    filename: str = "creative.bin"
    data: str = Field(description="base64, with or without a data: URL prefix")
    spec: str = "leaderboard"
    mode: str = "contain"
    fmt: str = "jpeg"
    quality: int = 85
    probe_only: bool = False


def _store_upload(filename: str, data: str) -> Path:
    """Decode a base64 payload into the uploads directory, within the size budget."""
    raw = (data or "").strip()
    if not raw:
        raise HTTPException(400, "No file data supplied")
    if raw.startswith("data:"):
        _, _, raw = raw.partition(",")
    try:
        blob = base64.b64decode(raw, validate=False)
    except Exception as exc:
        raise HTTPException(400, f"Upload is not valid base64: {exc}")
    if not blob:
        raise HTTPException(400, "Upload decoded to an empty file")
    if len(blob) > media_service.MAX_INPUT_BYTES:
        raise HTTPException(
            413,
            f"Upload is {len(blob) / 1048576:.1f} MB — the limit is "
            f"{media_service.MAX_INPUT_BYTES / 1048576:.0f} MB",
        )
    unique = f"{uuid.uuid4().hex[:10]}-{filename or 'creative.bin'}"
    target = media_service.safe_output_path(_ADS_DIR, unique)
    target.write_bytes(blob)
    return target


@app.post("/api/media/resize")
async def media_resize(payload: MediaPayload):
    """Resize an uploaded image or video to a slot's geometry.

    The file type is detected from its content, not its name, and a video is
    transcoded with FFmpeg. Failures are reported as errors — never as a
    silently unchanged file.
    """
    source = _store_upload(payload.filename, payload.data)
    try:
        if payload.probe_only:
            return {"ok": True, "file": source.name, "info": media_service.probe(source)}
        result = media_service.resize(
            source, payload.spec, _ADS_DIR,
            mode=payload.mode, fmt=payload.fmt, quality=payload.quality,
        )
    except media_service.MediaError as exc:
        source.unlink(missing_ok=True)
        raise HTTPException(422, str(exc))
    result["url"] = f"/uploads/{result['file']}"
    result["source_file"] = source.name
    return {"ok": True, **result}


@app.post("/api/media/validate")
async def media_validate(payload: MediaPayload):
    """Check an upload against a slot and list everything that must change."""
    source = _store_upload(payload.filename, payload.data)
    try:
        report = media_service.validate_creative(source, payload.spec)
    except media_service.MediaError as exc:
        source.unlink(missing_ok=True)
        raise HTTPException(422, str(exc))
    report["file"] = source.name
    return report


@app.get("/api/media/capabilities")
async def media_capabilities():
    """Whether image/video processing is available here, and the presets offered."""
    return media_service.capabilities()


# ═══════════════════════════════════════════════════════════════════
# Donations — lawful collection only, gated on a recorded permit
# ═══════════════════════════════════════════════════════════════════


@app.get("/api/donations/status")
async def donations_status():
    """Whether donations can be accepted, and precisely what is missing if not."""
    return donation_service.status()


@app.get("/api/donations/summary")
async def donations_summary():
    return donation_service.summary()


@app.get("/api/donations")
async def donations_list(
    status: Optional[str] = Query(None, description="Filter by status"),
    limit: int = Query(100, description="Max records"),
):
    return {"donations": donation_service.list_donations(status, limit)}


@app.post("/api/donations/intent")
async def donations_intent(req: donation_service.DonationRequest):
    """Record a donation intent and obtain a payment page.

    Stored as ``pending``. It becomes ``paid`` only when the provider's signed
    webhook confirms it — never because a browser returned to a success URL.
    """
    try:
        return donation_service.create_intent(req)
    except donation_service.DonationError as exc:
        raise HTTPException(403, str(exc))


@app.post("/api/donations/webhook")
async def donations_webhook(request: Request):
    """Payment provider callback. Signature-verified and idempotent."""
    raw = await request.body()
    signature = request.headers.get("stripe-signature", "")
    try:
        return donation_service.handle_webhook(raw, signature)
    except donation_service.DonationError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/donations/settings")
async def donations_get_settings():
    """Public donation configuration. Secret keys are never returned."""
    return {"settings": donation_service.load_settings().as_public_dict(),
            "status": donation_service.status()}


@app.post("/api/donations/settings")
async def donations_save_settings(request: Request):
    """Update the non-secret donation settings (permit, purpose, provider choice)."""
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "Request body must be a JSON object")
    return {"ok": True, "settings": donation_service.save_settings(body).as_public_dict(),
            "status": donation_service.status()}


@app.get("/api/donations/{donation_id}")
async def donations_get(donation_id: str):
    found = donation_service.get_donation(donation_id)
    if found is None:
        raise HTTPException(404, f"No donation '{donation_id}'")
    return {**found, "events": donation_service.events(donation_id)}


@app.get("/api/donations/{donation_id}/receipt")
async def donations_receipt(donation_id: str):
    """A receipt — refused unless the donation is actually paid."""
    try:
        return donation_service.receipt(donation_id)
    except donation_service.DonationError as exc:
        raise HTTPException(409, str(exc))


@app.post("/api/donations/{donation_id}/refund")
async def donations_refund(donation_id: str, request: Request):
    """Record a refund (full or partial) against a paid donation."""
    body = await request.json() if await request.body() else {}
    amount = body.get("amount")
    try:
        return donation_service.refund(
            donation_id,
            amount=float(amount) if amount is not None else None,
            reason=str(body.get("reason") or ""),
        )
    except donation_service.DonationError as exc:
        raise HTTPException(409, str(exc))


# ═══════════════════════════════════════════════════════════════════
# Legal — policies, cookie registry, consent records, compliance checks
# ═══════════════════════════════════════════════════════════════════


class ConsentPayload(BaseModel):
    visitor: str
    functional: bool = False
    analytics: bool = False
    advertising: bool = False
    action: str = "save"


@app.get("/legal", response_class=HTMLResponse)
async def legal_index():
    return HTMLResponse(content=legal_service.render("privacy"))


@app.get("/legal/{doc_id}", response_class=HTMLResponse)
async def legal_doc(doc_id: str):
    """The policy pages, generated from this deployment's own configuration."""
    try:
        return HTMLResponse(content=legal_service.render(doc_id))
    except legal_service.LegalError as exc:
        raise HTTPException(404, str(exc))


@app.get("/api/legal/policies")
async def legal_policies():
    return {
        "version": legal_service.POLICY_VERSION,
        "documents": [
            {"id": d, "title": t, "url": f"/legal/{d}"}
            for d, t in legal_service.DOCS.items()
        ],
    }


@app.get("/api/legal/cookies")
async def legal_cookies():
    """Everything stored in the browser, with its category and purpose."""
    return {
        "policy_version": legal_service.POLICY_VERSION,
        "categories": legal_service.categories(),
        "storage": legal_service.cookie_registry(),
    }


@app.get("/api/legal/consent")
async def legal_get_consent(visitor: str = Query(..., description="The client's random visitor id")):
    try:
        return legal_service.consent_for(visitor)
    except legal_service.LegalError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/legal/consent")
async def legal_post_consent(payload: ConsentPayload, request: Request):
    """Record a consent decision. Append-only: the history is the evidence."""
    choice = legal_service.ConsentChoice(
        functional=payload.functional, analytics=payload.analytics,
        advertising=payload.advertising,
    )
    try:
        return legal_service.record_consent(
            payload.visitor, choice, action=payload.action,
            user_agent=request.headers.get("user-agent", ""),
        )
    except legal_service.LegalError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/legal/overview")
async def legal_overview():
    """The go-live compliance checklist, and what is still outstanding."""
    return legal_service.overview()


@app.get("/api/legal/consent/stats")
async def legal_consent_stats():
    """Aggregate consent outcomes — for the operator, never for profiling."""
    return legal_service.consent_stats()


if __name__ == "__main__":
    import threading
    import time as _time
    import urllib.request
    import webbrowser

    import uvicorn

    # Always bind to all interfaces (0.0.0.0) so LAN devices can connect.
    # HOST env var can still override this for production/Render deployments.
    _bind_host = HOST if HOST != "127.0.0.1" else "0.0.0.0"
    _site_url = f"http://localhost:{PORT}"
    logger.info(f"Launching {APP_NAME} v{APP_VERSION} on http://0.0.0.0:{PORT}")

    # Open the site in the user's browser as soon as the server answers. This is a
    # desktop tool, so launching it should land on the page, not on a terminal
    # that the user has to copy a URL out of. Server/Docker runs (and the .bat
    # launchers, which open the page themselves) set PRICEPULSE_NO_BROWSER=1.
    _no_browser = os.getenv("PRICEPULSE_NO_BROWSER", "").strip().lower() in {"1", "true", "yes", "on"}

    def _open_site_when_ready() -> None:
        for _ in range(120):  # up to ~60 s — first start can be slow (Playwright)
            try:
                with urllib.request.urlopen(f"{_site_url}/health", timeout=2) as response:
                    if response.status < 500:
                        break
            except Exception:
                _time.sleep(0.5)
        try:
            webbrowser.open(_site_url)
            logger.info(f"Opened {_site_url} in the default browser")
        except Exception as exc:  # a headless box has no browser; that is fine
            logger.warning(f"Could not open the browser: {exc}")

    if not _no_browser:
        threading.Thread(target=_open_site_when_ready, name="pricepulse-open-browser", daemon=True).start()

    uvicorn.run(app, host=_bind_host, port=PORT, log_level="info")
