"""Trace the exact scraper flow with intermediate diagnostics to find where products get lost."""
import asyncio
import traceback

from playwright.async_api import async_playwright

from scrapers.base import BaseScraper
from scrapers.engine import _launch_browser
from scrapers.spinneys import SpinneysScraper
from scrapers.choithrams import ChoithramsScraper
from scrapers.lulu import LuluScraper

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"


async def trace_scraper(cls, url):
    async with async_playwright() as pw:
        b = await _launch_browser(pw)
        ctx = await b.new_context(
            user_agent=UA, viewport={"width": 1280, "height": 900},
            locale="en-AE", timezone_id="Asia/Dubai",
            geolocation={"latitude": 24.3508, "longitude": 54.4777},
            permissions=["geolocation"], ignore_https_errors=True,
        )
        page = await ctx.new_page()
        scraper = cls()
        # Monkeypatch _safe_goto to log the final URL and status
        orig_goto = scraper._safe_goto

        async def safe_goto(page, url, timeout=25000):
            ok = await orig_goto(page, url, timeout=timeout)
            print(f"  _safe_goto -> {ok}")
            print(f"  final URL: {page.url[:100]}")
            return ok

        scraper._safe_goto = safe_goto
        try:
            prods = await scraper.scrape(ctx, "milk")
            print(f"RESULT {scraper.platform_name}: {len(prods)} products")
        except Exception:
            traceback.print_exc()
        await b.close()


async def main():
    print("=== SPINNEYS ===")
    await trace_scraper(SpinneysScraper, "https://www.spinneys.com/en-ae/search/?q=milk")
    print()
    print("=== CHOITHRAMS ===")
    await trace_scraper(ChoithramsScraper, "https://www.choithrams.com/en/search?q=milk")
    print()
    print("=== LULU ===")
    await trace_scraper(LuluScraper, "https://gcc.luluhypermarket.com/en-ae/list/?search_text=milk")


asyncio.run(main())
