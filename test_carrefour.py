import asyncio
from scrapers.engine import GroceryScraperEngine

async def test():
    engine = GroceryScraperEngine(scraper_keys=['carrefour'])
    result = await engine.search_single('milk')
    print(f'Carrefour: {result.total_results} products, {len(result.errors)} errors')
    if result.errors:
        for err in result.errors:
            print(f'  Error: {err}')
    for p in result.products[:5]:
        print(f'  {p.title[:50]} - AED {p.price_aed}')

asyncio.run(test())
