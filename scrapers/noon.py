from typing import List, Optional

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


class NoonScraper(BaseScraper):
    def __init__(self):
        super().__init__("Noon Groceries", "https://www.noon.com/uae-en")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products = []
        search_responses = []

        # Noon is an SPA: after submitting a search, its catalog API returns
        # product "hits". We capture those JSON responses for reliable parsing.
        async def handle_response(response):
            try:
                if response.status == 200 and "json" in response.headers.get("content-type", ""):
                    url = response.url
                    if "mp-customer-catalog-api" in url and "/search" in url:
                        data = await response.json()
                        if isinstance(data, dict) and data.get("hits"):
                            search_responses.append(data)
            except Exception:
                pass

        page.on("response", handle_response)

        try:
            # 1. Land on the homepage, then drive the real search box so the
            #    SPA fires its search API (direct URL loads don't trigger it).
            if not await self._safe_goto(page, f"{self.base_url}/", timeout=40000):
                return products

            await self._human_delay(2000, 3500)

            box = None
            for sel in [
                'input[placeholder*="looking" i]',
                'input[type="search"]',
                'input[placeholder*="search" i]',
            ]:
                try:
                    box = await page.query_selector(sel)
                    if box:
                        break
                except Exception:
                    continue

            if box:
                try:
                    await box.click()
                    await box.fill(query)
                    await self._human_delay(400, 900)
                    await box.press("Enter")
                    await self._human_delay(4500, 7000)
                except Exception as e:
                    self.logger.debug(f"Noon search box interaction failed: {e}")
                    await self._safe_goto(page, f"{self.base_url}/search/?q={query}", timeout=40000)
                    await self._human_delay(4000, 6000)
            else:
                self.logger.debug("Noon search box not found - using direct search URL")
                await self._safe_goto(page, f"{self.base_url}/search/?q={query}", timeout=40000)
                await self._human_delay(4000, 6000)

            # Scroll to trigger any remaining lazy loads
            await self._scroll_page(page, 2)
            await self._human_delay(1000, 2000)

            # 2. Parse the captured search API responses
            for data in search_responses:
                for hit in data.get("hits", []):
                    try:
                        title = hit.get("name", "")
                        if not title:
                            continue

                        price = float(hit.get("price", 0) or 0)
                        sale_raw = hit.get("sale_price")
                        sale = float(sale_raw) if sale_raw else None

                        current = sale if sale and sale > 0 else price
                        if current <= 0:
                            continue

                        # Noon: "price" is the reference/full price, "sale_price" the discounted one
                        original = None
                        if sale and 0 < sale < price:
                            original = price

                        slug = hit.get("url", "")
                        product_url = None
                        if slug:
                            product_url = slug if slug.startswith("http") else f"https://www.noon.com/{slug}"

                        # Badges arrive in "nudges" (e.g. "-30%")
                        badge = ""
                        for n in (hit.get("nudges") or []):
                            t = n.get("text")
                            if t:
                                badge = t
                                break

                        offer = self._build_offer(current, original, badge)
                        products.append(
                            GroceryProduct(
                                platform=self.platform_name,
                                title=title[:200],
                                price_aed=current,
                                original_price_aed=original,
                                url=product_url,
                                image_url=hit.get("image_url"),
                                product_id=str(hit.get("sku", "")),
                                offer=offer,
                                rating=self._to_rating(hit.get("product_rating")),
                                search_query=query,
                            )
                        )
                        if len(products) >= 15:
                            break
                    except Exception:
                        continue
                if len(products) >= 15:
                    break

            # 3. Fallback: extract product cards from the DOM
            if not products:
                raw_products = await page.evaluate(r"""() => {
                    const results = [];
                    const seen = new Set();
                    const links = document.querySelectorAll('a[class*="productBox"], a[href*="/uae-en/"]');
                    for (const link of links) {
                        const href = link.getAttribute('href');
                        if (!href) continue;
                        const txt = link.textContent || '';
                        const img = link.querySelector('img');
                        let title = img ? (img.alt || '').trim() : '';
                        if (!title) {
                            const m = txt.match(/([A-Z][A-Za-z0-9 ,&\-]{10,})/);
                            title = m ? m[1].trim() : '';
                        }
                        const prices = txt.match(/(\d+\.\d{1,2})/g);
                        if (!title || !prices) continue;
                        const key = title.toLowerCase();
                        if (seen.has(key)) continue;
                        seen.add(key);
                        results.push({
                            title: title.substring(0, 150),
                            price: parseFloat(prices[prices.length - 1]),
                            url: href.startsWith('http') ? href : 'https://www.noon.com' + href
                        });
                        if (results.length >= 10) break;
                    }
                    return results;
                }""")
                for item in raw_products:
                    if item["price"] <= 0:
                        continue
                    offer = self._build_offer(item["price"])
                    products.append(
                        GroceryProduct(
                            platform=self.platform_name,
                            title=item["title"],
                            price_aed=item["price"],
                            url=item.get("url"),
                            offer=offer,
                            search_query=query,
                        )
                    )

            self.logger.info(f"Extracted {len(products)} products from Noon")

        except Exception as e:
            self.logger.error(f"Error scraping Noon: {e}")
        finally:
            await page.close()

        return products

    def _to_rating(self, value) -> Optional[float]:
        try:
            if value is None:
                return None
            if isinstance(value, dict):
                value = value.get("value") or value.get("rating")
            return round(float(value), 1)
        except Exception:
            return None
