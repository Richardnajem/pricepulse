import asyncio
import logging
import sys

logging.basicConfig(
    level=logging.DEBUG,
    format="%(levelname)s %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
for noisy in ("asyncio", "playwright", "urllib3", "httpcore"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

from scrapers.engine import GroceryScraperEngine


async def main():
    for query in ("bananas", "milk 1l"):
        engine = GroceryScraperEngine(scraper_keys=["noon"])
        res = await engine.search_single(query)
        print(f"=== {query}: total={res.total_results} succeeded={res.platforms_succeeded} errors={res.errors}")
        for p in res.products[:5]:
            print(f"   AED {p.price_aed:>8.2f} {p.title[:70]}")
        await engine.close()


asyncio.run(main())
