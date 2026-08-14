from typing import List

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


class CarrefourScraper(BaseScraper):
    def __init__(self):
        super().__init__("Carrefour UAE", "https://www.carrefouruae.com")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products = []

        # Capture product-bearing API responses (Carrefour serves results via
        # mafrp/api/v1/search/... JSON endpoints).
        api_data = []

        async def handle_response(response):
            try:
                ct = response.headers.get("content-type", "")
                if response.status == 200 and "json" in ct:
                    if any(kw in response.url for kw in ["search", "ssp", "catalog", "mafrp"]):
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
            # Carrefour is a SPA: drive its search box so the results API fires.
            if not await self._safe_goto(page, f"{self.base_url}/mafuae/en", timeout=40000):
                return products

            await self._human_delay(3000, 4500)

            box = None
            for sel in [
                'input[type="search"]',
                'input[placeholder*="search" i]',
                'input[placeholder*="product" i]',
                '[class*="search"] input',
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
                    await self._human_delay(500, 1000)
                    await box.press("Enter")
                    await self._human_delay(4500, 7000)
                except Exception as e:
                    self.logger.debug(f"Carrefour search box interaction failed: {e}")
                    await self._safe_goto(page, f"{self.base_url}/mafuae/en/search?query={query}", timeout=40000)
                    await self._human_delay(4000, 6000)
            else:
                await self._safe_goto(page, f"{self.base_url}/mafuae/en/search?query={query}", timeout=40000)
                await self._human_delay(4000, 6000)

            # Wait for product content to load
            try:
                await page.wait_for_selector(
                    '[class*="product"], [data-testid*="product"], [class*="price"]',
                    timeout=10000,
                )
            except Exception:
                self.logger.debug("Carrefour: timed out waiting for product elements")

            await self._scroll_page(page, 2)

            # 1. Parse the standard sections -> productListingComponent structure.
            #    Only sections whose title relates to the query hold the actual
            #    search results (e.g. title "Milk"); the rest are generic carousels.
            q_lower = query.lower()

            def _section_is_relevant(cd: dict) -> bool:
                title = (cd.get("title") or "").lower()
                if not title:
                    return False
                return q_lower in title or title in q_lower or "search results" in title

            for data in api_data:
                try:
                    sections = data.get("data", {}).get("sections", [])
                    if not isinstance(sections, list):
                        continue
                    for section in sections:
                        component = section.get("componentDTO", {})
                        if not isinstance(component, dict):
                            continue
                        if not _section_is_relevant(component):
                            continue
                        product_listing = component.get("productListingComponent", [])
                        if not isinstance(product_listing, list):
                            continue
                        for item in product_listing:
                            try:
                                if not isinstance(item, dict):
                                    continue
                                item_component = item.get("componentDTO", {})
                                if not isinstance(item_component, dict):
                                    continue
                                attrs = item_component.get("additionalAttributes", {})
                                if not isinstance(attrs, dict):
                                    continue
                                title = attrs.get("productName", "")
                                if not title:
                                    continue
                                selling_price = float(attrs.get("sellingPrice", 0) or 0)
                                marked_price = float(attrs.get("markedPrice", 0) or 0)
                                if selling_price <= 0:
                                    continue

                                product_url = attrs.get("productUrl", "")
                                if product_url and not product_url.startswith("http"):
                                    product_url = f"{self.base_url}{product_url}"

                                original_price = marked_price if marked_price > selling_price else None

                                # Deduplicate
                                key = f"{title.lower()}|{selling_price}"
                                if any(f"{p.title.lower()}|{p.price_aed}" == key for p in products):
                                    continue

                                offer = self._build_offer(selling_price, original_price)
                                products.append(
                                    GroceryProduct(
                                        platform=self.platform_name,
                                        title=title,
                                        price_aed=selling_price,
                                        original_price_aed=original_price,
                                        url=product_url,
                                        image_url=attrs.get("imageUrl", ""),
                                        product_id=str(attrs.get("productId", attrs.get("sku", ""))),
                                        offer=offer,
                                        search_query=query,
                                    )
                                )
                                if len(products) >= 15:
                                    break
                            except Exception:
                                continue
                        if len(products) >= 15:
                            break
                except Exception:
                    continue
                if len(products) >= 15:
                    break

            # 2. Generic fallback: recursively find {productName, sellingPrice} dicts
            if not products:
                def scan(obj):
                    found = []
                    if isinstance(obj, dict):
                        if obj.get("productName") and obj.get("sellingPrice"):
                            found.append(obj)
                        for v in obj.values():
                            found.extend(scan(v))
                    elif isinstance(obj, list):
                        for v in obj:
                            found.extend(scan(v))
                    return found

                for data in api_data:
                    for attrs in scan(data):
                        try:
                            title = attrs.get("productName", "")
                            if not title or q_lower not in title.lower():
                                continue
                            selling_price = float(attrs.get("sellingPrice", 0) or 0)
                            marked_price = float(attrs.get("markedPrice", 0) or 0)
                            if not title or selling_price <= 0:
                                continue
                            key = f"{title.lower()}|{selling_price}"
                            if any(f"{p.title.lower()}|{p.price_aed}" == key for p in products):
                                continue
                            product_url = attrs.get("productUrl", "")
                            if product_url and not product_url.startswith("http"):
                                product_url = f"{self.base_url}{product_url}"
                            original_price = marked_price if marked_price > selling_price else None
                            offer = self._build_offer(selling_price, original_price)
                            products.append(
                                GroceryProduct(
                                    platform=self.platform_name,
                                    title=title,
                                    price_aed=selling_price,
                                    original_price_aed=original_price,
                                    url=product_url,
                                    image_url=attrs.get("imageUrl", ""),
                                    offer=offer,
                                    search_query=query,
                                )
                            )
                            if len(products) >= 15:
                                break
                        except Exception:
                            continue
                    if len(products) >= 15:
                        break

            # 3. Last-resort DOM extraction
            if not products:
                self.logger.debug("Carrefour: Trying DOM extraction")
                raw_products = await page.evaluate(r"""() => {
                    const results = [];
                    const seen = new Set();
                    
                    // Strategy 1: product cards with known selectors
                    const cardSelectors = [
                        '[class*="product"]', '[data-testid*="product"]',
                        '[class*="card"]', '[class*="item"]',
                        'a[href*="/p/"], a[href*="/product/"]',
                    ];
                    let cards = [];
                    for (const sel of cardSelectors) {
                        try {
                            const found = document.querySelectorAll(sel);
                            for (const el of found) {
                                if (!cards.includes(el)) cards.push(el);
                            }
                        } catch(e) {}
                    }
                    
                    for (const card of cards) {
                        try {
                            const text = card.innerText || '';
                            // Must have a price pattern
                            const priceMatch = text.match(/(\d+\.\d{2})/);
                            if (!priceMatch) continue;
                            if (text.length > 800) continue;
                            
                            let title = '';
                            const titleEl = card.querySelector('[class*="title"], [class*="name"], h2, h3, h4');
                            if (titleEl) title = titleEl.innerText.trim();
                            if (!title) {
                                const img = card.querySelector('img');
                                title = img ? (img.alt || '').trim() : '';
                            }
                            if (!title) {
                                const lines = text.split('\n').map(l => l.trim()).filter(l => l.length > 3 && !/^\d+\.\d{2}$/.test(l));
                                if (lines.length > 0) title = lines[0];
                            }
                            if (!title || title.length < 3) continue;
                            
                            const price = parseFloat(priceMatch[1]);
                            if (price <= 0 || price > 10000) continue;
                            
                            let original = null;
                            const strikeEl = card.querySelector('del, s, [class*="old"], [class*="was"]');
                            if (strikeEl) {
                                const om = strikeEl.innerText.match(/(\d+\.\d{2})/);
                                if (om && parseFloat(om[1]) > price) original = parseFloat(om[1]);
                            }
                            
                            const linkEl = card.querySelector('a[href]');
                            let url = '';
                            if (linkEl) {
                                const h = linkEl.getAttribute('href') || '';
                                url = h.startsWith('http') ? h : 'https://www.carrefouruae.com' + h;
                            }
                            
                            const key = title.toLowerCase() + '|' + price;
                            if (seen.has(key)) continue;
                            seen.add(key);
                            results.push({ title: title.substring(0, 200), price, original, url });
                            if (results.length >= 15) break;
                        } catch (e) { continue; }
                    }
                    return results;
                }""")
                for item in raw_products:
                    offer = self._build_offer(item["price"], item.get("original"))
                    products.append(
                        GroceryProduct(
                            platform=self.platform_name,
                            title=item["title"],
                            price_aed=item["price"],
                            original_price_aed=item.get("original"),
                            url=item.get("url"),
                            offer=offer,
                            search_query=query,
                        )
                    )

            self.logger.info(f"Extracted {len(products)} products from Carrefour")

        except Exception as e:
            self.logger.error(f"Error scraping Carrefour: {e}")
        finally:
            await page.close()

        return products
