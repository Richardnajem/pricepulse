import asyncio
from scrapers.engine import GroceryScraperEngine

async def test_all():
    platforms = ['noon', 'spinneys', 'choithrams', 'carrefour', 'lulu', 'elgrocer', 'talabat', 'smiles', 'viva']
    
    for platform in platforms:
        try:
            engine = GroceryScraperEngine(scraper_keys=[platform])
            result = await engine.search_single('milk')
            print(f'{platform}: {result.total_results} products, {len(result.errors)} errors')
            if result.errors:
                for err in result.errors[:2]:
                    print(f'  Error: {err}')
            if result.products:
                print(f'  First: {result.products[0].title[:50]} - AED {result.products[0].price_aed}')
            else:
                print(f'  No products found')
        except Exception as e:
            print(f'{platform}: EXCEPTION - {str(e)[:100]}')

asyncio.run(test_all())
