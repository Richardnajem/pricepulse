"""Probe what each site serves to our automation browser - page title, URL, body text, product-ish elements."""
import asyncio
from playwright.async_api import async_playwright
from scrapers.engine import _launch_browser

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

SITES = [
    ("spinneys", "https://www.spinneys.com/en-ae/search/?q=milk"),
    ("choithrams", "https://www.choithrams.com/en/search?q=milk"),
    ("lulu", "https://gcc.luluhypermarket.com/en-ae/list/?search_text=milk"),
    ("noon", "https://www.noon.com/uae-en/"),
]

async def probe(label, url):
    async with async_playwright() as pw:
        b = await _launch_browser(pw)
        ctx = await b.new_context(
            user_agent=UA, viewport={"width": 1280, "height": 900},
            locale="en-AE", timezone_id="Asia/Dubai", ignore_https_errors=True,
        )
        page = await ctx.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            await asyncio.sleep(7)
            title = await page.title()
            final_url = page.url
            text = await page.evaluate(
                "() => document.body ? document.body.innerText.slice(0, 800) : '(no body)'"
            )
            cards = await page.evaluate(
                """() => {
                    const sel = ['a[href*="/p/"]', '[class*="product"] a', '[class*="Product"] a',
                                 'article a', '[class*="card"] a'];
                    let found = {};
                    for (const s of sel) {
                        const n = document.querySelectorAll(s).length;
                        if (n) found[s] = n;
                    }
                    const imgs = document.querySelectorAll('img[alt]').length;
                    return JSON.stringify({sel: found, imgs: imgs});
                }"""
            )
            print(f"== {label} ==")
            print("URL:", final_url[:110])
            print("TITLE:", title[:90])
            print("CARDS:", cards[:200])
            print("TEXT:", text.replace("\n", " | ")[:450])
            print()
        except Exception as e:
            print(f"== {label} == ERROR: {str(e)[:200]}")
        await b.close()

async def main():
    for label, url in SITES:
        await probe(label, url)

asyncio.run(main())
