import asyncio
from typing import List

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct

DEFAULT_AREA = "Dubai Marina"


class TalabatScraper(BaseScraper):
    def __init__(self):
        super().__init__("Talabat Market", "https://www.talabat.com/uae")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products = []
        api_data = []

        async def handle_response(response):
            try:
                ct = response.headers.get("content-type", "")
                if response.status == 200 and "json" in ct:
                    if any(kw in response.url for kw in ["search", "product", "catalog", "menu", "vendor", "store", "listing", "item"]):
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
            # Overall timeout for the entire Talabat scrape (60s max)
            # Talabat's groceries run through 'talabat mart'. Its store page is
            # delivery-area gated: pick an area, open the menu, then search.
            if not await self._safe_goto(page, f"{self.base_url}/talabat-mart", timeout=40000):
                return products

            await self._human_delay(2500, 4000)

            # Popups / promo modals on this page intercept pointer events and can
            # make every later click burn its full timeout retrying. Close them first.
            try:
                await self._dismiss_modals(page)
            except Exception:
                pass

            # Try to set delivery area with increased timeout
            try:
                await asyncio.wait_for(self._set_delivery_area(page), timeout=20)
            except asyncio.TimeoutError:
                self.logger.warning("Talabat: delivery area selection timed out, continuing")
            except Exception as e:
                self.logger.debug(f"Talabat: delivery area error: {e}")

            await self._human_delay(2000, 3000)

            # Open the store menu ("Shop now" / "Show menu")
            try:
                await asyncio.wait_for(self._open_grocery_store(page), timeout=15)
            except asyncio.TimeoutError:
                self.logger.warning("Talabat: store menu open timed out, continuing")
            except Exception as e:
                self.logger.debug(f"Talabat: store menu error: {e}")

            await self._human_delay(2000, 3000)

            # Search inside the store page if a search box exists
            try:
                await asyncio.wait_for(self._search_in_store(page, query), timeout=15)
            except asyncio.TimeoutError:
                self.logger.warning("Talabat: in-store search timed out, continuing")
            except Exception as e:
                self.logger.debug(f"Talabat: in-store search error: {e}")

            await self._human_delay(2500, 4000)
            await self._scroll_page(page, 3)

            # 1. Parse products from captured JSON API responses
            def scan(obj):
                found = []
                if isinstance(obj, dict):
                    name = obj.get("name") or obj.get("title") or obj.get("productName")
                    if name and isinstance(name, str) and len(name) > 1:
                        for key in ("price", "sellingPrice", "unitPrice", "salePrice"):
                            if obj.get(key) is not None:
                                found.append(obj)
                                break
                    for v in obj.values():
                        found.extend(scan(v))
                elif isinstance(obj, list):
                    for v in obj:
                        found.extend(scan(v))
                return found

            for data in api_data:
                for item in scan(data):
                    try:
                        title = item.get("name") or item.get("title") or item.get("productName")
                        if not title:
                            continue
                        price = self._extract_price(item)
                        if price is None or price <= 0:
                            continue
                        key = f"{title.lower()}|{price}"
                        if any(f"{p.title.lower()}|{p.price_aed}" == key for p in products):
                            continue
                        offer = self._build_offer(price)
                        products.append(
                            GroceryProduct(
                                platform=self.platform_name,
                                title=title[:200],
                                price_aed=price,
                                url=item.get("url") or item.get("productUrl") or item.get("product_url"),
                                image_url=item.get("image") or item.get("imageUrl") or item.get("image_url"),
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

            # 2. DOM fallback - try multiple selector strategies
            if not products:
                self.logger.debug(f"Talabat: {len(api_data)} API responses captured, trying DOM extraction")
                raw_products = await page.evaluate(r"""() => {
                    const results = [];
                    const seen = new Set();
                    
                    // Strategy 1: Look for product cards with various selectors
                    const selectors = [
                        '[class*="product-card"]', '[class*="product-item"]',
                        '[class*="ProductCard"]', '[class*="menuItem"]',
                        '[class*="item-card"]', '[class*="product"]', 
                        '[class*="menu-item"]', '[class*="MenuItem"]',
                        '[data-testid*="product"]', '[data-testid*="item"]',
                        '.card', '[class*="card"]',
                    ];
                    let cards = [];
                    for (const sel of selectors) {
                        const found = document.querySelectorAll(sel);
                        if (found.length > cards.length) cards = found;
                    }
                    
                    // Strategy 2: Look for elements with price patterns
                    if (cards.length === 0) {
                        const allElements = document.querySelectorAll('*');
                        for (const el of allElements) {
                            const text = el.innerText || '';
                            if (/AED\s*\d+\.\d{2}/.test(text) && text.length < 500) {
                                const hasImage = el.querySelector('img');
                                const hasLink = el.querySelector('a[href]');
                                if (hasImage || hasLink) {
                                    cards = Array.from(new Set([...cards, el]));
                                }
                            }
                        }
                    }
                    
                    for (const card of cards) {
                        try {
                            // Try multiple title selectors
                            const titleSelectors = [
                                '[class*="title"]', '[class*="name"]', 
                                '[class*="product-name"]', '[class*="ProductName"]',
                                'h2', 'h3', 'h4', 'h5',
                                '[class*="desc"]', '[class*="description"]',
                            ];
                            let title = '';
                            for (const ts of titleSelectors) {
                                const titleEl = card.querySelector(ts);
                                if (titleEl) {
                                    title = titleEl.innerText.trim();
                                    if (title.length > 2) break;
                                }
                            }
                            if (!title) {
                                const img = card.querySelector('img');
                                title = img ? (img.alt || '').trim() : '';
                            }
                            if (!title || title.length < 2) continue;
                            
                            // Try multiple price selectors
                            const priceSelectors = [
                                '[class*="price"]', '[class*="Price"]',
                                '[class*="cost"]', '[class*="amount"]',
                                'span', 'div',
                            ];
                            let price = 0;
                            let priceText = '';
                            for (const ps of priceSelectors) {
                                const priceEl = card.querySelector(ps);
                                if (priceEl) {
                                    priceText = priceEl.innerText.trim();
                                    const m = priceText.match(/(\d+\.\d{2})/);
                                    if (m) {
                                        price = parseFloat(m[1]);
                                        if (price > 0 && price < 10000) break;
                                    }
                                }
                            }
                            if (price <= 0 || price > 10000) continue;
                            
                            const link = card.querySelector('a[href]');
                            let productUrl = '';
                            if (link) {
                                const h = link.getAttribute('href') || '';
                                productUrl = h.startsWith('http') ? h : 'https://www.talabat.com' + h;
                            }
                            const key = title.toLowerCase() + '|' + price;
                            if (seen.has(key)) continue;
                            seen.add(key);
                            results.push({ title: title.substring(0, 200), price, url: productUrl });
                            if (results.length >= 15) break;
                        } catch (e) { continue; }
                    }
                    return results;
                }""")
                for item in raw_products:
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

            self.logger.info(f"Extracted {len(products)} products from Talabat")

        except Exception as e:
            self.logger.error(f"Error scraping Talabat: {e}")
        finally:
            await page.close()

        return products

    def _extract_price(self, item: dict):
        for key in ("price", "sellingPrice", "unitPrice", "salePrice"):
            val = item.get(key)
            if val is None:
                continue
            try:
                return float(val)
            except Exception:
                continue
        price_obj = item.get("price")
        if isinstance(price_obj, dict):
            for key in ("value", "amount", "current", "total"):
                if key in price_obj:
                    try:
                        return float(price_obj[key])
                    except Exception:
                        continue
        return None

    async def _set_delivery_area(self, page):
        """Fill the delivery-area search box and pick the matching suggestion."""
        try:
            box = await page.query_selector('input[placeholder*="area" i], input[placeholder*="address" i], input[placeholder*="landmark" i]')
            if not box:
                self.logger.debug("Talabat: no area search box found")
                return
            await box.click(timeout=5000)
            await page.keyboard.type(DEFAULT_AREA, delay=90)
            await self._human_delay(2500, 3800)
            # Click the suggestion row whose text matches the area name
            picked = None
            try:
                items = await page.query_selector_all("li, [role='option'], [class*='suggestion'], [class*='result']")
                for it in items:
                    try:
                        txt = (await it.inner_text()).strip()
                    except Exception:
                        txt = ""
                    if DEFAULT_AREA.lower() in txt.lower() and "united arab emirates" in txt.lower():
                        picked = it
                        break
            except Exception:
                pass
            if picked:
                try:
                    await picked.click(timeout=5000)
                except Exception:
                    await picked.evaluate("el => el.click()")
                await self._human_delay(3500, 5000)
                self.logger.debug(f"Talabat: selected area '{DEFAULT_AREA}' -> {page.url}")
                return
            # Fallback: press Enter
            await box.press("Enter")
            await self._human_delay(3500, 5000)
        except Exception as e:
            self.logger.debug(f"Talabat area selection failed: {e}")

    async def _dismiss_modals(self, page):
        """Close any popup/promo modal that could intercept later clicks.

        Talabat often shows a dialog overlay (div[role="dialog"]) that
        intercepts all pointer events.  We first try clicking standard
        close buttons; if that fails we forcibly remove the dialog via JS.
        """
        # 1. Try clicking visible close buttons
        for sel in [
            'button[aria-label="Close"]',
            '[class*="modal"] button[class*="close"]',
            '[class*="modal"] [class*="close"]',
            '[data-testid*="close"]',
            '.close',
        ]:
            try:
                el = await page.query_selector(sel)
                if el and await el.is_visible():
                    try:
                        await el.click(timeout=1500)
                    except Exception:
                        await el.evaluate("e => e.click()")
                    await self._human_delay(300, 700)
                    self.logger.debug(f"Talabat: dismissed modal via '{sel}'")
                    return
            except Exception:
                continue

        # 2. Force-remove the blocking dialog/overlay via JavaScript
        try:
            removed = await page.evaluate("""() => {
                // Remove any open dialog that blocks pointer events
                const dialogs = document.querySelectorAll('[role="dialog"], .modal.show, .modal-backdrop, [class*="overlay"]');
                for (const d of dialogs) {
                    d.remove();
                }
                return dialogs.length;
            }""")
            if removed:
                self.logger.debug(f"Talabat: force-removed {removed} modal element(s) via JS")
                await self._human_delay(300, 500)
        except Exception as e:
            self.logger.debug(f"Talabat: JS modal removal failed: {e}")

    async def _open_grocery_store(self, page):
        """Open the talabat mart menu (Shop now / Show menu)."""
        for text in ("Shop now", "Show menu", "Let's go"):
            try:
                # Re-dismiss any modals that may have reappeared
                await self._dismiss_modals(page)

                els = await page.query_selector_all(f"text={text}")
                if not els:
                    continue
                # Prefer the LAST match — the first one is often a hidden
                # template copy ("not visible"), while the real CTA is last.
                el = els[-1]
                try:
                    await el.click(timeout=3000)
                except Exception:
                    try:
                        await el.click(force=True, timeout=2000)
                    except Exception:
                        # JS click ignores visibility/overlay interception.
                        await el.evaluate("e => e.click()")
                await self._human_delay(3000, 4500)
                self.logger.debug(f"Talabat: opened menu via '{text}' -> {page.url}")
                return
            except Exception as e:
                self.logger.debug(f"Talabat menu open '{text}' failed: {e}")
                continue
        self.logger.warning("Talabat: could not open the mart menu")

    async def _search_in_store(self, page, query):
        """Use a store search box if present."""
        try:
            # Dismiss modals first — they block the search box
            await self._dismiss_modals(page)

            box = await page.query_selector(
                'input[type="search"], input[placeholder*="search" i], input[placeholder*="menu" i], input[placeholder*="item" i]'
            )
            if not box:
                return
            try:
                await box.click(timeout=5000)
            except Exception:
                try:
                    await box.click(force=True, timeout=2000)
                except Exception:
                    await box.evaluate("e => e.focus()")
            await page.keyboard.type(query, delay=90)
            await self._human_delay(1200, 2000)
            await box.press("Enter")
            await self._human_delay(3000, 4500)
        except Exception as e:
            self.logger.debug(f"Talabat in-store search failed: {e}")
