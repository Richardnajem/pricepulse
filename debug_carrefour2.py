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
        
        # Capture API responses
        api_responses = []
        async def handle_response(response):
            try:
                url = response.url
                if response.status == 200 and "json" in response.headers.get("content-type", ""):
                    if any(kw in url.lower() for kw in ["search", "product", "catalog", "api", "graphql"]):
                        data = await response.json()
                        api_responses.append({"url": url, "data": data})
            except:
                pass
        
        page.on("response", handle_response)
        
        url = "https://www.carrefouruae.com/mafuae/en/search?query=milk"
        await page.goto(url, wait_until="networkidle", timeout=60000)
        await asyncio.sleep(5)
        
        # Get all class names
        class_info = await page.evaluate("""() => {
            const classCounts = {};
            const allElements = document.querySelectorAll('*');
            for (const el of allElements) {
                const cls = el.className.toString();
                if (cls && cls.length > 2 && cls.length < 500) {
                    classCounts[cls] = (classCounts[cls] || 0) + 1;
                }
            }
            const sorted = Object.entries(classCounts)
                .sort((a, b) => b[1] - a[1])
                .slice(0, 50);
            return sorted;
        }""")
        
        print("=== Top class names ===")
        for cls, count in class_info[:30]:
            print(f"  {count:4d}x  {cls[:150]}")
        
        # Find elements with price text
        price_info = await page.evaluate("""() => {
            const results = [];
            const allElements = document.querySelectorAll('*');
            for (const el of allElements) {
                const text = el.innerText || '';
                if (/AED|د\\.إ/i.test(text) && text.length < 200 && el.children.length < 5) {
                    results.push({
                        tag: el.tagName,
                        className: el.className.toString().substring(0, 200),
                        text: text.substring(0, 200),
                        parentClass: el.parentElement ? el.parentElement.className.toString().substring(0, 200) : '',
                        grandParentClass: el.parentElement?.parentElement ? el.parentElement.parentElement.className.toString().substring(0, 200) : '',
                    });
                }
            }
            return results.slice(0, 30);
        }""")
        
        print("\n=== Price elements ===")
        for item in price_info:
            print(f"  <{item['tag']}> class='{item['className'][:80]}' text='{item['text'][:80]}'")
            print(f"    parent: '{item['parentClass'][:80]}'")
        
        # Check API responses
        print(f"\n=== API Responses ({len(api_responses)}) ===")
        for resp in api_responses[:5]:
            print(f"  URL: {resp['url'][:150]}")
            data = resp['data']
            if isinstance(data, dict):
                print(f"  Keys: {list(data.keys())[:10]}")
                # Look for product data
                for key in ['products', 'items', 'results', 'data', 'hits']:
                    if key in data:
                        items = data[key]
                        if isinstance(items, list):
                            print(f"  {key}: {len(items)} items")
                            if items:
                                print(f"    Sample: {str(items[0])[:300]}")
        
        await browser.close()

asyncio.run(main())
