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
                if response.status == 200:
                    ct = response.headers.get("content-type", "")
                    if "json" in ct or "javascript" in ct:
                        try:
                            data = await response.json()
                            api_responses.append({"url": url, "data": data})
                        except:
                            pass
            except:
                pass
        
        page.on("response", handle_response)
        
        await page.goto("https://elgrocer.com/#/search?q=milk", wait_until="networkidle", timeout=60000)
        await asyncio.sleep(10)
        
        print(f"Total API responses: {len(api_responses)}")
        for resp in api_responses:
            url = resp['url']
            data = resp['data']
            if isinstance(data, dict):
                keys = list(data.keys())[:10]
                # Skip firebase config
                if any(k in url for k in ['firebase', 'config', 'analytics', 'gtag']):
                    continue
                print(f"\n  URL: {url[:150]}")
                print(f"  Keys: {keys}")
                
                # Check for product-like data
                for key in keys:
                    val = data[key]
                    if isinstance(val, list) and len(val) > 0:
                        print(f"  {key}: list of {len(val)} items")
                        if isinstance(val[0], dict):
                            print(f"    Item keys: {list(val[0].keys())[:15]}")
                    elif isinstance(val, dict):
                        sub_keys = list(val.keys())[:10]
                        print(f"  {key}: dict with keys {sub_keys}")
        
        await browser.close()

asyncio.run(main())
