import asyncio
import re
from typing import List

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


class KibsonsScraper(BaseScraper):
    def __init__(self):
        super().__init__("Kibsons", "https://www.kibsons.com")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products = []
        api_data = []

        async def handle_response(response):
            try:
                ct = response.headers.get("content-type", "")
                if response.status == 200 and "json" in ct:
                    url = response.url
                    if any(kw in url for kw in ["search", "catalog", "product", "graphql", "api"]):
                        try:
                            data = await response.json()
                            if data is not None:
                                api_data.append({"url": url, "data": data})
                        except Exception:
                            pass
            except Exception:
                pass

        page.on("response", handle_response)

        try:
            # Kibsons is a React SPA — the search URL doesn't render results
            # directly. We go to the homepage and drive the search box.
            if not await self._safe_goto(page, f"{self.base_url}/en", timeout=40000):
                return products

            # Wait for the React SPA to hydrate and render the search box
            for _ in range(15):
                try:
                    box = await page.query_selector('input[type="text"]')
                    if box and await box.is_visible():
                        break
                except Exception:
                    pass
                await asyncio.sleep(1)

            await self._human_delay(1000, 2000)

            # Dismiss any popups / overlays
            try:
                for sel in ['[class*="close"]', '[aria-label="Close"]', 'button[class*="modal"]']:
                    el = await page.query_selector(sel)
                    if el and await el.is_visible():
                        await el.click(timeout=2000)
                        await self._human_delay(500, 1000)
                        break
            except Exception:
                pass

            # Find and use the search box
            box = None
            for sel in [
                'input[type="text"]',
                'input[type="search"]',
                'input[placeholder*="search" i]',
                'input[placeholder*="what" i]',
                'input[name="query"]',
                '#search',
                '[class*="search"] input',
            ]:
                try:
                    box = await page.query_selector(sel)
                    if box:
                        break
                except Exception:
                    pass

            if box:
                try:
                    await box.click()
                    await box.fill(query)
                    await self._human_delay(400, 800)
                    await box.press("Enter")
                    await self._human_delay(5000, 7000)
                except Exception as e:
                    self.logger.debug(f"Kibsons search box failed: {e}")
            else:
                self.logger.debug("Kibsons: search box not found")
                return products

            # Wait for search results to load — Kibsons redirects to
            # /en/search/<query> and renders a product grid.
            for _ in range(20):
                await asyncio.sleep(1)
                if "/search/" in page.url:
                    break
            # Wait for product images to appear
            for _ in range(15):
                n = await page.evaluate("() => document.querySelectorAll('img').length")
                if n >= 10:
                    break
                await asyncio.sleep(1)

            await self._scroll_page(page, 3)
            await self._human_delay(2000, 3000)

            # 1. Try API data first — Kibsons often returns GraphQL or REST product data
            for entry in api_data:
                data = entry.get("data", {})
                products_found = self._scan_api_for_products(data, query)
                for item in products_found:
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

            # 2. DOM extraction fallback — Kibsons renders product cards
            #    with an image, a title, and a price (often split into
            #    integer + decimal parts).
            if not products:
                self.logger.debug("Kibsons: Trying DOM extraction")
                raw_products = await page.evaluate(r"""() => {
                    const results = [];
                    const seen = new Set();

                    // Find all product-like containers.  Kibsons uses
                    // Tailwind classes, so we search for elements that
                    // contain both an image and a price.
                    const allEls = document.querySelectorAll('div, a, article, li');
                    const candidates = [];
                    for (const el of allEls) {
                        const text = (el.innerText || '').trim();
                        if (text.length < 10 || text.length > 800) continue;
                        const imgs = el.querySelectorAll('img');
                        if (imgs.length === 0) continue;
                        // Must have a price pattern
                        if (!/\d+\.\d{2}/.test(text)) continue;
                        // Prefer smaller containers (product cards, not page wrappers)
                        if (el.querySelectorAll('div').length > 30) continue;
                        candidates.push(el);
                    }

                    for (const card of candidates) {
                        try {
                            const text = (card.innerText || '').trim();

                            // Title — from img alt or text content
                            let title = '';
                            const img = card.querySelector('img[alt]');
                            if (img) title = (img.alt || '').trim();
                            if (!title || title.length < 3) {
                                // Try text nodes
                                const lines = text.split('\n').map(l => l.trim()).filter(l =>
                                    l.length > 3 && !/^AED$/.test(l) && !/^\d+$/.test(l) &&
                                    !/\d+\.\d{2}/.test(l) && !/^(ADD|BUY|cart)$/i.test(l)
                                );
                                title = lines[0] || '';
                            }
                            if (!title || title.length < 3) continue;
                            if (/^(home|shop|search|cart|account|login|menu)$/i.test(title)) continue;

                            // Price
                            let price = 0;
                            let original = null;
                            const nums = text.match(/(\d+\.\d{2})/g) || [];
                            if (nums.length > 0) price = parseFloat(nums[0]);
                            if (price <= 0 || price > 10000) continue;

                            // Original price — second number if larger
                            if (nums.length > 1) {
                                const v = parseFloat(nums[1]);
                                if (v > price && v < price * 5) original = v;
                            }

                            // Badge
                            let badge = '';
                            const bm = text.match(/(\d+%\s*OFF|SAVE|DEAL)/i);
                            if (bm) badge = bm[0];

                            // URL
                            let url = '';
                            const link = card.tagName === 'A' ? card : card.querySelector('a[href]');
                            if (link) {
                                const h = link.getAttribute('href') || '';
                                url = h.startsWith('http') ? h : 'https://www.kibsons.com' + h;
                            }

                            // Image
                            const imgUrl = img ? (img.src || img.getAttribute('data-src') || '') : '';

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

            self.logger.info(f"Extracted {len(products)} products from Kibsons")

        except Exception as e:
            self.logger.error(f"Error scraping Kibsons: {e}")
        finally:
            await page.close()

        return products

    def _scan_api_for_products(self, obj, query: str) -> list:
        """Recursively scan JSON for product-like dicts.

        Handles multiple API formats including Kibsons' custom schema
        (stockDesc / stockRate) and generic e-commerce keys.
        """
        found = []
        if isinstance(obj, dict):
            # Kibsons uses stockDesc for product name and stockRate for price
            name = (
                obj.get("name") or obj.get("title") or obj.get("productName")
                or obj.get("item_name") or obj.get("stockDesc")
            )
            if name and isinstance(name, str) and len(name) > 2:
                for key in (
                    "price", "sellingPrice", "unitPrice", "salePrice",
                    "current_price", "stockRate", "stockPromotionRate",
                ):
                    val = obj.get(key)
                    if val is not None:
                        try:
                            price = float(val)
                        except Exception:
                            continue
                        if price > 0 and price < 10000:
                            orig = None
                            for ok in (
                                "originalPrice", "was_price", "markedPrice",
                                "listPrice", "stockRate",
                            ):
                                if ok == key:
                                    continue  # don't use the same field
                                ov = obj.get(ok)
                                if ov:
                                    try:
                                        orig = float(ov)
                                        if orig <= price:
                                            orig = None
                                    except Exception:
                                        pass
                            url = obj.get("url") or obj.get("productUrl") or obj.get("slug") or ""
                            if url and not url.startswith("http"):
                                url = f"https://www.kibsons.com{url}"
                            badge = ""
                            pct = obj.get("stockPromotionPercentage")
                            if pct:
                                try:
                                    badge = f"{int(float(pct))}% OFF"
                                except Exception:
                                    badge = str(pct)
                            for bk in ("badge", "offerText", "promotion"):
                                bv = obj.get(bk)
                                if bv:
                                    badge = str(bv)
                                    break
                            found.append({
                                "title": name[:200],
                                "price": price,
                                "original": orig,
                                "url": url,
                                "image": obj.get("imageUrl") or obj.get("image") or obj.get("image_url") or obj.get("stockImgLink") or "",
                                "badge": badge,
                            })
                            break
            for v in obj.values():
                found.extend(self._scan_api_for_products(v, query))
        elif isinstance(obj, list):
            for v in obj:
                found.extend(self._scan_api_for_products(v, query))
        return found
