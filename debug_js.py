"""Test the exact scraper JS on live pages without instrumentation."""
import asyncio
import inspect
import re

from playwright.async_api import async_playwright

from scrapers.engine import _launch_browser
from scrapers.spinneys import SpinneysScraper
from scrapers.choithrams import ChoithramsScraper
from scrapers.lulu import LuluScraper

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"


def extract_js(cls):
    src = inspect.getsource(cls.scrape)
    m = re.search(r'page\.evaluate\(r?"""(.*?)"""\)', src, re.S)
    return m.group(1)


async def trace(cls, url):
    js = extract_js(cls)
    print(f"== {cls.__name__} == JS length: {len(js)}")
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
        await asyncio.sleep(5)
        for _ in range(3):
            try:
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            except Exception:
                pass
            await asyncio.sleep(1)
        await asyncio.sleep(3)
        try:
            out = await page.evaluate(js)
            print(f"  results: {len(out)}")
            for r in out[:3]:
                print("   -", r.get("title", "?")[:50], "|", r.get("price"))
        except Exception as e:
            print(f"  JS ERROR: {str(e)[:300]}")
        await b.close()


async def main():
    await trace(SpinneysScraper, "https://www.spinneys.com/en-ae/search/?q=milk")
    print()
    await trace(ChoithramsScraper, "https://www.choithrams.com/en/search?q=milk")
    print()
    await trace(LuluScraper, "https://gcc.luluhypermarket.com/en-ae/list/?search_text=milk")


asyncio.run(main())
