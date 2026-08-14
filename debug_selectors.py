"""Check whether the EXACT selectors each scraper uses still match the live pages."""
import asyncio
from playwright.async_api import async_playwright
from scrapers.engine import _launch_browser

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

SITES = [
    ("spinneys", "https://www.spinneys.com/en-ae/search/?q=milk", ['.js-product-wrapper.product-bx', '.js-product-wrapper.product-slide', '.js-product-wrapper', '[class*="product-bx"]', '.product-name', '[class*="product-price"]']),
    ("choithrams", "https://www.choithrams.com/en/search?q=milk", ['.prd-col', '[class*="prd-"]', '[class*="product-card"]', '[class*="ProductCard"]', '[class*="product"]'],),
    ("lulu", "https://gcc.luluhypermarket.com/en-ae/list/?search_text=milk", ['a[href*="/p/"]', 'div[class*="rounded-v2-xs"]']),
]

async def probe(label, url, selectors):
    async with async_playwright() as pw:
        b = await _launch_browser(pw)
        ctx = await b.new_context(
            user_agent=UA, viewport={"width": 1280, "height": 900},
            locale="en-AE", timezone_id="Asia/Dubai", ignore_https_errors=True,
        )
        page = await ctx.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            await asyncio.sleep(6)
            for _ in range(3):
                try:
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                except Exception:
                    pass
                await asyncio.sleep(1)
            await asyncio.sleep(2)
            print(f"== {label} == final URL: {page.url[:90]}")
            for sel in selectors:
                try:
                    n = await page.evaluate(
                        "(sel) => document.querySelectorAll(sel).length", sel
                    )
                    print(f"  {sel}: {n}")
                except Exception as e:
                    print(f"  {sel}: ERR {str(e)[:80]}")
            # Sample HTML of first matching card for choithrams/spinneys
            sample_sel = selectors[0]
            html = await page.evaluate(
                "(sel) => { const el = document.querySelector(sel); return el ? el.outerHTML.slice(0, 700) : 'NONE'; }",
                sample_sel,
            )
            print(f"  SAMPLE {sample_sel}: {html[:600]}")
            print()
        except Exception as e:
            print(f"== {label} == ERROR: {str(e)[:200]}")
        await b.close()

async def main():
    for label, url, sels in SITES:
        await probe(label, url, sels)

asyncio.run(main())
