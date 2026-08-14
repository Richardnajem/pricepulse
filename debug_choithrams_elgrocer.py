import asyncio
from playwright.async_api import async_playwright

async def debug_choithrams():
    print("\n" + "="*60)
    print("CHOITHRAMS - https://www.choithrams.com/en/search?q=milk")
    print("="*60)
    
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="en-AE",
            ignore_https_errors=True,
        )
        page = await context.new_page()
        
        await page.goto("https://www.choithrams.com/en/search?q=milk", wait_until="networkidle", timeout=60000)
        await asyncio.sleep(5)
        
        # Get class info
        class_info = await page.evaluate("""() => {
            const classCounts = {};
            const allElements = document.querySelectorAll('*');
            for (const el of allElements) {
                const cls = el.className.toString();
                if (cls && cls.length > 2 && cls.length < 500) {
                    classCounts[cls] = (classCounts[cls] || 0) + 1;
                }
            }
            return Object.entries(classCounts)
                .sort((a, b) => b[1] - a[1])
                .slice(0, 40);
        }""")
        
        print("\nTop class names:")
        for cls, count in class_info[:25]:
            print(f"  {count:4d}x  {cls[:120]}")
        
        # Price elements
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
                    });
                }
            }
            return results.slice(0, 20);
        }""")
        
        print("\nPrice elements:")
        for item in price_info:
            print(f"  <{item['tag']}> class='{item['className'][:80]}' text='{item['text'][:80]}'")
        
        await browser.close()

async def debug_elgrocer():
    print("\n" + "="*60)
    print("EL GROCER - https://elgrocer.com/#/search?q=milk")
    print("="*60)
    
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
                    if any(kw in url.lower() for kw in ["search", "product", "catalog", "graphql", "api"]):
                        data = await response.json()
                        api_responses.append({"url": url, "data": data})
            except:
                pass
        
        page.on("response", handle_response)
        
        await page.goto("https://elgrocer.com/#/search?q=milk", wait_until="networkidle", timeout=60000)
        await asyncio.sleep(8)
        
        # Class info
        class_info = await page.evaluate("""() => {
            const classCounts = {};
            const allElements = document.querySelectorAll('*');
            for (const el of allElements) {
                const cls = el.className.toString();
                if (cls && cls.length > 2 && cls.length < 500) {
                    classCounts[cls] = (classCounts[cls] || 0) + 1;
                }
            }
            return Object.entries(classCounts)
                .sort((a, b) => b[1] - a[1])
                .slice(0, 40);
        }""")
        
        print("\nTop class names:")
        for cls, count in class_info[:25]:
            print(f"  {count:4d}x  {cls[:120]}")
        
        # Price elements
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
                    });
                }
            }
            return results.slice(0, 20);
        }""")
        
        print("\nPrice elements:")
        for item in price_info:
            print(f"  <{item['tag']}> class='{item['className'][:80]}' text='{item['text'][:80]}'")
        
        # API responses
        print(f"\nAPI Responses ({len(api_responses)}):")
        for resp in api_responses[:5]:
            print(f"  URL: {resp['url'][:150]}")
            data = resp['data']
            if isinstance(data, dict):
                print(f"  Keys: {list(data.keys())[:10]}")
        
        body = await page.evaluate("() => document.body?.innerText?.substring(0, 3000) || ''")
        print(f"\nBody text:\n{body[:2000]}")
        
        await browser.close()

async def main():
    await debug_choithrams()
    await debug_elgrocer()

asyncio.run(main())
