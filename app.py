import asyncio
import datetime
import json
import logging
import sys
import time
import traceback
from enum import Enum
from typing import List, Optional

from fastapi import FastAPI, Query, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from scrapers.engine import GroceryScraperEngine
from database import (
    get_price_history, get_price_trends, get_cheapest_over_time,
    get_price_stats, get_all_tracked_queries, get_platform_comparison
)

APP_VERSION = "2.0.0"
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

app = FastAPI(title=f"{APP_NAME} — UAE Grocery Price Scanner", version=APP_VERSION)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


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
    """Health check endpoint for load balancers and monitoring."""
    return {
        "status": "healthy",
        "app": APP_NAME,
        "version": APP_VERSION,
        "scrapers": len(GroceryScraperEngine.get_available_platforms()),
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
    with open("static/index.html", "r", encoding="utf-8") as f:
        return HTMLResponse(content=f.read())


@app.get("/api/version")
async def get_version():
    """Return app version and metadata."""
    return {
        "app": APP_NAME,
        "version": APP_VERSION,
        "scrapers": len(GroceryScraperEngine.get_available_platforms()),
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
        for query in req.queries:
            yield f"data: {json.dumps({'type': 'searching', 'query': query, 'total_platforms': total_platforms}, default=_json_default)}\n\n"

            # Stream per-platform progress via an asyncio queue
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


if __name__ == "__main__":
    import uvicorn
    logger.info(f"Launching {APP_NAME} v{APP_VERSION} on http://{HOST}:{PORT}")
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
