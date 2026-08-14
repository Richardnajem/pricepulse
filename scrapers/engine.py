import asyncio
import logging
import sys
import time
import datetime
from typing import Awaitable, Callable, List, Dict, Optional

from playwright.async_api import async_playwright

logger = logging.getLogger("scraper.engine")

# Add parent directory to path for database module
sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))
from database import save_search_results

from .models import GroceryProduct, SearchResult, BestValueItem
from .noon import NoonScraper
from .lulu import LuluScraper
from .carrefour import CarrefourScraper
from .elgrocer import ElGrocerScraper
from .talabat import TalabatScraper
from .choithrams import ChoithramsScraper
from .spinneys import SpinneysScraper
from .smiles import SmilesScraper
from .viva import VivaScraper


ALL_SCRAPERS = {
    "noon": NoonScraper,
    "lulu": LuluScraper,
    "carrefour": CarrefourScraper,
    "elgrocer": ElGrocerScraper,
    "talabat": TalabatScraper,
    "choithrams": ChoithramsScraper,
    "spinneys": SpinneysScraper,
    # Smiles (smiles.ae) and Viva (viva.ae) are currently offline.
    # Keep the classes available for explicit use but exclude from defaults.
    # "smiles": SmilesScraper,
    # "viva": VivaScraper,
}

# Default delivery location: M44, Mussafah (Abu Dhabi, UAE).
# Store sites use this to show local stock and delivery-zone pricing.
DEFAULT_COORDS = {"latitude": 24.3508, "longitude": 54.4777}

# Hard per-platform cap. If a scraper (or Playwright page.close()/click retry)
# ever hangs, the task is cancelled after this many seconds so the overall
# search ALWAYS completes instead of stalling the UI forever.
SCRAPER_TIMEOUT = 90.0
LAUNCH_TIMEOUT = 45.0
CLOSE_TIMEOUT = 10.0
# Hard overall cap: the *entire* search (all platforms) must finish within
# this time regardless of individual scraper timeouts. Prevents the app from
# appearing stuck when multiple scrapers hang simultaneously.
OVERALL_SEARCH_TIMEOUT = 180.0

# Minimum relevance score (0-1) for a product to be kept.  Products below
# this threshold are considered off-topic (e.g. cucumber when searching
# for chicken) and discarded.
MIN_RELEVANCE_THRESHOLD = 0.15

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


async def _launch_browser(p):
    """Launch Playwright Chromium, preferring a real Chrome install.

    Real Chrome has a different TLS/HTTP2 fingerprint which several UAE
    marketplaces (noon, Carrefour, Lulu, ...) accept, while the bundled
    Chromium gets actively rejected (ERR_HTTP2_PROTOCOL_ERROR / hangs).
    """
    try:
        browser = await asyncio.wait_for(
            p.chromium.launch(
                channel="chrome",
                headless=True,
                args=BROWSER_ARGS,
            ),
            timeout=LAUNCH_TIMEOUT,
        )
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

    async def _search_single_inner(
        self,
        query: str,
        geo: dict,
        progress_cb: ProgressCallback,
    ) -> tuple:
        """Core search logic (products, errors, succeeded). Separated so the
        outer ``search_single`` can wrap it in an overall timeout."""
        async with async_playwright() as p:
            browser = await asyncio.wait_for(
                _launch_browser(p), timeout=LAUNCH_TIMEOUT
            )

            # Guard context creation too — a wedged Playwright must not hang.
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
                f"Starting search for '{query}' across {len(self.scrapers)} platforms"
            )
            start_time = time.time()

            # ── Per-scraper runner with hard timeout ──────────────────
            async def _run(scraper):
                name = scraper.platform_name
                if progress_cb:
                    try:
                        await progress_cb(name, "start", None)
                    except Exception:
                        pass
                task = asyncio.create_task(scraper.scrape(context, query))
                # Consume exceptions so "Task exception was never retrieved"
                # is never logged.
                def _on_done(t):
                    if not t.cancelled() and t.exception() is not None:
                        pass  # exception consumed
                task.add_done_callback(_on_done)
                try:
                    res = await asyncio.wait_for(task, timeout=SCRAPER_TIMEOUT)
                    if progress_cb:
                        try:
                            await progress_cb(name, "done", len(res))
                        except Exception:
                            pass
                    return res
                except asyncio.TimeoutError:
                    msg = f"timed out after {int(SCRAPER_TIMEOUT)}s"
                    logger.warning(f"{name}: {msg}")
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

            # Guard browser shutdown — a wedged renderer must not hang.
            try:
                await asyncio.wait_for(browser.close(), timeout=CLOSE_TIMEOUT)
            except Exception as e:
                logger.warning(f"Browser close failed (ignored): {e}")

        # ── Collect & validate products ───────────────────────────────
        products: List[GroceryProduct] = []
        errors: List[str] = []
        succeeded = 0
        live_cutoff = (
            datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(minutes=10)
        )
        # Reference scraper for relevance scoring (any one will do —
        # compute_relevance is stateless).
        _ref_scraper = self.scrapers[0] if self.scrapers else None

        for i, res in enumerate(nested):
            scraper_name = self.scrapers[i].platform_name
            if isinstance(res, list):
                live_products = []
                for prod in res:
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

                    live_products.append(prod)

                products.extend(live_products)
                discarded = len(res) - len(live_products)
                if discarded:
                    logger.warning(
                        f"{scraper_name}: Discarded {discarded} products "
                        f"(stale or irrelevant)"
                    )
                if live_products:
                    succeeded += 1
                    logger.info(
                        f"{scraper_name}: {len(live_products)} relevant products"
                    )
                elif res:
                    logger.warning(
                        f"{scraper_name}: {len(res)} products found but "
                        f"all stale or irrelevant"
                    )
                else:
                    logger.warning(f"{scraper_name}: Returned 0 products")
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

    async def search_single(
        self,
        query: str,
        coords: Optional[dict] = None,
        progress_cb: ProgressCallback = None,
    ) -> SearchResult:
        """Search for a single item across all platforms.

        Wrapped in an *overall* timeout so the app never appears stuck
        even if every individual scraper hangs simultaneously.
        """
        geo = coords or DEFAULT_COORDS
        start_time = time.time()
        try:
            products, errors, succeeded, elapsed = await asyncio.wait_for(
                self._search_single_inner(query, geo, progress_cb),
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

        return result

    async def search_multiple(
        self,
        queries: List[str],
        coords: Optional[dict] = None,
        progress_cb: ProgressCallback = None,
    ) -> Dict[str, SearchResult]:
        """Search for multiple items. Returns dict of query -> SearchResult."""
        results = {}
        for q in queries:
            results[q] = await self.search_single(q.strip(), coords=coords, progress_cb=progress_cb)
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
