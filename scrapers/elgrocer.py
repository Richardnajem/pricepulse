import asyncio
from typing import List

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct

PRICE_KEYS = ("selling_price", "unit_price", "offer_price", "sale_price", "price", "mrp", "sellingPrice", "unitPrice", "offerPrice", "salePrice", "markedPrice", "originalPrice")


class ElGrocerScraper(BaseScraper):
    def __init__(self):
        super().__init__("El Grocer", "https://elgrocer.com")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products = []
        api_responses = []

        async def handle_response(response):
            try:
                ct = response.headers.get("content-type", "")
                if response.status == 200 and "json" in ct:
                    # Capture all JSON responses from elgrocer domains
                    url = response.url
                    if any(domain in url for domain in ["elgrocer.com", "core.elgrocer.com", "api.elgrocer.com"]):
                        try:
                            data = await response.json()
                            if data is not None:
                                api_responses.append({"url": url, "data": data})
                        except Exception:
                            pass
            except Exception:
                pass

        page.on("response", handle_response)

        try:
            # El Grocer is an SPA that needs a delivery address + store before
            # any product data loads.
            url = f"{self.base_url}/#/search?q={query}"
            if not await self._safe_goto(page, url, timeout=40000):
                return products

            await self._human_delay(3000, 4500)

            await self._set_delivery_location(page)

            # Give the store list time to render
            await self._human_delay(2500, 4000)

            await self._select_first_store(page)

            # Make sure a search for our query actually runs inside the store
            await self._search_query(page, query)

            # Give the SPA time to fetch results, and scroll for lazy rendering
            await self._human_delay(5000, 8000)

            # Wait for product content to actually appear
            try:
                await page.wait_for_selector(
                    '[class*="product"], [class*="item"], [class*="card"], img[src]',
                    timeout=10000,
                )
            except Exception:
                self.logger.debug("El Grocer: timed out waiting for product elements")

            await self._scroll_page(page, 4)
            await self._human_delay(2000, 3000)

            # Debug: log page structure to help diagnose extraction failures
            try:
                debug_info = await page.evaluate(r"""() => {
                    const body = document.body;
                    const text = (body?.innerText || '').substring(0, 500);
                    const imgs = document.querySelectorAll('img').length;
                    const links = document.querySelectorAll('a[href]').length;
                    const priceEls = [];
                    for (const el of document.querySelectorAll('*')) {
                        const t = (el.innerText || '').trim();
                        if (/^\d+\.\d{2}$/.test(t)) priceEls.push(el.tagName + '.' + el.className.substring(0, 30));
                    }
                    return { text, imgs, links, priceEls: priceEls.slice(0, 10) };
                }""")
                self.logger.debug(
                    f"El Grocer: page has {debug_info['imgs']} imgs, "
                    f"{debug_info['links']} links, "
                    f"{len(debug_info['priceEls'])} price-like elements: "
                    f"{debug_info['priceEls'][:5]}"
                )
                self.logger.debug(f"El Grocer: page text preview: {debug_info['text'][:200]}")
            except Exception:
                pass

            # 1. Parse product objects out of captured JSON API responses
            def scan(obj):
                found = []
                if isinstance(obj, dict):
                    name = obj.get("name") or obj.get("product_name") or obj.get("productName") or obj.get("title")
                    if name and isinstance(name, str) and len(name) > 1:
                        price = self._price_from(obj)
                        if price is not None:
                            found.append(obj)
                    # Also check for nested 'items' or 'products' arrays
                    for key in ("items", "products", "results", "data", "hits"):
                        if key in obj and isinstance(obj[key], list):
                            for item in obj[key]:
                                found.extend(scan(item))
                    for v in obj.values():
                        if isinstance(v, (dict, list)):
                            found.extend(scan(v))
                elif isinstance(obj, list):
                    for v in obj:
                        found.extend(scan(v))
                return found

            for resp in api_responses:
                self.logger.debug(f"El Grocer: API URL: {resp['url'][:80]}")
                # Debug: log structure of API response
                try:
                    data = resp['data']
                    if isinstance(data, dict):
                        self.logger.debug(f"El Grocer: API keys: {list(data.keys())[:10]}")
                    elif isinstance(data, list):
                        self.logger.debug(f"El Grocer: API is list of {len(data)} items")
                except Exception:
                    pass
                for item in scan(resp["data"]):
                    try:
                        title = item.get("name") or item.get("product_name") or item.get("productName")
                        if not title:
                            continue
                        price = self._price_from(item)
                        if price is None or price <= 0:
                            continue
                        current = float(price)
                        original = None
                        for key in ("mrp", "markedPrice", "originalPrice", "original_price"):
                            val = item.get(key)
                            if val:
                                try:
                                    o = float(val)
                                    if o > current:
                                        original = o
                                        break
                                except Exception:
                                    continue
                        key = f"{title.lower()}|{current}"
                        if any(f"{p.title.lower()}|{p.price_aed}" == key for p in products):
                            continue
                        offer = self._build_offer(current, original)
                        products.append(
                            GroceryProduct(
                                platform=self.platform_name,
                                title=title[:200],
                                price_aed=current,
                                original_price_aed=original,
                                url=item.get("url") or item.get("product_url") or item.get("slug"),
                                image_url=item.get("image") or item.get("image_url") or item.get("imageUrl"),
                                product_id=str(item.get("id", item.get("product_id", ""))),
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

            # 2. DOM fallback - extract directly from rendered page
            if not products:
                self.logger.debug(f"El Grocer: Trying aggressive DOM extraction")
                raw_products = await page.evaluate(r"""() => {
                    const results = [];
                    const seen = new Set();
                    
                    // Strategy 1: Find ALL elements that look like product containers
                    // El Grocer uses Angular Material, so look for mat-card or similar
                    const containerSelectors = [
                        'mat-card', '.mat-card',
                        '[class*="product"]', '[class*="item"]', '[class*="card"]',
                        '[class*="card-container"]', '[class*="card-wrapper"]',
                        'a[href*="/product/"]', 'a[href*="/p/"]',
                        '[routerlink*="/product/"]', '[routerlink*="/p/"]',
                        '.ng-star-inserted',
                    ];
                    let allCandidates = [];
                    for (const sel of containerSelectors) {
                        try {
                            const found = document.querySelectorAll(sel);
                            for (const el of found) {
                                if (!allCandidates.includes(el)) allCandidates.push(el);
                            }
                        } catch(e) {}
                    }
                    
                    // Strategy 2: If still no candidates, scan ALL elements
                    if (allCandidates.length === 0) {
                        allCandidates = Array.from(document.querySelectorAll('*'));
                    }
                    
                    // Filter to elements that contain both an image and a price
                    for (const card of allCandidates) {
                        try {
                            const text = card.innerText || '';
                            // Must contain a price pattern
                            const priceMatch = text.match(/(\d+\.\d{2})/);
                            if (!priceMatch) continue;
                            // Must not be too large (likely a page container)
                            if (text.length > 1000) continue;
                            // Must have an image or link
                            const hasImg = card.querySelector('img');
                            const hasLink = card.querySelector('a[href]');
                            if (!hasImg && !hasLink) continue;
                            
                            // Extract title
                            let title = '';
                            const titleEl = card.querySelector('h2, h3, h4, h5, [class*="title"], [class*="name"], [class*="desc"]');
                            if (titleEl) title = titleEl.innerText.trim();
                            if (!title && hasImg) title = (hasImg.alt || '').trim();
                            if (!title) {
                                // Try to get first meaningful line of text
                                const lines = text.split('\n').map(l => l.trim()).filter(l => l.length > 3 && !/^\d+\.\d{2}$/.test(l) && !/^(AED|Save|OFF)/i.test(l));
                                if (lines.length > 0) title = lines[0];
                            }
                            if (!title || title.length < 3) continue;
                            
                            // Extract price
                            let price = parseFloat(priceMatch[1]);
                            if (price <= 0 || price > 10000) continue;
                            
                            // Extract original price
                            let original = null;
                            const strikeEl = card.querySelector('del, s, [class*="strike"], [class*="old"], [class*="was"]');
                            if (strikeEl) {
                                const om = strikeEl.innerText.match(/(\d+\.\d{2})/);
                                if (om && parseFloat(om[1]) > price) original = parseFloat(om[1]);
                            }
                            
                            // Extract URL
                            let productUrl = '';
                            if (hasLink) {
                                const h = hasLink.getAttribute('href') || '';
                                productUrl = h.startsWith('http') ? h : h.startsWith('/') ? 'https://elgrocer.com' + h : '';
                            }
                            
                            const key = title.toLowerCase() + '|' + price;
                            if (seen.has(key)) continue;
                            seen.add(key);
                            results.push({ title: title.substring(0, 200), price, original, url: productUrl });
                            if (results.length >= 15) break;
                        } catch (e) { continue; }
                    }

                    // Strategy 3: Last resort — scan every leaf element for standalone
                    // price patterns (e.g. "12.50") near product-like images.
                    if (results.length === 0) {
                        const allEls = document.querySelectorAll('div, span, p, li');
                        for (const el of allEls) {
                            try {
                                // Only look at leaf-level or near-leaf elements
                                if (el.children.length > 5) continue;
                                const t = (el.innerText || '').trim();
                                if (!/^\d+\.\d{2}$/.test(t)) continue;
                                const price = parseFloat(t);
                                if (price <= 0 || price > 10000) continue;
                                // Walk up to find a parent with an image and text
                                let parent = el.parentElement;
                                for (let depth = 0; depth < 5 && parent; depth++) {
                                    const img = parent.querySelector('img');
                                    if (img) {
                                        let title = (img.alt || '').trim();
                                        if (!title || title.length < 3) {
                                            const pt = (parent.innerText || '').split('\n').map(l => l.trim()).filter(l => l.length > 3 && !/^\d+\.\d{2}$/.test(l) && !/^(AED|Save|OFF|Add|View)/i.test(l));
                                            if (pt.length > 0) title = pt[0];
                                        }
                                        if (title && title.length >= 3) {
                                            const key = title.toLowerCase() + '|' + price;
                                            if (!seen.has(key)) {
                                                seen.add(key);
                                                results.push({ title: title.substring(0, 200), price, original: null, url: '' });
                                            }
                                            break;
                                        }
                                    }
                                    parent = parent.parentElement;
                                }
                                if (results.length >= 15) break;
                            } catch (e) { continue; }
                        }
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

            self.logger.info(f"Extracted {len(products)} products from El Grocer")

        except Exception as e:
            self.logger.error(f"Error scraping El Grocer: {e}")
        finally:
            await page.close()

        return products

    def _price_from(self, item: dict):
        for key in PRICE_KEYS:
            val = item.get(key)
            if val is None:
                continue
            try:
                return float(val)
            except Exception:
                continue
        # Nested price object {value/amount/current}
        price_obj = item.get("price") if isinstance(item.get("price"), dict) else None
        if isinstance(price_obj, dict):
            for key in ("value", "amount", "current", "selling"):
                if key in price_obj:
                    try:
                        return float(price_obj[key])
                    except Exception:
                        continue
        return None

    async def _set_delivery_location(self, page):
        """Walk through El Grocer's delivery-address modal using current location."""
        steps = [
            ("Delivery to: Choose location", "open location picker"),
            ("Add new delivery address", "open add-address form"),
            ("Define my current location", "use geolocation"),
            ("Confirm delivery address", "confirm address"),
        ]
        for text, label in steps:
            try:
                el = await page.query_selector(f"text={text}")
                if el:
                    self.logger.debug(f"El Grocer: {label}")
                    await el.click(timeout=5000)
                    await self._human_delay(1800, 3200)
            except Exception as e:
                self.logger.debug(f"El Grocer step {label} failed: {str(e).splitlines()[0][:100]}")
                continue

    async def _search_query(self, page, query):
        """Trigger a search inside the selected store."""
        try:
            box = await page.query_selector('input[placeholder*="Search products" i], input[type="search"], input[placeholder*="search" i]')
            if box:
                await box.click()
                # Real keystrokes - the Angular app ignores programmatic fill()
                await page.keyboard.type(query, delay=120)
                await self._human_delay(1500, 2500)
                await box.press("Enter")
                await self._human_delay(3000, 4500)
                self.logger.debug(f"El Grocer: searched '{query}' in store")
            else:
                # Fallback: navigate the SPA to the search route
                await self._safe_goto(page, f"{self.base_url}/#/search?q={query}", timeout=20000)
                await self._human_delay(2500, 4000)
        except Exception as e:
            self.logger.debug(f"El Grocer search step failed: {e}")

    async def _select_first_store(self, page):
        """Pick the first available store card from the 'Stores near you' list."""
        selectors = [
            '.stores-slider a',
            '.store-slider a',
            '.stores-container a',
            '[class*="store"] a[href*="javascript"]',
        ]
        for sel in selectors:
            try:
                els = await page.query_selector_all(sel)
                # Store cards contain 'Min. order' text; skip any nav links
                picked = None
                for el in els:
                    try:
                        txt = (await el.inner_text()).strip().lower()
                    except Exception:
                        txt = ""
                    if txt and "min. order" in txt:
                        picked = el
                        break
                if picked:
                    try:
                        await picked.click(timeout=5000)
                    except Exception:
                        # Some cards need a force click through JS
                        await picked.evaluate("el => el.click()")
                    self.logger.debug(f"El Grocer: clicked store card ({sel})")
                    await self._human_delay(2500, 4000)
                    return
            except Exception as e:
                self.logger.debug(f"El Grocer store selection '{sel}' failed: {e}")
                continue
        self.logger.warning("El Grocer: could not select a store - continuing anyway")
