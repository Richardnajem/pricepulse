from typing import List

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


class SmilesScraper(BaseScraper):
    """Smiles Grocery (smiles.ae) — attempt live scraping with multiple fallback methods.

    The site previously redirected to a 404 page. We attempt:
      1. Direct search URL
      2. Homepage + search interaction  
      3. API response interception
    Returns empty list on failure so the engine continues with other platforms.
    """

    def __init__(self):
        super().__init__("Smiles Grocery", "https://smiles.ae")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products = []
        api_data = []

        async def handle_response(response):
            try:
                if response.status == 200 and "json" in response.headers.get("content-type", ""):
                    data = await response.json()
                    api_data.append(data)
            except Exception:
                pass

        page.on("response", handle_response)

        try:
            # Method 1: Direct search URL (various URL patterns)
            self.logger.info(f"Trying Smiles search URL for '{query}'")
            for search_url in [
                f"{self.base_url}/grocery/search?q={query}",
                f"{self.base_url}/en/search?q={query}",
                f"{self.base_url}/search?q={query}",
            ]:
                loaded = await self._safe_goto(page, search_url, timeout=12000)
                if loaded:
                    body = await page.evaluate("() => document.body?.innerText?.substring(0, 300) || ''")
                    if "404" not in body and "not found" not in body.lower():
                        await self._human_delay(2000, 3000)
                        products = await self._extract_products(page, query)
                        if products:
                            break

            # Method 2: Homepage + search box
            if not products:
                self.logger.info("Smiles methods 1 failed, trying homepage search box")
                loaded = await self._safe_goto(page, self.base_url, timeout=12000)
                if loaded:
                    body = await page.evaluate("() => document.body?.innerText?.substring(0, 300) || ''")
                    if "404" not in body:
                        await self._human_delay(2000, 3000)
                        box = await page.query_selector(
                            'input[type="search"], input[placeholder*="search" i]'
                        )
                        if box:
                            try:
                                await box.click()
                                await box.fill(query)
                                await self._human_delay(500, 800)
                                await box.press("Enter")
                                await self._human_delay(3000, 5000)
                                products = await self._extract_products(page, query)
                            except Exception as e:
                                self.logger.debug(f"Smiles search box failed: {e}")

            # Method 3: Scan API data
            if not products and api_data:
                products = self._scan_api(api_data, query)

            if not products:
                self.logger.warning("Smiles: All methods returned 0 products — site may be offline")

        except Exception as e:
            self.logger.error(f"Error scraping Smiles: {e}")
        finally:
            await page.close()

        return products

    async def _extract_products(self, page, query: str) -> List[GroceryProduct]:
        raw = await page.evaluate(r"""() => {
            const results = [];
            const seen = new Set();
            const cards = document.querySelectorAll(
                '[class*="product"], [class*="item"], [class*="card"], [data-testid*="product"]'
            );
            for (const card of cards) {
                try {
                    const titleEl = card.querySelector('[class*="title"], [class*="name"], h2, h3, h4, a');
                    let title = titleEl ? titleEl.innerText.trim() : '';
                    if (!title) { const img = card.querySelector('img'); title = img ? (img.alt || '').trim() : ''; }
                    if (!title || title.length < 3) continue;
                    const priceEl = card.querySelector('[class*="price"], [class*="Price"]');
                    const priceText = priceEl ? priceEl.innerText.trim() : '';
                    const m = priceText.match(/(\d+\.?\d*)/);
                    const price = m ? parseFloat(m[1]) : 0;
                    if (price <= 0 || price > 10000) continue;
                    const link = card.querySelector('a[href]');
                    let productUrl = '';
                    if (link) {
                        const h = link.getAttribute('href') || '';
                        productUrl = h.startsWith('http') ? h : 'https://smiles.ae' + h;
                    }
                    const key = title.toLowerCase() + '|' + price;
                    if (seen.has(key)) continue;
                    seen.add(key);
                    results.push({ title: title.substring(0, 200), price, url: productUrl });
                    if (results.length >= 10) break;
                } catch (e) { continue; }
            }
            return results;
        }""")
        products = []
        for item in raw:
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
        self.logger.info(f"Extracted {len(products)} products from Smiles")
        return products

    def _scan_api(self, api_data: list, query: str) -> List[GroceryProduct]:
        products = []
        q_lower = query.lower()
        for data in api_data:
            if not isinstance(data, dict):
                continue
            for item in (data.get("products") or data.get("items") or data.get("results") or []):
                if not isinstance(item, dict):
                    continue
                title = item.get("name") or item.get("title") or ""
                if not title:
                    continue
                price = 0
                for key in ("price", "sellingPrice", "salePrice"):
                    val = item.get(key)
                    if val is not None:
                        try:
                            price = float(val)
                            break
                        except Exception:
                            continue
                if price <= 0 or price > 10000:
                    continue
                if q_lower not in title.lower():
                    continue
                offer = self._build_offer(price)
                products.append(
                    GroceryProduct(
                        platform=self.platform_name,
                        title=title[:200],
                        price_aed=price,
                        url=item.get("url"),
                        offer=offer,
                        search_query=query,
                    )
                )
                if len(products) >= 10:
                    break
        return products
