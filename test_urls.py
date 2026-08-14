import asyncio
from playwright.async_api import async_playwright

URLS_TO_TEST = {
    "lulu": [
        "https://gcc.luluhypermarket.com/ae-en/search?text=milk",
        "https://www.luluhypermarket.com/ae-en/search?text=milk",
        "https://luluhypermarket.com/ae-en/search?q=milk",
    ],
    "carrefour": [
        "https://www.carrefouruae.com/mafuae/en/v3/search?query=milk",
        "https://www.carrefouruae.com/mafuae/en/search?query=milk",
        "https://www.carrefouruae.com/mkt/search?query=milk",
    ],
    "elgrocer": [
        "https://www.elgrocer.com/en/search?q=milk",
        "https://elgrocer.com/search?q=milk",
    ],
    "talabat": [
        "https://www.talabat.com/uae/groceries/search?q=milk",
        "https://www.talabat.com/uae/search?q=milk",
        "https://www.talabat.com/uae/market/search?q=milk",
    ],
    "choithrams": [
        "https://www.choithrams.com/en/catalogsearch/result/?q=milk",
        "https://www.choithrams.com/catalogsearch/result/?q=milk",
    ],
    "spinneys": [
        "https://www.spinneys.com/en-ae/search/?q=milk",
    ],
}

async def test_url(name, url):
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="en-AE",
            ignore_https_errors=True,
        )
        page = await context.new_page()
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=15000)
            status = resp.status if resp else "N/A"
            final_url = page.url
            title = await page.title()
            
            # Quick check if there are product elements
            product_count = await page.evaluate("""() => {
                const selectors = ['[class*="product"]', '[class*="Product"]', '[data-testid*="product"]'];
                let max = 0;
                for (const sel of selectors) {
                    const c = document.querySelectorAll(sel).length;
                    if (c > max) max = c;
                }
                return max;
            }""")
            
            redirect = " -> " + final_url if final_url != url else ""
            print(f"  [{name}] {url}{redirect} -> Status: {status}, Title: {title[:50]}, Products: {product_count}")
            
        except Exception as e:
            print(f"  [{name}] {url} -> ERROR: {str(e)[:100]}")
        finally:
            await browser.close()

async def main():
    for name, urls in URLS_TO_TEST.items():
        print(f"\n--- {name} ---")
        for url in urls:
            await test_url(name, url)

asyncio.run(main())
