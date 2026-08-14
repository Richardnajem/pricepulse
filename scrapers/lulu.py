import asyncio
from typing import List

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


class LuluScraper(BaseScraper):
    def __init__(self):
        super().__init__("Lulu Hypermarket", "https://gcc.luluhypermarket.com")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products = []

        try:
            # Lulu's search now lives on the "list" page of the GCC site
            url = f"{self.base_url}/en-ae/list/?search_text={query}"
            try:
                loaded = await asyncio.wait_for(self._safe_goto(page, url, timeout=40000), timeout=45)
            except asyncio.TimeoutError:
                self.logger.warning("Lulu navigation timed out")
                loaded = False
            if not loaded:
                return products

            await self._human_delay(4000, 6000)

            # Scroll to trigger lazy loading of the product grid
            for _ in range(4):
                try:
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                except Exception:
                    pass
                await asyncio.sleep(1.2)
            await self._human_delay(1500, 2500)

            # Check for anti-bot pages
            body_text = await page.evaluate("() => document.body?.innerText?.substring(0, 600) || ''")
            if "attention required" in body_text.lower() or "captcha" in body_text.lower():
                self.logger.warning("Lulu blocked by anti-bot protection")
                return products

            # Extract structured product cards from the DOM
            raw_products = await page.evaluate(r"""() => {
                const out = [];
                const seen = new Set();
                const anchors = document.querySelectorAll('a[href*="/p/"]');
                for (const a of anchors) {
                    const card = a.closest('div[class*="rounded-v2-xs"]')
                        || a.parentElement?.parentElement?.parentElement;
                    if (!card) continue;
                    const txt = (card.innerText || '').trim();
                    const img = a.querySelector('img');
                    let title = '';
                    if (img) title = (img.alt || '').replace(/\s*hover image$/i, '').trim();
                    if (!title) title = (a.getAttribute('aria-label') || '').trim();
                    if (!title || title.length < 2) continue;

                    // Price nodes are leaf elements whose text is exactly a decimal
                    const priceNodes = [];
                    for (const el of card.querySelectorAll('span, div, p')) {
                        const t = (el.innerText || '').trim();
                        if (/^\d+\.\d{2}$/.test(t)) priceNodes.push(t);
                    }
                    if (!priceNodes.length) continue;
                    const price = parseFloat(priceNodes[0]);
                    const orig = priceNodes.length > 1 ? parseFloat(priceNodes[1]) : null;
                    if (!(price > 0) || price > 10000) continue;

                    const href = a.getAttribute('href') || '';
                    const url = href.startsWith('http') ? href : 'https://gcc.luluhypermarket.com' + href;

                    let badge = '';
                    const bm = txt.match(/(\d+%\s*OFF)|(SAVE\s*\d+%?)|(FLASH\s*SALE)|(MEGA\s*DEAL)/i);
                    if (bm) badge = bm[0];

                    const key = (title.toLowerCase() + '|' + price);
                    if (seen.has(key)) continue;
                    seen.add(key);

                    out.push({
                        title: title.substring(0, 200),
                        price: price,
                        orig: orig,
                        badge: badge,
                        url: url,
                        image: img ? img.src : ''
                    });
                    if (out.length >= 15) break;
                }
                return out;
            }""")

            for item in raw_products:
                offer = self._build_offer(item["price"], item.get("orig"), item.get("badge"))
                products.append(
                    GroceryProduct(
                        platform=self.platform_name,
                        title=item["title"],
                        price_aed=item["price"],
                        original_price_aed=item.get("orig"),
                        url=item.get("url"),
                        image_url=item.get("image"),
                        offer=offer,
                        search_query=query,
                    )
                )

            self.logger.info(f"Extracted {len(products)} products from Lulu")

        except Exception as e:
            self.logger.error(f"Error scraping Lulu: {e}")
        finally:
            await page.close()

        return products
