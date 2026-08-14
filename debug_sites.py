import asyncio
import json
from playwright.async_api import async_playwright

SITES = {
    "lulu": "https://www.luluhypermarket.com/en-ae/search/?text=milk",
    "carrefour": "https://www.carrefouruae.com/mkt/search?query=milk",
    "elgrocer": "https://www.elgrocer.com/search?q=milk",
    "talabat": "https://www.talabat.com/uae/search?q=milk",
    "choithrams": "https://www.choithrams.com/catalogsearch/result/?q=milk",
    "spinneys": "https://www.spinneys.com/en-ae/search?q=milk",
    "smiles": "https://smiles.ae/uae-en/search?q=milk",
    "viva": "https://www.viva.ae/search?q=milk",
}

async def debug_site(name, url):
    print(f"\n{'='*80}")
    print(f"DEBUGGING: {name} -> {url}")
    print(f"{'='*80}")
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled"],
        )
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="en-AE",
            timezone_id="Asia/Dubai",
            ignore_https_errors=True,
        )
        page = await context.new_page()
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            print(f"  Status: {resp.status if resp else 'N/A'}")
            await asyncio.sleep(5)
            
            # Get title
            title = await page.title()
            print(f"  Title: {title}")
            
            # Current URL (may have redirected)
            final_url = page.url
            print(f"  Final URL: {final_url}")
            
            # Dump some HTML structure - find all elements with class containing "product"
            product_info = await page.evaluate("""() => {
                const results = [];
                // Look for elements with product-like classes
                const selectors = [
                    '[class*="product"]',
                    '[class*="Product"]',
                    '[class*="item"]',
                    '[class*="card"]',
                    '[data-testid*="product"]',
                    '[data-testid*="item"]',
                ];
                
                const found = {};
                for (const sel of selectors) {
                    const els = document.querySelectorAll(sel);
                    if (els.length > 0) {
                        found[sel] = els.length;
                        if (els.length <= 5) {
                            for (const el of els) {
                                results.push({
                                    selector: sel,
                                    tag: el.tagName,
                                    className: el.className.toString().substring(0, 200),
                                    innerText: el.innerText.substring(0, 300),
                                    childCount: el.children.length,
                                });
                            }
                        }
                    }
                }
                return { found, results };
            }""")
            
            print(f"\n  Element counts:")
            for sel, count in product_info.get("found", {}).items():
                print(f"    {sel}: {count}")
            
            print(f"\n  Sample elements (first 5):")
            for item in product_info.get("results", [])[:5]:
                print(f"    [{item['selector']}] <{item['tag']}> class='{item['className'][:100]}'")
                print(f"      text: {item['innerText'][:200]}")
            
            # Also dump first 5000 chars of body text
            body_text = await page.evaluate("() => document.body?.innerText?.substring(0, 5000) || 'EMPTY'")
            print(f"\n  Body text (first 2000 chars):")
            print(f"  {body_text[:2000]}")
            
        except Exception as e:
            print(f"  ERROR: {e}")
        finally:
            await browser.close()

async def main():
    for name, url in SITES.items():
        await debug_site(name, url)

asyncio.run(main())
