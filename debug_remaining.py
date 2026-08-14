import asyncio
from playwright.async_api import async_playwright

async def test_site(name, urls_and_notes):
    print(f"\n{'='*60}")
    print(f"  {name}")
    print(f"{'='*60}")
    
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="en-AE",
            timezone_id="Asia/Dubai",
            ignore_https_errors=True,
        )
        page = await context.new_page()
        
        for url, note in urls_and_notes:
            print(f"\n  Testing: {url}")
            print(f"  Note: {note}")
            try:
                resp = await page.goto(url, wait_until="domcontentloaded", timeout=20000)
                status = resp.status if resp else "N/A"
                final_url = page.url
                print(f"  Status: {status}, Final: {final_url[:100]}")
                
                await asyncio.sleep(5)
                
                # Check body text
                body = await page.evaluate("() => document.body?.innerText?.substring(0, 2000) || ''")
                if "404" in body[:500] or "Not Found" in body[:500]:
                    print(f"  -> 404 page")
                elif "milk" in body.lower() or "AED" in body:
                    print(f"  -> Has content with 'milk' or 'AED'")
                    print(f"  Body preview: {body[:500]}")
                else:
                    print(f"  Body preview: {body[:500]}")
                
                # Check for product elements
                product_count = await page.evaluate("""() => {
                    const selectors = ['[class*="product"]', '[class*="Product"]', '[class*="item-card"]', '[class*="card"]'];
                    let max = 0;
                    let bestSel = '';
                    for (const sel of selectors) {
                        const c = document.querySelectorAll(sel).length;
                        if (c > max) { max = c; bestSel = sel; }
                    }
                    return { count: max, selector: bestSel };
                }""")
                if product_count['count'] > 0:
                    print(f"  Product elements: {product_count['count']} (selector: {product_count['selector']})")
                
            except Exception as e:
                print(f"  ERROR: {str(e)[:150]}")
        
        await browser.close()

async def main():
    # Lulu
    await test_site("Lulu", [
        ("https://www.luluhypermarket.com/en-ae/search/?text=milk", "Original URL"),
        ("https://www.luluhypermarket.com/en-ae", "Homepage"),
        ("https://gcc.luluhypermarket.com/en-ae", "GCC homepage"),
    ])
    
    # Talabat
    await test_site("Talabat", [
        ("https://www.talabat.com/uae/store/groceries?q=milk", "Groceries path"),
        ("https://www.talabat.com/uae/store/supermarket?q=milk", "Supermarket path"),
        ("https://www.talabat.com/uae", "Homepage"),
    ])
    
    # Choithrams
    await test_site("Choithrams", [
        ("https://www.choithrams.com/en", "Homepage"),
        ("https://www.choithrams.com/en/catalogsearch/result/?q=milk", "Search"),
        ("https://www.choithrams.com/en/search?q=milk", "Alternative search"),
    ])
    
    # El Grocer
    await test_site("El Grocer", [
        ("https://elgrocer.com", "Homepage"),
        ("https://elgrocer.com/#/search?q=milk", "Hash-based search"),
    ])

asyncio.run(main())
