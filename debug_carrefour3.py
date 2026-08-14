import asyncio
import json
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
        
        api_responses = []
        async def handle_response(response):
            try:
                url = response.url
                if response.status == 200 and "json" in response.headers.get("content-type", ""):
                    if any(kw in url.lower() for kw in ["search", "ssp"]):
                        data = await response.json()
                        api_responses.append({"url": url, "data": data})
            except:
                pass
        
        page.on("response", handle_response)
        
        url = "https://www.carrefouruae.com/mafuae/en/search?query=milk"
        await page.goto(url, wait_until="networkidle", timeout=60000)
        await asyncio.sleep(5)
        
        # Print the API response data
        for resp in api_responses:
            print(f"\n{'='*80}")
            print(f"API URL: {resp['url'][:200]}")
            print(f"{'='*80}")
            data = resp['data']
            # Pretty print the data structure
            print(json.dumps(data, indent=2, default=str)[:5000])
        
        await browser.close()

asyncio.run(main())
