import asyncio
from playwright.async_api import async_playwright

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="en-AE",
            ignore_https_errors=True,
        )
        page = await context.new_page()
        
        # Try Carrefour search page that returned 200
        url = "https://www.carrefouruae.com/mafuae/en/search?query=milk"
        await page.goto(url, wait_until="networkidle", timeout=60000)
        await asyncio.sleep(3)
        
        final_url = page.url
        title = await page.title()
        print(f"URL: {url}")
        print(f"Final URL: {final_url}")
        print(f"Title: {title}")
        
        # Check if it's an SPA that loads content dynamically
        body = await page.evaluate("() => document.body?.innerText?.substring(0, 5000) || ''")
        print(f"\nBody text:\n{body[:3000]}")
        
        # Check for any API calls made
        html = await page.evaluate("() => document.body?.innerHTML?.substring(0, 5000) || ''")
        print(f"\nHTML:\n{html[:3000]}")
        
        await browser.close()

asyncio.run(main())
