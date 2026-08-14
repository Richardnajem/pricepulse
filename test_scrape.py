import asyncio
from scrapers.engine import GroceryScraperEngine

async def test():
    # Test with just noon first
    engine = GroceryScraperEngine(scraper_keys=['noon'])
    result = await engine.search_single('milk')
    print('Total products:', result.total_results)
    print('Errors:', result.errors)
    print('Platforms succeeded:', result.platforms_succeeded)
    for p in result.products[:3]:
        print(f'  {p.platform}: {p.title} - AED {p.price_aed}')

asyncio.run(test())
