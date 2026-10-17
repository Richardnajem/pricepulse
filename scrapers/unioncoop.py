import asyncio
import re
from typing import List

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


class UnionCoopScraper(BaseScraper):
    def __init__(self):
        super().__init__("Union Coop", "https://www.unioncoop.ae")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products = []
        api_data = []

        async def handle_response(response):
            try:
                if response.status == 200 and "json" in response.headers.get("content-type", ""):
                    url = response.url
                    if any(kw in url for kw in ["search", "catalog", "product", "api"]):
                        try:
                            data = await response.json()
                            if data is not None:
                                api_data.append(data)
                        except Exception:
                            pass
            except Exception:
                pass

        page.on("response", handle_response)

        try:
            # Union Coop search URL
            search_url = f"{self.base_url}/search?q={query}"
            if not await self._safe_goto(page, search_url, timeout=40000):
                # Try alternate URL patterns
                alt_urls = [
                    f"{self.base_url}/catalogsearch/result/?q={query}",
                    f"{self.base_url}/en/search?q={query}",
                ]
                for alt in alt_urls:
                    if await self._safe_goto(page, alt, timeout=30000):
                        break
                else:
                    return products

            await self._human_delay(4000, 6000)
            await self._scroll_page(page, 3)
            await self._human_delay(2000, 3000)

            # 1. Try API data first
            for data in api_data:
                items = self._scan_for_products(data)
                for item in items:
                    key = f"{item['title'].lower()}|{item['price']}"
                    if any(f"{p.title.lower()}|{p.price_aed}" == key for p in products):
                        continue
                    offer = self._build_offer(item["price"], item.get("original"), badge=item.get("badge"))
                    products.append(
                        GroceryProduct(
                            platform=self.platform_name,
                            title=item["title"][:200],
                            price_aed=item["price"],
                            original_price_aed=item.get("original"),
                            url=item.get("url"),
                            image_url=item.get("image"),
                            offer=offer,
                            search_query=query,
                        )
                    )
                    if len(products) >= 15:
                        break
                if len(products) >= 15:
                    break

            # 2. DOM extraction
            if not products:
                self.logger.debug("Union Coop: Trying DOM extraction")
                raw_products = await page.evaluate(r"""() => {
                    const results = [];
                    const seen = new Set();

                    const cardSelectors = [
                        '.product-item', '.product-card', '[class*="product"]',
                        '.item', '[class*="item"]', '[data-product]',
                    ];
                    let cards = [];
                    for (const sel of cardSelectors) {
                        try {
                            const found = document.querySelectorAll(sel);
                            if (found.length > cards.length) cards = Array.from(found);
                        } catch(e) {}
                    }

                    for (const card of cards) {
                        try {
                            const text = (card.innerText || '').trim();
                            if (text.length < 5 || text.length > 600) continue;

                            // Title
                            let title = '';
                            const titleEl = card.querySelector(
                                '[class*="title"], [class*="name"], [class*="product-name"], h2, h3, h4, .product-item-link'
                            );
                            if (titleEl) title = titleEl.innerText.trim();
                            if (!title) {
                                const img = card.querySelector('img');
                                title = img ? (img.alt || '').trim() : '';
                            }
                            if (!title || title.length < 3) continue;

                            // Price
                            let price = 0;
                            let original = null;

                            const priceEl = card.querySelector('[class*="price"], .price');
                            if (priceEl) {
                                const m = priceEl.innerText.match(/(\d+\.\d{2})/);
                                if (m) price = parseFloat(m[1]);
                            }
                            if (!price) {
                                const m = text.match(/AED\s*(\d+\.\d{2})/);
                                if (m) price = parseFloat(m[1]);
                            }
                            if (!price) {
                                const m = text.match(/(\d+\.\d{2})/);
                                if (m) price = parseFloat(m[1]);
                            }
                            if (price <= 0 || price > 10000) continue;

                            // Original price
                            const oldPriceEl = card.querySelector('del, s, [class*="old"], [class*="was"], [class*="regular"]');
                            if (oldPriceEl) {
                                const om = oldPriceEl.innerText.match(/(\d+\.\d{2})/);
                                if (om && parseFloat(om[1]) > price) original = parseFloat(om[1]);
                            }

                            // Badge
                            let badge = '';
                            const bm = text.match(/(\d+%\s*OFF|SAVE\s*\d+%?|DEAL|SPECIAL)/i);
                            if (bm) badge = bm[1];

                            // URL
                            let url = '';
                            const linkEl = card.tagName === 'A' ? card : card.querySelector('a[href]');
                            if (linkEl) {
                                const h = linkEl.getAttribute('href') || '';
                                url = h.startsWith('http') ? h : 'https://www.unioncoop.ae' + h;
                            }

                            // Image
                            const imgEl = card.querySelector('img');
                            const imgUrl = imgEl ? (imgEl.src || imgEl.getAttribute('data-src') || '') : '';

                            const key = title.toLowerCase() + '|' + price;
                            if (seen.has(key)) continue;
                            seen.add(key);
                            results.push({
                                title: title.substring(0, 200),
                                price,
                                original,
                                badge,
                                url,
                                imgUrl,
                            });
                            if (results.length >= 15) break;
                        } catch (e) { continue; }
                    }
                    return results;
                }""")

                for item in raw_products:
                    offer = self._build_offer(item["price"], item.get("original"), badge=item.get("badge"))
                    products.append(
                        GroceryProduct(
                            platform=self.platform_name,
                            title=item["title"],
                            price_aed=item["price"],
                            original_price_aed=item.get("original"),
                            url=item.get("url"),
                            image_url=item.get("imgUrl"),
                            offer=offer,
                            search_query=query,
                        )
                    )

            self.logger.info(f"Extracted {len(products)} products from Union Coop")

        except Exception as e:
            self.logger.error(f"Error scraping Union Coop: {e}")
        finally:
            await page.close()

        return products

    def _scan_for_products(self, obj) -> list:
        """Recursively scan JSON for product-like dicts."""
        found = []
        if isinstance(obj, dict):
            name = obj.get("name") or obj.get("title") or obj.get("productName")
            if name and isinstance(name, str) and len(name) > 2:
                for key in ("price", "sellingPrice", "final_price", "special_price"):
                    val = obj.get(key)
                    if val is not None:
                        try:
                            price = float(val)
                        except Exception:
                            continue
                        if price > 0 and price < 10000:
                            orig = None
                            for ok in ("originalPrice", "regular_price", "was_price"):
                                ov = obj.get(ok)
                                if ov:
                                    try:
                                        orig = float(ov)
                                        if orig <= price:
                                            orig = None
                                    except Exception:
                                        pass
                            url = obj.get("url") or obj.get("product_url") or ""
                            if url and not url.startswith("http"):
                                url = f"https://www.unioncoop.ae{url}"
                            found.append({
                                "title": name[:200],
                                "price": price,
                                "original": orig,
                                "url": url,
                                "image": obj.get("image") or obj.get("image_url") or "",
                                "badge": obj.get("badge") or "",
                            })
                            break
            for v in obj.values():
                found.extend(self._scan_for_products(v))
        elif isinstance(obj, list):
            for v in obj:
                found.extend(self._scan_for_products(v))
        return found
