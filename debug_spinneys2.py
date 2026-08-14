import asyncio
from playwright.async_api import async_playwright

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="en-AE",
        )
        page = await context.new_page()
        await page.goto("https://www.spinneys.com/en-ae/search/?q=milk", wait_until="networkidle", timeout=60000)
        await asyncio.sleep(3)
        
        # Scroll to trigger lazy loading
        for _ in range(3):
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(1)
        
        # Get all unique class names that appear more than 5 times
        class_info = await page.evaluate("""() => {
            const classCounts = {};
            const allElements = document.querySelectorAll('*');
            for (const el of allElements) {
                const cls = el.className.toString();
                if (cls && cls.length > 2 && cls.length < 500) {
                    classCounts[cls] = (classCounts[cls] || 0) + 1;
                }
            }
            
            // Sort by count, take top 50
            const sorted = Object.entries(classCounts)
                .sort((a, b) => b[1] - a[1])
                .slice(0, 50);
            
            return sorted;
        }""")
        
        print("=== Top 50 most frequent class names ===")
        for cls, count in class_info:
            print(f"  {count:4d}x  {cls[:150]}")
        
        # Now look for elements with price-like text
        print("\n\n=== Elements containing price text (AED) ===")
        price_elements = await page.evaluate("""() => {
            const results = [];
            const allElements = document.querySelectorAll('*');
            for (const el of allElements) {
                if (el.children.length === 0 || el.children.length < 3) {
                    const text = el.innerText || '';
                    if (/AED|د\\.إ/i.test(text) && text.length < 100) {
                        results.push({
                            tag: el.tagName,
                            className: el.className.toString().substring(0, 200),
                            text: text.substring(0, 100),
                            parentClass: el.parentElement ? el.parentElement.className.toString().substring(0, 200) : '',
                        });
                    }
                }
            }
            return results.slice(0, 30);
        }""")
        
        for item in price_elements:
            print(f"  <{item['tag']}> class='{item['className'][:100]}' text='{item['text']}'")
            print(f"    parent: '{item['parentClass'][:100]}'")
        
        # Get body text for context
        body = await page.evaluate("() => document.body?.innerText?.substring(0, 8000) || ''")
        print("\n\n=== Body text (first 5000) ===")
        print(body[:5000])
        
        await browser.close()

asyncio.run(main())
