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
        await page.goto("https://www.spinneys.com/en-ae/search/?q=milk", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(5)
        
        # Dump the HTML of elements matching product selectors
        info = await page.evaluate("""() => {
            const results = [];
            
            // Try common product card patterns
            const selectors = [
                'article', '.product-card', '.product-item', '.product',
                '[class*="ProductCard"]', '[class*="productCard"]',
                '[class*="product-card"]', '[class*="product-item"]',
                '[data-testid*="product"]', '.plp-card', '.item-card',
            ];
            
            for (const sel of selectors) {
                const els = document.querySelectorAll(sel);
                if (els.length > 0 && els.length < 500) {
                    const samples = [];
                    for (let i = 0; i < Math.min(3, els.length); i++) {
                        samples.push({
                            tag: els[i].tagName,
                            className: els[i].className.toString().substring(0, 300),
                            outerHTML: els[i].outerHTML.substring(0, 1000),
                            innerText: els[i].innerText.substring(0, 500),
                        });
                    }
                    results.push({
                        selector: sel,
                        count: els.length,
                        samples: samples,
                    });
                }
            }
            
            // Also check the main content area
            const mainContent = document.querySelector('main, #main, .main, [role="main"]');
            let mainInfo = null;
            if (mainContent) {
                mainInfo = {
                    tag: mainContent.tagName,
                    className: mainContent.className.toString().substring(0, 200),
                    childCount: mainContent.children.length,
                };
            }
            
            return { results, mainInfo };
        }""")
        
        for item in info.get("results", []):
            print(f"\n=== Selector: {item['selector']} ({item['count']} matches) ===")
            for sample in item.get("samples", []):
                print(f"  Tag: {sample['tag']}")
                print(f"  Class: {sample['className'][:200]}")
                print(f"  Text: {sample['innerText'][:300]}")
                print()
        
        print(f"\nMain content: {info.get('mainInfo')}")
        
        await browser.close()

asyncio.run(main())
