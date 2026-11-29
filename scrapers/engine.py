import asyncio
import logging
import os
import sys
import time
import datetime
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Awaitable, Callable, List, Dict, Optional

from playwright.async_api import async_playwright

logger = logging.getLogger("scraper.engine")

# Add parent directory to path for backend module
sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))
from backend.database import save_search_results

from .models import GroceryProduct, SearchResult, BestValueItem
from .noon import NoonScraper
from .lulu import LuluScraper
from .carrefour import CarrefourScraper
from .elgrocer import ElGrocerScraper
from .talabat import TalabatScraper
from .choithrams import ChoithramsScraper
from .spinneys import SpinneysScraper
from .kibsons import KibsonsScraper
from .amazon import AmazonFreshScraper
from .grandiose import GrandioseScraper
from .unioncoop import UnionCoopScraper
from .deliveroo import DeliverooScraper
from .instashop import InstashopScraper
from .keeta import KeetaScraper
from .talabat_food import TalabatFoodScraper
from .deliveroo_food import DeliverooFoodScraper
from .noon_food import NoonFoodScraper
from .careem_food import CareemFoodScraper
from .smiles import SmilesScraper
from .viva import VivaScraper


ALL_SCRAPERS = {
    # ── Active web-based scrapers ─────────────────────────────────
    "noon": NoonScraper,
    "lulu": LuluScraper,
    "carrefour": CarrefourScraper,
    "choithrams": ChoithramsScraper,
    "spinneys": SpinneysScraper,
    "kibsons": KibsonsScraper,
    "amazon": AmazonFreshScraper,
    "grandiose": GrandioseScraper,
    "unioncoop": UnionCoopScraper,
    "deliveroo": DeliverooScraper,
    # ── Present but not enabled — measured 2026-10-29 ────────────────
    # Instashop: Cloudflare serves "Attention Required / Sorry, you have been
    # blocked" to the automated browser on every route, so there is no DOM and no
    # JSON to read — a selector problem this is not. Off so a search does not pay
    # ~15s for nothing; the scraper stays here for a proxy/fingerprint solution.
    # "instashop": InstashopScraper,
    # Talabat mart: the address/branch bootstrap is implemented and fails closed
    # ("no delivery address could be set"), which is honest — but without the
    # address the catalogue is unreachable, so it returns 0 after ~40s. Off until
    # the address selector is confirmed against the live DOM.
    # "talabat": TalabatScraper,
    # ── Disabled: known broken storefronts ─────────────────────────
    # El Grocer — storefront search API returns [] for every query.
    # "elgrocer": ElGrocerScraper,
    # Smiles (smiles.ae) redirects to an Etisalat 404.
    # "smiles": SmilesScraper,
    # Viva (viva.ae) — the domain is parked: TLS fails with
    # ERR_SSL_UNRECOGNIZED_NAME_ALERT and the host answers from a parking
    # provider, so there is no storefront left to scrape. (It also used to hang
    # until the platform timeout on every search.) Re-enable only if it returns.
    # "viva": VivaScraper,
}

# ── Food Delivery Scrapers ──────────────────────────────────────
ALL_FOOD_SCRAPERS = {
    "talabat_food": TalabatFoodScraper,
    "deliveroo_food": DeliverooFoodScraper,
    "noon_food": NoonFoodScraper,
    "keeta": KeetaScraper,
    "careem_food": CareemFoodScraper,
}

# Default delivery location: M44, Mussafah (Abu Dhabi, UAE).
# Store sites use this to show local stock and delivery-zone pricing.
DEFAULT_COORDS = {"latitude": 24.3508, "longitude": 54.4777}

# Hard per-platform cap. Reduced to 60s — scrapers that have real content
# return in well under 60s; 90s only delays the overall response when broken.
SCRAPER_TIMEOUT = float(os.getenv("SCRAPER_TIMEOUT_SECONDS", "60"))
LAUNCH_TIMEOUT = 40.0
CLOSE_TIMEOUT = 8.0
# Per-platform result cap — we only display and store the top N results.
# Keeping this tight makes the UI fast and the DB lean.
MAX_RESULTS_PER_PLATFORM = 20
# Hard overall cap for all platforms combined.
OVERALL_SEARCH_TIMEOUT = 150.0

# Minimum relevance score (0-1) for a product to be kept.  Products below
# this threshold are considered off-topic (e.g. cucumber when searching
# for chicken) and discarded.
MIN_RELEVANCE_THRESHOLD = 0.08

# Anti-bot walls (noon, carrefour, lulu, ...) reject the bundled Chromium's
# HTTP/2/TLS fingerprint. A real Google Chrome install passes. We try Chrome
# first and fall back to the bundled Chromium when Chrome is not available.
BROWSER_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-sandbox",
    "--disable-dev-shm-usage",
]

# Progress callback: async fn(platform_name: str, status: str, payload)
#   status: "start"  (payload None)
#           "done"   (payload int  = product count)
#           "error"  (payload str  = error message)
ProgressCallback = Optional[Callable[[str, str, object], Awaitable[None]]]

# ── Result cache ─────────────────────────────────────────────────────
# A repeated identical search (same items, platforms and delivery area) is
# answered from memory for a short window instead of re-scraping every
# storefront. Prices move, so the window is deliberately short and the cached
# result is labelled with its age — an old price is never presented as live.
SEARCH_CACHE_TTL = float(os.getenv("SEARCH_CACHE_TTL_SECONDS", "120"))
SEARCH_CACHE_MAX = int(os.getenv("SEARCH_CACHE_MAX_ENTRIES", "64"))
_result_cache: Dict[tuple, tuple] = {}

# ── Per-platform circuit breaker ─────────────────────────────────────
# A storefront that fails twice in a row is paused briefly instead of costing
# every later search the full timeout. It is still reported (as skipped, with
# the reason), never counted as a success, and retried automatically when the
# cooldown expires, so a site that recovers comes back without a restart.
SCRAPER_FAILURE_THRESHOLD = int(os.getenv("SCRAPER_FAILURE_THRESHOLD", "2"))
SCRAPER_COOLDOWN = float(os.getenv("SCRAPER_COOLDOWN_SECONDS", "180"))
_platform_health: Dict[str, Dict[str, object]] = {}


class PlatformSkipped(Exception):
    """A platform the circuit breaker is resting after repeated failures."""


class PlatformBlocked(Exception):
    """A storefront served an anti-bot wall. Reported, never counted as empty."""


def _cooldown_remaining(name: str) -> float:
    state = _platform_health.get(name)
    if not state:
        return 0.0
    return max(0.0, float(state.get("until", 0.0) or 0.0) - time.time())


def _note_failure(name: str, error: str) -> None:
    state = _platform_health.setdefault(name, {"count": 0, "until": 0.0, "last": ""})
    state["count"] = int(state.get("count", 0)) + 1
    state["last"] = str(error)[:200]
    if state["count"] >= SCRAPER_FAILURE_THRESHOLD:
        state["until"] = time.time() + SCRAPER_COOLDOWN
        logger.warning(
            f"{name}: {state['count']} consecutive failures — pausing it for "
            f"{int(SCRAPER_COOLDOWN)}s (last: {str(error)[:120]})"
        )


def _note_success(name: str) -> None:
    if _platform_health.pop(name, None):
        logger.info(f"{name}: recovered — circuit breaker reset")


def reset_platform_health() -> None:
    """Forget recorded failures (tests, and after a manual health check)."""
    _platform_health.clear()


def clear_search_cache() -> None:
    """Drop cached search results (used by tests)."""
    _result_cache.clear()


async def _close_browser(browser) -> None:
    """Close a browser without ever letting a wedged renderer hang the request."""
    try:
        await asyncio.wait_for(browser.close(), timeout=CLOSE_TIMEOUT)
    except Exception as e:
        logger.warning(f"Browser close failed (ignored): {e}")


# The channel is probed once per process: retrying a missing Chrome on every
# request just adds launch latency. "auto" = try Chrome, remember the answer.
_BROWSER_CHANNEL: Optional[str] = None
_BROWSER_CHANNEL_OVERRIDE = (os.getenv("BROWSER_CHANNEL", "") or "").strip().lower() or None


async def _launch_browser(p):
    """Launch Playwright Chromium, preferring a real Chrome install.

    Real Chrome has a different TLS/HTTP2 fingerprint which several UAE
    marketplaces (noon, Carrefour, Lulu, ...) accept, while the bundled
    Chromium gets actively rejected (ERR_HTTP2_PROTOCOL_ERROR / hangs).
    """
    global _BROWSER_CHANNEL
    channel = _BROWSER_CHANNEL_OVERRIDE or _BROWSER_CHANNEL or "auto"
    if channel != "chromium":
        try:
            browser = await asyncio.wait_for(
                p.chromium.launch(
                    channel="chrome",
                    headless=True,
                    args=BROWSER_ARGS,
                ),
                timeout=LAUNCH_TIMEOUT,
            )
            _BROWSER_CHANNEL = "chrome"
            logger.info("Launched real Google Chrome (channel=chrome)")
            return browser
        except asyncio.TimeoutError:
            logger.warning("Chrome launch timed out — trying bundled Chromium")
        except Exception as e:
            logger.warning(
                f"Real Chrome unavailable ({e}); falling back to bundled Chromium. "
                "Note: noon, Carrefour and Lulu reject the bundled Chromium fingerprint "
                "and will return 0 products without Chrome installed."
            )
        _BROWSER_CHANNEL = "chromium"
    return await asyncio.wait_for(
        p.chromium.launch(headless=True, args=BROWSER_ARGS),
        timeout=LAUNCH_TIMEOUT,
    )


class GroceryScraperEngine:
    def __init__(self, scraper_keys: Optional[List[str]] = None):
        if scraper_keys:
            self.scrapers = [
                ALL_SCRAPERS[k]() for k in scraper_keys if k in ALL_SCRAPERS
            ]
        else:
            self.scrapers = [cls() for cls in ALL_SCRAPERS.values()]

    @asynccontextmanager
    async def browser_session(self, coords: Optional[dict] = None):
        """One browser + context shared by every query in a request.

        A Chromium launch costs seconds, so re-launching it per item was pure
        latency. Each scraper still opens (and closes) its own page inside this
        context, so sites cannot leak state between searches.
        """
        geo = coords or DEFAULT_COORDS
        async with async_playwright() as p:
            browser = await asyncio.wait_for(
                _launch_browser(p), timeout=LAUNCH_TIMEOUT
            )
            try:
                # Guard context creation: a wedged Playwright must not hang.
                context = await asyncio.wait_for(
                    browser.new_context(
                        user_agent=(
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/126.0.0.0 Safari/537.36"
                        ),
                        viewport={"width": 1280, "height": 900},
                        locale="en-AE",
                        timezone_id="Asia/Dubai",
                        geolocation={
                            "latitude": float(geo.get("latitude", DEFAULT_COORDS["latitude"])),
                            "longitude": float(geo.get("longitude", DEFAULT_COORDS["longitude"])),
                        },
                        permissions=["geolocation"],
                        ignore_https_errors=True,
                    ),
                    timeout=LAUNCH_TIMEOUT,
                )
            except BaseException:
                await _close_browser(browser)
                raise
            try:
                yield context
            finally:
                await _close_browser(browser)

    async def _search_single_inner(
        self,
        query: str,
        geo: dict,
        progress_cb: ProgressCallback,
        context=None,
    ) -> tuple:
        """Core search logic (products, errors, succeeded).

        Separated so callers can wrap it in an overall timeout, and accept an
        already-open context (see :meth:`browser_session`) so several queries
        share one browser.
        """
        async with AsyncExitStack() as stack:
            if context is None:
                context = await stack.enter_async_context(self.browser_session(geo))

            logger.info(
                f"Starting search for '{query}' across {len(self.scrapers)} platforms"
            )
            start_time = time.time()

            # ── Per-scraper runner: hard timeout + circuit breaker ─────
            async def _run(scraper):
                name = scraper.platform_name
                if progress_cb:
                    try:
                        await progress_cb(name, "start", None)
                    except Exception:
                        pass

                # A platform the breaker paused is reported, not silently
                # dropped — "skipped" is never dressed up as success.
                remaining = _cooldown_remaining(name)
                if remaining > 0:
                    state = _platform_health.get(name, {})
                    msg = (
                        f"skipped for {int(remaining)}s more after "
                        f"{state.get('count', 0)} consecutive failures "
                        f"(last: {state.get('last', 'unknown')})"
                    )
                    logger.warning(f"{name}: {msg}")
                    if progress_cb:
                        try:
                            await progress_cb(name, "error", msg)
                        except Exception:
                            pass
                    return PlatformSkipped(msg)

                # Tell the scraper when it must be done (2s of slack under the
                # hard kill) and forget any results from a previous query.
                scraper.deadline = time.monotonic() + max(5.0, SCRAPER_TIMEOUT - 2.0)
                scraper.partial_products = []
                scraper.blocked_reason = None

                task = asyncio.create_task(scraper.scrape(context, query))
                # Consume exceptions so "Task exception was never retrieved"
                # is never logged.
                def _on_done(t):
                    if not t.cancelled() and t.exception() is not None:
                        pass  # exception consumed
                task.add_done_callback(_on_done)
                try:
                    res = await asyncio.wait_for(task, timeout=SCRAPER_TIMEOUT)
                    # The storefront may have served a bot wall instead of
                    # results. That is a failure with a reason, not "no
                    # matches": report it and let the breaker rest the site.
                    if isinstance(res, list) and not res:
                        blocked = getattr(scraper, "blocked_reason", None)
                        if blocked:
                            _note_failure(name, str(blocked))
                            if progress_cb:
                                try:
                                    await progress_cb(name, "error", str(blocked))
                                except Exception:
                                    pass
                            return PlatformBlocked(f"blocked — {blocked}")
                    _note_success(name)
                    if progress_cb:
                        try:
                            await progress_cb(name, "done", len(res))
                        except Exception:
                            pass
                    return res
                except asyncio.TimeoutError:
                    msg = f"timed out after {int(SCRAPER_TIMEOUT)}s"
                    task.cancel()
                    # A scraper that already extracted real products keeps them:
                    # a slow second phase must not throw away the first phase.
                    partial = list(getattr(scraper, "partial_products", []) or [])
                    if partial:
                        logger.warning(
                            f"{name}: {msg} — keeping {len(partial)} products "
                            f"already extracted"
                        )
                        _note_success(name)
                        if progress_cb:
                            try:
                                await progress_cb(name, "done", len(partial))
                            except Exception:
                                pass
                        return partial
                    logger.warning(f"{name}: {msg}")
                    _note_failure(name, msg)
                    if progress_cb:
                        try:
                            await progress_cb(name, "error", msg)
                        except Exception:
                            pass
                    return TimeoutError(msg)
                except Exception as e:
                    _note_failure(name, str(e)[:200])
                    if progress_cb:
                        try:
                            await progress_cb(name, "error", str(e)[:200])
                        except Exception:
                            pass
                    return e

            tasks = [_run(scraper) for scraper in self.scrapers]
            nested = await asyncio.gather(*tasks, return_exceptions=True)
            elapsed = time.time() - start_time
            logger.debug(f"'{query}': all platforms settled in {elapsed:.1f}s")

        # ── Collect & validate products ───────────────────────────────
        products: List[GroceryProduct] = []
        errors: List[str] = []
        succeeded = 0
        live_cutoff = (
            datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(minutes=10)
        )
        # Reference scraper for relevance scoring (stateless).
        _ref_scraper = self.scrapers[0] if self.scrapers else None
        # Global dedup across all scrapers — same title+price from 2 sources
        # (e.g. noon + noonminutes) should appear only once.
        _global_seen: set = set()
        # Per-platform counters to enforce MAX_RESULTS_PER_PLATFORM
        _platform_counts: Dict[str, int] = {}

        for i, res in enumerate(nested):
            scraper_name = self.scrapers[i].platform_name
            if isinstance(res, list):
                live_products = []
                for prod in res:
                    # ── Per-platform cap ───────────────────────────────
                    if _platform_counts.get(scraper_name, 0) >= MAX_RESULTS_PER_PLATFORM:
                        break

                    # Stale-data check
                    ts = getattr(prod, "scraped_at", None)
                    if ts is not None:
                        try:
                            if isinstance(ts, str):
                                prod_dt = datetime.datetime.fromisoformat(
                                    ts.replace("Z", "+00:00")
                                )
                            elif isinstance(ts, datetime.datetime):
                                prod_dt = (
                                    ts
                                    if ts.tzinfo
                                    else ts.replace(tzinfo=datetime.timezone.utc)
                                )
                            else:
                                prod_dt = datetime.datetime.now(
                                    datetime.timezone.utc
                                )
                            if prod_dt < live_cutoff:
                                logger.warning(
                                    f"{scraper_name}: Discarding stale "
                                    f"product '{prod.title}'"
                                )
                                continue
                        except Exception:
                            pass

                    # ── Relevance scoring ──────────────────────────────
                    if _ref_scraper is not None:
                        prod.relevance_score = (
                            _ref_scraper.compute_relevance(prod.title, query)
                        )
                        if prod.relevance_score < MIN_RELEVANCE_THRESHOLD:
                            logger.info(
                                f"{scraper_name}: Filtered irrelevant "
                                f"'{prod.title[:50]}' "
                                f"(relevance={prod.relevance_score:.2f})"
                            )
                            continue

                    # ── Cross-scraper dedup (e.g. Noon + Noon Minutes) ─
                    dedup_key = f"{scraper_name}|{prod.title.lower().strip()}|{round(prod.price_aed, 2)}"
                    if dedup_key in _global_seen:
                        logger.debug(f"Dedup: skipping duplicate '{prod.title[:50]}' from {scraper_name}")
                        continue
                    _global_seen.add(dedup_key)

                    live_products.append(prod)
                    _platform_counts[scraper_name] = _platform_counts.get(scraper_name, 0) + 1

                products.extend(live_products)
                discarded = len(res) - len(live_products)
                if discarded:
                    logger.warning(
                        f"{scraper_name}: Discarded {discarded} products "
                        f"(stale, irrelevant, capped, or duplicate)"
                    )
                if live_products:
                    succeeded += 1
                    logger.info(
                        f"{scraper_name}: {len(live_products)} relevant products (cap={MAX_RESULTS_PER_PLATFORM})"
                    )
                elif res:
                    logger.warning(
                        f"{scraper_name}: {len(res)} products found but "
                        f"all filtered"
                    )
                else:
                    logger.warning(f"{scraper_name}: Returned 0 products")
                    # Never let an empty platform pass as success. The search
                    # result carries `errors`, and the UI shows them, so a
                    # store that returns nothing says so — and says why when an
                    # anti-bot wall is the cause.
                    blocked = getattr(self.scrapers[i], "blocked_reason", None)
                    errors.append(
                        f"{scraper_name}: blocked — {blocked}"
                        if blocked
                        else f"{scraper_name}: returned 0 products"
                    )
            elif isinstance(res, Exception):
                err_msg = f"{scraper_name}: {str(res)[:200]}"
                errors.append(err_msg)
                logger.error(f"Scraper error: {err_msg}")

        # ── Multi-criteria sort ───────────────────────────────────────
        # 1. relevance DESC (most relevant first)
        # 2. price ASC  (cheapest first among equally-relevant)
        # 3. rating DESC (best-rated among same-price)
        def _sort_key(p: GroceryProduct):
            rating = p.rating if p.rating is not None else 0
            return (-p.relevance_score, p.price_aed, -rating)

        products.sort(key=_sort_key)

        logger.info(
            f"Search completed in {elapsed:.1f}s: {len(products)} relevant "
            f"products from {succeeded}/{len(self.scrapers)} platforms"
        )

        return products, errors, succeeded, elapsed

    # ── Cache helpers ────────────────────────────────────────────────
    def _cache_key(self, query: str, geo: dict) -> tuple:
        return (
            (query or "").strip().lower(),
            tuple(sorted(s.platform_name for s in self.scrapers)),
            round(float(geo.get("latitude", DEFAULT_COORDS["latitude"])), 3),
            round(float(geo.get("longitude", DEFAULT_COORDS["longitude"])), 3),
        )

    def _cache_get(self, query: str, geo: dict) -> Optional[SearchResult]:
        if SEARCH_CACHE_TTL <= 0:
            return None
        key = self._cache_key(query, geo)
        entry = _result_cache.get(key)
        if not entry:
            return None
        stored_at, result = entry
        age = time.time() - stored_at
        if age > SEARCH_CACHE_TTL:
            _result_cache.pop(key, None)
            return None
        cached = result.model_copy(deep=True)
        cached.cached = True
        cached.cache_age_seconds = round(age, 1)
        return cached

    def _cache_put(self, query: str, geo: dict, result: SearchResult) -> None:
        """Remember a successful search. Empty results are never cached — a
        transient block should be retried on the next search, not echoed."""
        if SEARCH_CACHE_TTL <= 0 or not result.products:
            return
        key = self._cache_key(query, geo)
        if key not in _result_cache and len(_result_cache) >= SEARCH_CACHE_MAX:
            oldest = min(_result_cache.items(), key=lambda kv: kv[1][0])[0]
            _result_cache.pop(oldest, None)
        _result_cache[key] = (time.time(), result.model_copy(deep=True))

    async def _replay_progress(self, result: SearchResult, progress_cb: ProgressCallback) -> None:
        """Emit the platform events the client expects for a cached result."""
        if not progress_cb:
            return
        counts: Dict[str, int] = {}
        for product in result.products:
            counts[product.platform] = counts.get(product.platform, 0) + 1
        for scraper in self.scrapers:
            name = scraper.platform_name
            try:
                await progress_cb(name, "done", counts.get(name, 0))
            except Exception:
                pass

    async def _run_query(
        self,
        query: str,
        geo: dict,
        progress_cb: ProgressCallback,
        context=None,
    ) -> SearchResult:
        """Cache lookup → scrape (in *context* when given) → persist + cache.

        Wrapped in an *overall* timeout so the app never appears stuck even if
        every individual scraper hangs simultaneously.
        """
        cached = self._cache_get(query, geo)
        if cached is not None:
            logger.info(
                f"'{query}': served from cache ({cached.cache_age_seconds:.0f}s old)"
            )
            await self._replay_progress(cached, progress_cb)
            return cached

        start_time = time.time()
        try:
            products, errors, succeeded, elapsed = await asyncio.wait_for(
                self._search_single_inner(query, geo, progress_cb, context=context),
                timeout=OVERALL_SEARCH_TIMEOUT,
            )
        except asyncio.TimeoutError:
            elapsed = time.time() - start_time
            products, errors, succeeded = [], [
                f"Overall search timed out after {int(OVERALL_SEARCH_TIMEOUT)}s"
            ], 0
            logger.error(
                f"Search for '{query}' timed out after {elapsed:.1f}s "
                f"(overall limit {OVERALL_SEARCH_TIMEOUT}s)"
            )
        except Exception as exc:
            elapsed = time.time() - start_time
            products, errors, succeeded = [], [str(exc)[:200]], 0
            logger.error(f"Search for '{query}' failed: {exc}")

        result = SearchResult(
            query=query,
            products=products,
            total_results=len(products),
            platforms_searched=len(self.scrapers),
            platforms_succeeded=succeeded,
            errors=errors,
        )

        if products:
            try:
                save_search_results(query, products)
                logger.debug(f"Saved {len(products)} products to database")
            except Exception as e:
                logger.warning(f"Database save failed: {e}")
            self._cache_put(query, geo, result)

        return result

    async def search_single(
        self,
        query: str,
        coords: Optional[dict] = None,
        progress_cb: ProgressCallback = None,
    ) -> SearchResult:
        """Search for a single item across all platforms."""
        return await self._run_query(query, coords or DEFAULT_COORDS, progress_cb)

    async def search_with_context(
        self,
        context,
        query: str,
        coords: Optional[dict] = None,
        progress_cb: ProgressCallback = None,
    ) -> SearchResult:
        """Run one query inside an already-open :meth:`browser_session`."""
        return await self._run_query(query, coords or DEFAULT_COORDS, progress_cb, context=context)

    async def search_multiple(
        self,
        queries: List[str],
        coords: Optional[dict] = None,
        progress_cb: ProgressCallback = None,
    ) -> Dict[str, SearchResult]:
        """Search several items over one browser session.

        Returns a dict keyed by the query as supplied. Queries already in the
        short-lived cache are answered without scraping or launching anything.
        """
        geo = coords or DEFAULT_COORDS
        results: Dict[str, SearchResult] = {}
        pending: List[tuple] = []
        for raw in queries:
            clean = (raw or "").strip()
            if not clean:
                continue
            cached = self._cache_get(clean, geo)
            if cached is not None:
                logger.info(f"'{clean}': served from cache ({cached.cache_age_seconds:.0f}s old)")
                await self._replay_progress(cached, progress_cb)
                results[raw] = cached
            else:
                pending.append((raw, clean))

        if not pending:
            return results

        try:
            async with self.browser_session(geo) as context:
                for raw, clean in pending:
                    results[raw] = await self._run_query(
                        clean, geo, progress_cb, context=context
                    )
        except Exception as exc:
            # The session itself could not be opened — report it per query
            # rather than losing the whole request.
            logger.error(f"Multi-item search session failed: {exc}")
            for raw, clean in pending:
                results.setdefault(raw, SearchResult(
                    query=clean,
                    products=[],
                    platforms_searched=len(self.scrapers),
                    errors=[str(exc)[:200]],
                ))
        return results

    @staticmethod
    def compute_best_value(results: Dict[str, SearchResult]) -> List[BestValueItem]:
        """Compute best-value picks from already-collected search results.

        Pure computation — does NOT re-scrape. The best item is chosen by a
        composite score: higher relevance + lower price + higher rating.
        """
        best_values = []

        for query, search_result in results.items():
            if not search_result.products:
                continue

            all_products = search_result.products

            # Rank by composite score: relevance (weight 2) – price (normalised)
            # + rating bonus.
            prices = [p.price_aed for p in all_products if p.price_aed > 0]
            max_price = max(prices) if prices else 1.0

            def _composite(p: GroceryProduct) -> float:
                rel = getattr(p, "relevance_score", 0.5)
                price_norm = 1.0 - (p.price_aed / max_price) if max_price else 0
                rating = (p.rating or 0) / 5.0
                return rel * 2 + price_norm + rating * 0.5

            ranked = sorted(all_products, key=_composite, reverse=True)
            best = ranked[0]

            avg_price = sum(prices) / len(prices) if prices else 0
            price_range = (
                f"AED {min(prices):.2f} - AED {max(prices):.2f}"
                if prices
                else "N/A"
            )

            total_savings = 0.0
            for p in all_products:
                if p.offer and p.offer.savings:
                    total_savings += p.offer.savings

            best_values.append(
                BestValueItem(
                    query=query,
                    best_price=best,
                    all_options=all_products,
                    total_savings=round(total_savings, 2),
                    average_price=round(avg_price, 2),
                    price_range=price_range,
                )
            )

        return best_values

    async def search_best_value(self, queries: List[str], coords: Optional[dict] = None) -> List[BestValueItem]:
        """Search multiple items and find the best value for each."""
        results = await self.search_multiple(queries, coords=coords)
        return self.compute_best_value(results)

    @staticmethod
    def get_available_platforms() -> List[Dict[str, str]]:
        """Return list of available platform keys and names."""
        return [
            {"key": k, "name": cls().platform_name}
            for k, cls in ALL_SCRAPERS.items()
        ]


# ═══════════════════════════════════════════════════════════════════
# Food Delivery Engine — separate from grocery
# ═══════════════════════════════════════════════════════════════════

FOOD_SCRAPER_TIMEOUT = 60.0
FOOD_OVERALL_TIMEOUT = 200.0
FOOD_MAX_RESULTS_PER_PLATFORM = 25


class FoodDeliveryEngine:
    """Search engine for restaurant food delivery apps (Talabat Food,
    Deliveroo Food, Noon Food, Keeta, Careem FOOD).

    Mirrors the GroceryScraperEngine interface but uses the separate
    ``ALL_FOOD_SCRAPERS`` registry.
    """

    def __init__(self, scraper_keys: Optional[List[str]] = None):
        if scraper_keys:
            self.scrapers = [
                ALL_FOOD_SCRAPERS[k]() for k in scraper_keys if k in ALL_FOOD_SCRAPERS
            ]
        else:
            self.scrapers = [cls() for cls in ALL_FOOD_SCRAPERS.values()]

    async def _search_single_inner(
        self,
        query: str,
        geo: dict,
        progress_cb: ProgressCallback,
    ) -> tuple:
        """Core search logic (products, errors, succeeded)."""
        async with async_playwright() as p:
            browser = await asyncio.wait_for(
                _launch_browser(p), timeout=LAUNCH_TIMEOUT
            )

            context = await asyncio.wait_for(
                browser.new_context(
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/126.0.0.0 Safari/537.36"
                    ),
                    viewport={"width": 1280, "height": 900},
                    locale="en-AE",
                    timezone_id="Asia/Dubai",
                    geolocation={
                        "latitude": float(geo.get("latitude", DEFAULT_COORDS["latitude"])),
                        "longitude": float(geo.get("longitude", DEFAULT_COORDS["longitude"])),
                    },
                    permissions=["geolocation"],
                    ignore_https_errors=True,
                ),
                timeout=LAUNCH_TIMEOUT,
            )

            logger.info(
                f"[Food] Starting search for '{query}' across {len(self.scrapers)} platforms"
            )
            start_time = time.time()

            async def _run(scraper):
                name = scraper.platform_name
                if progress_cb:
                    try:
                        await progress_cb(name, "start", None)
                    except Exception:
                        pass
                task = asyncio.create_task(scraper.scrape(context, query))
                def _on_done(t):
                    if not t.cancelled() and t.exception() is not None:
                        pass
                task.add_done_callback(_on_done)
                try:
                    res = await asyncio.wait_for(task, timeout=FOOD_SCRAPER_TIMEOUT)
                    if progress_cb:
                        try:
                            await progress_cb(name, "done", len(res))
                        except Exception:
                            pass
                    return res
                except asyncio.TimeoutError:
                    msg = f"timed out after {int(FOOD_SCRAPER_TIMEOUT)}s"
                    logger.warning(f"[Food] {name}: {msg}")
                    task.cancel()
                    if progress_cb:
                        try:
                            await progress_cb(name, "error", msg)
                        except Exception:
                            pass
                    return TimeoutError(msg)
                except Exception as e:
                    if progress_cb:
                        try:
                            await progress_cb(name, "error", str(e)[:200])
                        except Exception:
                            pass
                    return e

            tasks = [_run(scraper) for scraper in self.scrapers]
            nested = await asyncio.gather(*tasks, return_exceptions=True)
            elapsed = time.time() - start_time

            try:
                await asyncio.wait_for(browser.close(), timeout=CLOSE_TIMEOUT)
            except Exception as e:
                logger.warning(f"[Food] Browser close failed (ignored): {e}")

        # ── Collect & validate products ───────────────────────────────
        products: List[GroceryProduct] = []
        errors: List[str] = []
        succeeded = 0
        _ref_scraper = self.scrapers[0] if self.scrapers else None
        _global_seen: set = set()
        _platform_counts: Dict[str, int] = {}

        for i, res in enumerate(nested):
            scraper_name = self.scrapers[i].platform_name
            if isinstance(res, list):
                live_products = []
                for prod in res:
                    if _platform_counts.get(scraper_name, 0) >= FOOD_MAX_RESULTS_PER_PLATFORM:
                        break

                    if _ref_scraper is not None:
                        prod.relevance_score = (
                            _ref_scraper.compute_relevance(prod.title, query)
                        )
                        # Food queries use a slightly lower threshold
                        if prod.relevance_score < 0.05:
                            continue

                    dedup_key = f"{scraper_name}|{prod.title.lower().strip()}|{round(prod.price_aed, 2)}"
                    if dedup_key in _global_seen:
                        continue
                    _global_seen.add(dedup_key)

                    live_products.append(prod)
                    _platform_counts[scraper_name] = _platform_counts.get(scraper_name, 0) + 1

                products.extend(live_products)
                if live_products:
                    succeeded += 1
                    logger.info(
                        f"[Food] {scraper_name}: {len(live_products)} items"
                    )
            elif isinstance(res, Exception):
                err_msg = f"{scraper_name}: {str(res)[:200]}"
                errors.append(err_msg)
                logger.error(f"[Food] Scraper error: {err_msg}")

        # Sort: relevance DESC, then price ASC
        def _sort_key(p: GroceryProduct):
            rating = p.rating if p.rating is not None else 0
            return (-p.relevance_score, p.price_aed, -rating)
        products.sort(key=_sort_key)

        logger.info(
            f"[Food] Search completed in {elapsed:.1f}s: {len(products)} items "
            f"from {succeeded}/{len(self.scrapers)} platforms"
        )

        return products, errors, succeeded, elapsed

    async def search_single(
        self,
        query: str,
        coords: Optional[dict] = None,
        progress_cb: ProgressCallback = None,
    ) -> SearchResult:
        """Search for a single food item across all food platforms."""
        geo = coords or DEFAULT_COORDS
        start_time = time.time()
        try:
            products, errors, succeeded, elapsed = await asyncio.wait_for(
                self._search_single_inner(query, geo, progress_cb),
                timeout=FOOD_OVERALL_TIMEOUT,
            )
        except asyncio.TimeoutError:
            elapsed = time.time() - start_time
            products, errors, succeeded = [], [
                f"Overall search timed out after {int(FOOD_OVERALL_TIMEOUT)}s"
            ], 0
        except Exception as exc:
            elapsed = time.time() - start_time
            products, errors, succeeded = [], [str(exc)[:200]], 0

        return SearchResult(
            query=query,
            products=products,
            total_results=len(products),
            platforms_searched=len(self.scrapers),
            platforms_succeeded=succeeded,
            errors=errors,
        )

    async def search_multiple(
        self,
        queries: List[str],
        coords: Optional[dict] = None,
        progress_cb: ProgressCallback = None,
    ) -> Dict[str, SearchResult]:
        """Search for multiple food items."""
        results = {}
        for q in queries:
            results[q] = await self.search_single(q.strip(), coords=coords, progress_cb=progress_cb)
        return results

    @staticmethod
    def compute_best_value(results: Dict[str, SearchResult]) -> List[BestValueItem]:
        """Compute best-value picks from food search results."""
        best_values = []
        for query, search_result in results.items():
            if not search_result.products:
                continue
            all_products = search_result.products
            prices = [p.price_aed for p in all_products if p.price_aed > 0]
            max_price = max(prices) if prices else 1.0

            def _composite(p: GroceryProduct) -> float:
                rel = getattr(p, "relevance_score", 0.5)
                price_norm = 1.0 - (p.price_aed / max_price) if max_price else 0
                rating = (p.rating or 0) / 5.0
                return rel * 2 + price_norm + rating * 0.5

            ranked = sorted(all_products, key=_composite, reverse=True)
            best = ranked[0]
            avg_price = sum(prices) / len(prices) if prices else 0
            price_range = (
                f"AED {min(prices):.2f} - AED {max(prices):.2f}"
                if prices else "N/A"
            )

            total_savings = 0.0
            for p in all_products:
                if p.offer and p.offer.savings:
                    total_savings += p.offer.savings

            best_values.append(
                BestValueItem(
                    query=query,
                    best_price=best,
                    all_options=all_products,
                    total_savings=round(total_savings, 2),
                    average_price=round(avg_price, 2),
                    price_range=price_range,
                )
            )
        return best_values

    @staticmethod
    def get_available_platforms() -> List[Dict[str, str]]:
        """Return list of available food delivery platform keys and names."""
        return [
            {"key": k, "name": cls().platform_name}
            for k, cls in ALL_FOOD_SCRAPERS.items()
        ]
