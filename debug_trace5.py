"""Run the exact scraper JS with internal counters to see where products are dropped."""
import asyncio
import inspect
import re

from playwright.async_api import async_playwright

from scrapers.engine import _launch_browser
from scrapers.spinneys import SpinneysScraper
from scrapers.choithrams import ChoithramsScraper

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"


def extract_js(cls):
    """Extract the exact JS from a scraper's scrape method."""
    src = inspect.getsource(cls.scrape)
    m = re.search(r"page\.evaluate\(r?\"\"\"(.*?)\"\"\"\)", src, re.S)
    return m.group(1)


async def trace(cls, url):
    js = extract_js(cls)
    async with async_playwright() as pw:
        b = await _launch_browser(pw)
        ctx = await b.new_context(
            user_agent=UA, viewport={"width": 1280, "height": 900},
            locale="en-AE", timezone_id="Asia/Dubai",
            geolocation={"latitude": 24.3508, "longitude": 54.4777},
            permissions=["geolocation"], ignore_https_errors=True,
        )
        page = await ctx.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        # generous wait like the scraper does
        await asyncio.sleep(5)
        for _ in range(3):
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(1)
        await asyncio.sleep(3)

        # Instrumented JS: same as scraper but counts each step
        instrumented = js.replace(
            "const results = [];",
            "const results = []; const stats = {cards: 0, titled: 0, priced: 0, pushed: 0};",
        ).replace(
            "for (const card of cards) {",
            "for (const card of cards) { stats.cards++;",
        ).replace(
            "if (!title || title.length < 2) continue;",
            "if (!title || title.length < 2) { stats.titled_skip = (stats.titled_skip||0)+1; continue; }",
            1,
        )
        # count after title check: insert before '// Price'
        instrumented = instrumented.replace(
            "// Price - uses .price class",
            "stats.titled++; // Price - uses .price class",
        ).replace(
            "// Price",
            "stats.titled++; // Price",
            1,
        )
        instrumented = instrumented.replace(
            "if (price <= 0 || price > 10000) continue;",
            "if (price <= 0 || price > 10000) { stats.price_skip = (stats.price_skip||0)+1; continue; }",
        )
        instrumented = instrumented.replace(
            "results.push({",
            "stats.pushed++; results.push({",
        )
        instrumented = instrumented.replace("return results;", "return {results: results, stats: stats};")

        try:
            out = await page.evaluate(instrumented)
            stats = out.get("stats", {})
            print(f"== {cls.__name__} ==")
            print("  stats:", stats)
            for r in out.get("results", [])[:3]:
                print("   -", r.get("title", "?")[:50], "|", r.get("price"))
        except Exception as e:
            print(f"== {cls.__name__} == JS ERROR: {str(e)[:300]}")
        await b.close()


async def main():
    await trace(SpinneysScraper, "https://www.spinneys.com/en-ae/search/?q=milk")
    print()
    await trace(ChoithramsScraper, "https://www.choithrams.com/en/search?q=milk")


asyncio.run(main())
