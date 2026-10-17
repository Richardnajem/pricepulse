"""Sanity tests for the search-hang fixes (no live scraping required)."""
import asyncio
import json
import sys
import time

import scrapers.engine as engine_mod
from scrapers.engine import GroceryScraperEngine, SCRAPER_TIMEOUT
from scrapers.models import GroceryProduct, SearchResult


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


async def main():
    await test_hang_is_bounded()
    await test_compute_best_value_no_rescrape()
    await test_safe_dump_serialization()
    print("\nAll engine fix tests passed")


if __name__ == "__main__":
    asyncio.run(main())
