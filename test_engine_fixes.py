"""Sanity tests for the search-hang fixes (no live scraping required)."""
import asyncio
import json
import sys
import time

import scrapers.engine as engine_mod
from scrapers.base import BaseScraper
from scrapers.engine import GroceryScraperEngine, SCRAPER_TIMEOUT
from scrapers.models import GroceryProduct, SearchResult


# ── A fake Playwright so the speed tests never touch a real browser ──────
class _FakeBrowser:
    def __init__(self, counter):
        self.counter = counter

    async def new_context(self, **kwargs):
        self.counter["contexts"] += 1
        return object()

    async def close(self):
        self.counter["closed"] += 1


class _FakeChromium:
    def __init__(self, counter):
        self.counter = counter

    async def launch(self, **kwargs):
        self.counter["launches"] += 1
        return _FakeBrowser(self.counter)


class _FakePlaywright:
    def __init__(self, counter):
        self.chromium = _FakeChromium(counter)


class _FakePlaywrightContext:
    def __init__(self, counter):
        self.counter = counter

    async def __aenter__(self):
        return _FakePlaywright(self.counter)

    async def __aexit__(self, *exc):
        return False


def _install_fake_browser(counter):
    """Point the engine at a fake Playwright; returns a restore callable."""
    old_pw = engine_mod.async_playwright
    old_override = engine_mod._BROWSER_CHANNEL_OVERRIDE
    old_channel = engine_mod._BROWSER_CHANNEL
    engine_mod.async_playwright = lambda: _FakePlaywrightContext(counter)
    engine_mod._BROWSER_CHANNEL_OVERRIDE = "chromium"
    engine_mod._BROWSER_CHANNEL = "chromium"

    def restore():
        engine_mod.async_playwright = old_pw
        engine_mod._BROWSER_CHANNEL_OVERRIDE = old_override
        engine_mod._BROWSER_CHANNEL = old_channel

    return restore


class FakeFastScraper:
    platform_name = "Fake Fast"

    def __init__(self, n=5):
        self.n = n

    async def scrape(self, context, query):
        await asyncio.sleep(0.2)
        return [
            GroceryProduct(platform="Fake Fast", title=f"{query} {i}", price_aed=10 + i, search_query=query)
            for i in range(self.n)
        ]


class FakeHangScraper:
    platform_name = "Fake Hang"

    async def scrape(self, context, query):
        await asyncio.sleep(9999)  # never finishes on its own
        return []


async def test_hang_is_bounded():
    engine_mod.SCRAPER_TIMEOUT = 3.0  # shrink so the test is fast
    engine_mod.ALL_SCRAPERS["fakehang"] = FakeHangScraper
    engine = GroceryScraperEngine(scraper_keys=["fakehang"])
    t0 = time.time()
    result = await engine.search_single("milk")
    elapsed = time.time() - t0
    assert result.total_results == 0, "hang scraper must not return products"
    assert len(result.errors) == 1, f"expected 1 timeout error, got {result.errors}"
    assert "timed out" in result.errors[0].lower()
    assert elapsed < 20, f"search was NOT bounded; took {elapsed:.1f}s"
    print(f"[PASS] hang scraper bounded in {elapsed:.1f}s -> {result.errors[0]}")


async def test_compute_best_value_no_rescrape():
    engine_mod.ALL_SCRAPERS["fakefast"] = FakeFastScraper
    engine = GroceryScraperEngine(scraper_keys=["fakefast"])

    # Build results as if they were already streamed
    results = {
        "milk": SearchResult(
            query="milk",
            products=[
                GroceryProduct(platform="A", title="Milk 1L", price_aed=5.0, original_price_aed=7.0, search_query="milk"),
                GroceryProduct(platform="B", title="Milk 2L", price_aed=9.0, search_query="milk"),
            ],
        ),
        "eggs": SearchResult(query="eggs", products=[]),
    }
    best = engine.compute_best_value(results)
    assert len(best) == 1, "empty query result should be skipped"
    assert best[0].query == "milk"
    assert best[0].best_price.price_aed == 5.0
    assert best[0].average_price == 7.0
    assert best[0].price_range == "AED 5.00 - AED 9.00"
    print("[PASS] compute_best_value uses collected results (no re-scrape)")


async def test_safe_dump_serialization():
    from backend.app import _safe_dump, _json_default
    prod = GroceryProduct(platform="X", title="T", price_aed=1.5, search_query="q")
    data = _safe_dump(prod)
    blob = json.dumps(data, default=_json_default)  # must not raise
    assert '"price_aed": 1.5' in blob
    print("[PASS] _safe_dump + json.dumps handles datetime/enums without crashing")


# ═══════════════════════════════════════════════════════════════════
# Speed work: one browser per request, short-lived cache, circuit breaker
# ═══════════════════════════════════════════════════════════════════

class CountingScraper(BaseScraper):
    """Returns one relevant product per query and counts its calls."""

    def __init__(self):
        super().__init__("Counter", "https://example.com")
        self.calls = 0

    async def scrape(self, context, query):
        self.calls += 1
        return [GroceryProduct(
            platform="Counter", title=f"{query} 1kg", price_aed=5.0,
            search_query=query,
        )]


async def test_one_browser_for_multi_item_search():
    counter = {"launches": 0, "contexts": 0, "closed": 0}
    scraper = CountingScraper()
    engine_mod.ALL_SCRAPERS["counting"] = lambda: scraper
    old_cache = engine_mod.SEARCH_CACHE_TTL
    old_save = engine_mod.save_search_results
    engine_mod.SEARCH_CACHE_TTL = 0          # isolate the launch count
    engine_mod.save_search_results = lambda *a, **k: None
    engine_mod.clear_search_cache()
    restore_browser = _install_fake_browser(counter)
    try:
        engine = GroceryScraperEngine(scraper_keys=["counting"])
        results = await engine.search_multiple(["milk", "eggs", "rice"])
        assert counter["launches"] == 1, (
            f"expected 1 browser launch for 3 items, got {counter['launches']}"
        )
        assert scraper.calls == 3, scraper.calls
        assert all(r.products for r in results.values()), results
        assert counter["closed"] == 1, "the shared browser must be closed once"
    finally:
        restore_browser()
        engine_mod.SEARCH_CACHE_TTL = old_cache
        engine_mod.save_search_results = old_save
    print(f"[PASS] 3 items share 1 browser launch (was 3) — {scraper.calls} scrapes")


async def test_repeat_search_is_cached_and_labelled():
    counter = {"launches": 0, "contexts": 0, "closed": 0}
    scraper = CountingScraper()
    engine_mod.ALL_SCRAPERS["counting"] = lambda: scraper
    old_cache = engine_mod.SEARCH_CACHE_TTL
    old_save = engine_mod.save_search_results
    engine_mod.SEARCH_CACHE_TTL = 60
    engine_mod.save_search_results = lambda *a, **k: None
    engine_mod.clear_search_cache()
    restore_browser = _install_fake_browser(counter)
    try:
        engine = GroceryScraperEngine(scraper_keys=["counting"])
        first = await engine.search_single("milk")
        second = await engine.search_single("milk")
        assert first.cached is False
        assert second.cached is True, "the repeat search should come from the cache"
        assert second.cache_age_seconds >= 0
        assert scraper.calls == 1, f"cache miss: scraped {scraper.calls} times"
        assert counter["launches"] == 1, counter
        assert [p.title for p in second.products] == [p.title for p in first.products]

        # A different area is a different price context — never served from cache.
        other = await engine.search_single("milk", coords={"latitude": 25.2, "longitude": 55.27})
        assert other.cached is False and scraper.calls == 2
        assert counter["launches"] == 2
    finally:
        restore_browser()
        engine_mod.SEARCH_CACHE_TTL = old_cache
        engine_mod.save_search_results = old_save
        engine_mod.clear_search_cache()
    print("[PASS] repeat search served from cache (1 scrape, labelled with its age)")


class FlakyScraper(BaseScraper):
    """Always fails, and records how often it was actually attempted."""

    def __init__(self):
        super().__init__("Always Fails", "https://example.com")
        self.calls = 0

    async def scrape(self, context, query):
        self.calls += 1
        raise RuntimeError("boom")


async def test_repeated_failures_are_paused_not_retried_forever():
    counter = {"launches": 0, "contexts": 0, "closed": 0}
    scraper = FlakyScraper()
    engine_mod.ALL_SCRAPERS["flaky"] = lambda: scraper
    old_cache = engine_mod.SEARCH_CACHE_TTL
    old_save = engine_mod.save_search_results
    old_threshold = engine_mod.SCRAPER_FAILURE_THRESHOLD
    old_cooldown = engine_mod.SCRAPER_COOLDOWN
    engine_mod.SEARCH_CACHE_TTL = 0
    engine_mod.save_search_results = lambda *a, **k: None
    engine_mod.SCRAPER_FAILURE_THRESHOLD = 2
    engine_mod.SCRAPER_COOLDOWN = 60.0
    engine_mod.reset_platform_health()
    engine_mod.clear_search_cache()
    restore_browser = _install_fake_browser(counter)
    try:
        engine = GroceryScraperEngine(scraper_keys=["flaky"])
        first = await engine.search_single("milk")
        second = await engine.search_single("milk")
        assert any("boom" in e for e in first.errors), first.errors
        assert any("boom" in e for e in second.errors), second.errors
        assert scraper.calls == 2, scraper.calls

        paused = await engine.search_single("milk")
        assert scraper.calls == 2, "a paused platform must not be launched again"
        assert any("skipped for" in e and "consecutive failures" in e for e in paused.errors), paused.errors
        assert paused.total_results == 0
        assert engine_mod._cooldown_remaining("Always Fails") > 0

        # The pause is temporary and resettable — a recovered site is retried.
        engine_mod.reset_platform_health()
        await engine.search_single("milk")
        assert scraper.calls == 3, scraper.calls
    finally:
        restore_browser()
        engine_mod.SEARCH_CACHE_TTL = old_cache
        engine_mod.save_search_results = old_save
        engine_mod.SCRAPER_FAILURE_THRESHOLD = old_threshold
        engine_mod.SCRAPER_COOLDOWN = old_cooldown
        engine_mod.reset_platform_health()
        engine_mod.clear_search_cache()
    print("[PASS] circuit breaker pauses a repeatedly failing platform, then retries it")


async def main():
    await test_hang_is_bounded()
    await test_compute_best_value_no_rescrape()
    await test_safe_dump_serialization()
    await test_one_browser_for_multi_item_search()
    await test_repeat_search_is_cached_and_labelled()
    await test_repeated_failures_are_paused_not_retried_forever()
    print("\nAll engine fix tests passed")


if __name__ == "__main__":
    asyncio.run(main())
