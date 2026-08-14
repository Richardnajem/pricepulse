import asyncio
import json
from playwright.async_api import async_playwright

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="en-AE",
            ignore_https_errors=True,
        )
        page = await context.new_page()
        
        api_data = []
        
        async def handle_response(response):
            try:
                url = response.url
                if response.status == 200 and "json" in response.headers.get("content-type", ""):
                    if any(kw in url for kw in ["search", "ssp", "carousel", "catalog"]):
                        data = await response.json()
                        api_data.append({"url": url, "data": data})
                        print(f"  Captured API: {url[:120]}")
            except Exception as e:
                pass
        
        page.on("response", handle_response)
        
        url = "https://www.carrefouruae.com/mafuae/en/search?query=milk"
        print(f"Navigating to: {url}")
        resp = await page.goto(url, wait_until="networkidle", timeout=60000)
        print(f"Status: {resp.status if resp else 'N/A'}")
        await asyncio.sleep(5)
        
        print(f"\nCaptured {len(api_data)} API responses")
        
        for i, item in enumerate(api_data):
            print(f"\n{'='*80}")
            print(f"API #{i}: {item['url'][:150]}")
            print(f"{'='*80}")
            data = item['data']
            
            # Print the full structure
            print(json.dumps(data, indent=2, default=str)[:8000])
        
        await browser.close()

asyncio.run(main())
