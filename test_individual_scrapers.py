#!/usr/bin/env python3
"""Test each scraper individually to identify which ones return 0 results."""

import sys
import asyncio
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)

async def test_scraper(scraper_class, name):
    """Test a single scraper."""
    from playwright.async_api import async_playwright
    
    scraper = scraper_class()
    print(f"\n{'='*60}")
    print(f"Testing: {name}")
    print(f"{'='*60}")
    
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                channel="chrome",
                headless=True,
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"]
            )
            context = await browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                viewport={"width": 1280, "height": 900},
                locale="en-AE",
                timezone_id="Asia/Dubai",
                geolocation={"latitude": 24.3508, "longitude": 54.4777},
                permissions=["geolocation"],
                ignore_https_errors=True,
            )
            
            products = await asyncio.wait_for(
                scraper.scrape(context, "chicken"),
                timeout=90
            )
            
            await browser.close()
            
            if products:
                print(f"[OK] {name}: {len(products)} products found")
                for i, p in enumerate(products[:3], 1):
                    print(f"  {i}. AED {p.price_aed:.2f} | {p.title[:50]}")
                if len(products) > 3:
                    print(f"  ... and {len(products)-3} more")
                return True, len(products)
            else:
                print(f"[FAIL] {name}: 0 products returned")
                return False, 0
                
    except asyncio.TimeoutError:
        print(f"[FAIL] {name}: TIMED OUT after 90s")
        return False, 0
    except Exception as e:
        print(f"[FAIL] {name}: ERROR - {str(e)[:100]}")
        return False, 0

async def main():
    from scrapers.noon import NoonScraper
    from scrapers.lulu import LuluScraper
    from scrapers.carrefour import CarrefourScraper
    from scrapers.elgrocer import ElGrocerScraper
    from scrapers.talabat import TalabatScraper
    from scrapers.choithrams import ChoithramsScraper
    from scrapers.spinneys import SpinneysScraper
    from scrapers.smiles import SmilesScraper
    from scrapers.viva import VivaScraper
    
    scrapers = [
        (NoonScraper, "Noon Groceries"),
        (CarrefourScraper, "Carrefour UAE"),
        (LuluScraper, "Lulu Hypermarket"),
        (ChoithramsScraper, "Choithrams"),
        (SpinneysScraper, "Spinneys"),
        (ElGrocerScraper, "El Grocer"),
        (TalabatScraper, "Talabat Market"),
        (SmilesScraper, "Smiles Grocery"),
        (VivaScraper, "Viva Grocery"),
    ]
    
    results = []
    for scraper_class, name in scrapers:
        success, count = await test_scraper(scraper_class, name)
        results.append((name, success, count))
    
    print("\n" + "="*60)
    print("SUMMARY")
    print("="*60)
    
    working = [(n, c) for n, s, c in results if s]
    broken = [(n, c) for n, s, c in results if not s]
    
    if working:
        print(f"\n[OK] Working scrapers ({len(working)}):")
        for name, count in working:
            print(f"  - {name}: {count} products")
    
    if broken:
        print(f"\n[FAIL] Broken/empty scrapers ({len(broken)}):")
        for name, count in broken:
            print(f"  - {name}: {count} products")
    
    total = sum(c for _, _, c in results)
    print(f"\nTotal products across all scrapers: {total}")

if __name__ == "__main__":
    asyncio.run(main())
