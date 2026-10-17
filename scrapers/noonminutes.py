import asyncio
from typing import List, Set

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


# Known noon Minutes store patterns in the UAE
KNOWN_NOON_MINUTES_STORES = [
    "noon-daily", "viva", "lulu", "al-meera", "carrefour",
    "kibsons", "noon-grocery",
]


class NoonMinutesScraper(BaseScraper):
    def __init__(self):
        super().__init__("Noon", "https://minutes.noon.com")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products: List[GroceryProduct] = []
        seen_keys: Set[str] = set()
        api_data = []

        async def handle_response(response):
            try:
                if response.status == 200 and "json" in response.headers.get("content-type", ""):
                    url = response.url
                    if any(kw in url for kw in ["search", "catalog", "mp-customer-catalog", "hits"]):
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
            # ── Step 1: Discover stores on noon Minutes ────────────────
            store_urls = await self._discover_stores(page)

            if not store_urls:
                # Fallback: just use the main search
                store_urls = [f"{self.base_url}/uae-en"]

            self.logger.info(f"noon Minutes: discovered {len(store_urls)} stores")

            stores_searched = 0
            for store_url in store_urls:
                if len(products) >= 25:
                    break
                if stores_searched >= 8:
                    break

                try:
                    new_products = await self._search_store(
                        page, store_url, query, seen_keys
                    )
                    products.extend(new_products)
                    stores_searched += 1
                    self.logger.debug(
                        f"noon Minutes: store {store_url.split('/')[-1]} gave "
                        f"{len(new_products)} products (total: {len(products)})"
                    )
                except Exception as e:
                    self.logger.debug(f"noon Minutes: store search failed: {e}")
                    continue

            self.logger.info(
                f"Extracted {len(products)} products from noon Minutes "
                f"across {stores_searched} stores"
            )

        except Exception as e:
            self.logger.error(f"Error scraping noon Minutes: {e}")
        finally:
            try:
                await page.close()
            except Exception:
                pass

        return products

    async def _discover_stores(self, page) -> List[str]:
        """Discover available stores on noon Minutes."""
        store_urls = []

        try:
            if not await self._safe_goto(page, f"{self.base_url}/uae-en/", timeout=40000):
                return store_urls

            await self._human_delay(3000, 5000)

            # Accept cookies if present
            try:
                accept_btn = await page.query_selector(
                    'button[id*="accept"], button[class*="accept"]'
                )
                if accept_btn and await accept_btn.is_visible():
                    await accept_btn.click(timeout=3000)
                    await self._human_delay(1000, 2000)
            except Exception:
                pass

            # Discover store links
            discovered = await page.evaluate("""() => {
                const stores = new Set();
                const links = document.querySelectorAll('a[href]');
                for (const a of links) {
                    const href = a.getAttribute('href') || '';
                    // noon Minutes store patterns: /uae-en/<store-slug>/... or store links
                    const m = href.match(/(?:noon\\.com|minutes\\.noon\\.com)\\/uae-en\\/([a-z0-9-]+)(?:\\/|\\?|$)/i);
                    if (m) {
                        const slug = m[1].toLowerCase();
                        // Skip non-store paths
                        const skip = ['search', 'cart', 'account', 'login', 'signup',
                                       'help', 'about', 'terms', 'privacy', 'blog'];
                        if (!skip.includes(slug)) {
                            stores.add(slug);
                        }
                    }
                }
                return Array.from(stores);
            }""")

            for slug in discovered:
                url = f"{self.base_url}/uae-en/{slug}"
                if url not in store_urls:
                    store_urls.append(url)

            self.logger.debug(f"noon Minutes: discovered slugs: {discovered}")

        except Exception as e:
            self.logger.debug(f"noon Minutes: store discovery failed: {e}")

        # Fallback: use known stores
        if not store_urls:
            for slug in KNOWN_NOON_MINUTES_STORES[:6]:
                store_urls.append(f"{self.base_url}/uae-en/{slug}")

        return store_urls

    async def _search_store(
        self, page, store_url: str, query: str, seen_keys: Set[str]
    ) -> List[GroceryProduct]:
        """Search within a specific noon Minutes store."""
        products = []

        try:
            # Try search URL within the store
            search_urls = [
                f"{store_url}/search/?q={query}",
                f"{store_url}/search?q={query}",
                store_url,  # fallback: just load the store and use search box
            ]

            search_worked = False
            for url in search_urls:
                try:
                    if await self._safe_goto(page, url, timeout=30000):
                        await self._human_delay(3000, 5000)

                        # If we loaded the store page (not search), try the search box
                        if url == store_url:
                            box = None
                            for sel in [
                                'input[placeholder*="search" i]',
                                'input[placeholder*="looking" i]',
                                'input[type="search"]',
                            ]:
                                try:
                                    box = await page.query_selector(sel)
                                    if box and await box.is_visible():
                                        break
                                    box = None
                                except Exception:
                                    box = None

                            if box:
                                try:
                                    await box.click(timeout=5000)
                                    await self._human_delay(300, 500)
                                    await box.fill(query)
                                    await self._human_delay(500, 1000)
                                    await box.press("Enter")
                                    await self._human_delay(4000, 6000)
                                except Exception:
                                    pass

                        # Check if we have results
                        n = await page.evaluate(
                            "() => document.querySelectorAll("
                            "'[class*=\"product\"], [class*=\"item\"], [class*=\"card\"], "
                            "img[alt]').length"
                        )
                        if n >= 3:
                            search_worked = True
                            break
                except Exception:
                    continue

            if not search_worked:
                return products

            # Scroll to load products
            await self._scroll_page(page, 3)
            await self._human_delay(2000, 3000)

            # Extract products from DOM
            raw_products = await page.evaluate(r"""() => {
                const results = [];
                const seen = new Set();

                // Find product cards
                const cardSelectors = [
                    '[class*="product-card"]', '[class*="ProductCard"]',
                    '[class*="item-card"]', '[data-testid*="product"]',
                ];
                let cards = [];
                for (const sel of cardSelectors) {
                    try {
                        const found = document.querySelectorAll(sel);
                        if (found.length > cards.length) cards = Array.from(found);
                    } catch(e) {}
                }

                // Fallback: find elements with both an image and a price
                if (cards.length === 0) {
                    const allEls = document.querySelectorAll('div, a, article');
                    for (const el of allEls) {
                        const text = (el.innerText || '').trim();
                        if (text.length < 10 || text.length > 500) continue;
                        if (!/\d+\.\d{2}/.test(text)) continue;
                        if (!el.querySelector('img')) continue;
                        if (el.querySelectorAll('div').length > 40) continue;
                        cards.push(el);
                    }
                }

                for (const card of cards) {
                    try {
                        const text = (card.innerText || '').trim();

                        // Title from image alt
                        let title = '';
                        const img = card.querySelector('img[alt]');
                        if (img) title = (img.alt || '').trim();
                        if (!title || title.length < 3) {
                            const lines = text.split('\n').map(l => l.trim()).filter(l =>
                                l.length > 3 && !/^\d+\.\d{2}$/.test(l) &&
                                !/^(ADD|BUY|cart|AED)$/i.test(l)
                            );
                            title = lines[0] || '';
                        }
                        if (!title || title.length < 3) continue;
                        if (/^(home|shop|search|cart|account|menu)$/i.test(title)) continue;

                        // Price
                        let price = 0;
                        let original = null;
                        const nums = text.match(/(\d+\.\d{2})/g) || [];
                        if (nums.length > 0) price = parseFloat(nums[0]);
                        if (price <= 0 || price > 10000) continue;
                        if (nums.length > 1) {
                            const v = parseFloat(nums[1]);
                            if (v > price && v < price * 5) original = v;
                        }

                        // URL
                        let url = '';
                        const link = card.tagName === 'A' ? card : card.querySelector('a[href]');
                        if (link) {
                            const h = link.getAttribute('href') || '';
                            url = h.startsWith('http') ? h : 'https://minutes.noon.com' + h;
                        }

                        const imgUrl = img ? (img.src || '') : '';

                        const key = title.toLowerCase() + '|' + price;
                        if (seen.has(key)) continue;
                        seen.add(key);
                        results.push({
                            title: title.substring(0, 200),
                            price,
                            original,
                            url,
                            imgUrl,
                        });
                        if (results.length >= 20) break;
                    } catch (e) { continue; }
                }
                return results;
            }""")

            for item in raw_products:
                key = f"{item['title'].lower()}|{item['price']}"
                if key in seen_keys:
                    continue
                seen_keys.add(key)

                offer = self._build_offer(item["price"], item.get("original"))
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
                if len(products) >= 20:
                    break

        except Exception as e:
            self.logger.debug(f"noon Minutes: error searching store: {e}")

        return products
