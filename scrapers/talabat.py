import asyncio
import re
from typing import List, Set

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


# Map common grocery queries to Talabat mart category paths.
CATEGORY_MAP = {
    "milk": "dairy-eggs", "cheese": "dairy-eggs", "yogurt": "dairy-eggs",
    "butter": "dairy-eggs", "cream": "dairy-eggs", "egg": "dairy-eggs",
    "eggs": "dairy-eggs", "dairy": "dairy-eggs",
    "water": "beverages", "juice": "beverages", "soda": "beverages",
    "cola": "beverages", "drink": "beverages",
    "coffee": "coffee-tea", "tea": "coffee-tea",
    "bread": "bakery", "cake": "bakery", "pastry": "bakery", "croissant": "bakery",
    "chicken": "poultry-meat-seafood", "meat": "poultry-meat-seafood",
    "beef": "poultry-meat-seafood", "fish": "poultry-meat-seafood",
    "seafood": "poultry-meat-seafood", "lamb": "poultry-meat-seafood",
    "mutton": "poultry-meat-seafood", "turkey": "poultry-meat-seafood",
    "shrimp": "poultry-meat-seafood", "prawn": "poultry-meat-seafood",
    "fruit": "fruit-veg", "vegetable": "fruit-veg",
    "apple": "fruit-veg", "banana": "fruit-veg", "tomato": "fruit-veg",
    "potato": "fruit-veg", "onion": "fruit-veg", "lettuce": "fruit-veg",
    "cucumber": "fruit-veg", "carrot": "fruit-veg", "lemon": "fruit-veg",
    "orange": "fruit-veg", "mango": "fruit-veg", "avocado": "fruit-veg",
    "frozen": "frozen-food", "ice cream": "ice-cream", "icecream": "ice-cream",
    "chips": "salty-snacks", "crisp": "salty-snacks",
    "biscuit": "sweet-snacks", "chocolate": "sweet-snacks",
    "candy": "sweet-snacks", "cookie": "sweet-snacks",
    "rice": "cooking-baking", "pasta": "cooking-baking",
    "noodle": "cooking-baking", "oil": "cooking-baking",
    "flour": "cooking-baking", "sugar": "cooking-baking",
    "salt": "cooking-baking", "spice": "cooking-baking", "sauce": "cooking-baking",
    "cereal": "breakfast-food", "oat": "breakfast-food", "cornflakes": "breakfast-food",
    "ketchup": "condiments", "mustard": "condiments", "mayonnaise": "condiments",
    "vinegar": "condiments",
    "ham": "deli", "salami": "deli", "sausage": "deli",
}

# Known store slugs on Talabat tMart (used as fallback if discovery fails)
KNOWN_STORES = [
    "viva", "lulu", "al-meera", "carrefour", "spinneys",
    "noon-daily", "kibsons", "choithrams", "grandiose", "talabat-mart",
]


class TalabatScraper(BaseScraper):
    def __init__(self):
        super().__init__("Talabat Market", "https://www.talabat.com/uae")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products: List[GroceryProduct] = []
        seen_keys: Set[str] = set()

        # Capture API responses for more reliable product extraction
        api_data = []

        async def handle_response(response):
            try:
                ct = response.headers.get("content-type", "")
                if response.status == 200 and "json" in ct:
                    url = response.url
                    if any(kw in url for kw in ["store", "product", "catalog", "item", "search"]):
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
            # ── Step 1: Navigate to tMart and discover stores ────────
            store_urls = await self._discover_stores(page)

            # ── Step 2: Search within each store ────────────────────
            # If no stores discovered, fall back to the main tMart page
            if not store_urls:
                store_urls = [f"{self.base_url}/talabat-mart"]

            self.logger.info(f"Talabat: discovered {len(store_urls)} stores to search")

            stores_searched = 0
            for store_url in store_urls:
                if len(products) >= 25:
                    break
                if stores_searched >= 10:  # cap at 10 stores to stay within timeout
                    break

                try:
                    new_products = await self._search_store(
                        page, store_url, query, seen_keys
                    )
                    products.extend(new_products)
                    stores_searched += 1
                    self.logger.debug(
                        f"Talabat: store {store_url.split('/')[-1]} gave "
                        f"{len(new_products)} products (total: {len(products)})"
                    )
                except Exception as e:
                    self.logger.debug(f"Talabat: store search failed for {store_url}: {e}")
                    continue

            self.logger.info(
                f"Extracted {len(products)} products from Talabat "
                f"across {stores_searched} stores"
            )

        except Exception as e:
            self.logger.error(f"Error scraping Talabat: {e}")
        finally:
            try:
                await page.close()
            except Exception:
                pass

        return products

    async def _discover_stores(self, page) -> List[str]:
        """Navigate to the tMart homepage and discover all store links."""
        store_urls = []

        try:
            if not await self._safe_goto(page, f"{self.base_url}/talabat-mart", timeout=40000):
                return store_urls

            await self._human_delay(3000, 5000)
            await self._dismiss_modals(page)

            # Click "Shop now" if present to enter the mart
            try:
                clicked = await page.evaluate("""() => {
                    const btns = document.querySelectorAll('a, button');
                    for (const btn of btns) {
                        if ((btn.innerText || '').trim().toLowerCase() === 'shop now') {
                            btn.click();
                            return true;
                        }
                    }
                    return false;
                }""")
                if clicked:
                    await self._human_delay(3000, 5000)
            except Exception:
                pass

            # Discover store links from the page
            # Talabat tMart stores are typically linked as /uae/talabat-mart/<store-slug>
            discovered = await page.evaluate("""() => {
                const stores = new Set();
                const links = document.querySelectorAll('a[href]');
                for (const a of links) {
                    const href = a.getAttribute('href') || '';
                    // Match patterns like /uae/talabat-mart/viva or /uae/talabat-mart/lulu
                    const m = href.match(/talabat-mart\\/([a-z0-9-]+)(?:\\/?|$)/i);
                    if (m) {
                        const slug = m[1].toLowerCase();
                        // Skip non-store paths
                        if (['categories', 'search', 'all'].includes(slug)) continue;
                        stores.add(slug);
                    }
                }
                return Array.from(stores);
            }""")

            for slug in discovered:
                url = f"{self.base_url}/talabat-mart/{slug}"
                if url not in store_urls:
                    store_urls.append(url)

            self.logger.debug(f"Talabat: discovered store slugs: {discovered}")

        except Exception as e:
            self.logger.debug(f"Talabat: store discovery failed: {e}")

        # Fallback: if discovery found nothing, try known stores
        if not store_urls:
            self.logger.debug("Talabat: no stores discovered, using known store list")
            for slug in KNOWN_STORES[:8]:
                store_urls.append(f"{self.base_url}/talabat-mart/{slug}")

        return store_urls

    async def _search_store(
        self, page, store_url: str, query: str, seen_keys: Set[str]
    ) -> List[GroceryProduct]:
        """Navigate to a specific store and search for the query."""
        products = []

        try:
            if not await self._safe_goto(page, store_url, timeout=30000):
                return products

            await self._human_delay(3000, 5000)
            await self._dismiss_modals(page)

            # Strategy A: Try to use search box within the store
            search_worked = False
            box = None
            for sel in [
                'input[placeholder*="search" i]',
                'input[placeholder*="looking" i]',
                'input[placeholder*="find" i]',
                'input[type="search"]',
                'input[name="search"]',
                '[class*="search"] input',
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
                    search_worked = True
                except Exception as e:
                    self.logger.debug(f"Talabat: store search box failed: {e}")

            # Strategy B: Try direct search URL within the store
            if not search_worked:
                search_urls = [
                    f"{store_url}?searchText={query}",
                    f"{store_url}/search?q={query}",
                    f"{store_url}/search?query={query}",
                ]
                for url in search_urls:
                    try:
                        if await self._safe_goto(page, url, timeout=20000):
                            await self._human_delay(3000, 5000)
                            n = await page.evaluate(
                                "() => document.querySelectorAll("
                                "'[class*=\"product\"], [class*=\"item\"], [class*=\"card\"]'"
                                ").length"
                            )
                            if n >= 2:
                                search_worked = True
                                break
                    except Exception:
                        continue

            # Strategy C: Browse relevant category within the store
            if not search_worked:
                cat = self._query_to_category(query)
                cat_urls = [
                    f"{store_url}/{cat}",
                    f"{store_url}/categories/{cat}",
                ]
                for url in cat_urls:
                    try:
                        if await self._safe_goto(page, url, timeout=20000):
                            await self._human_delay(3000, 5000)
                            break
                    except Exception:
                        continue

            # Scroll to load products
            await self._dismiss_modals(page)
            await self._scroll_page(page, 3)
            await self._human_delay(1500, 2500)

            # Extract products from DOM
            raw_products = await page.evaluate(r"""() => {
                const results = [];
                const seen = new Set();
                const body = document.body.innerText || '';
                const lines = body.split('\n').map(l => l.trim()).filter(l => l.length > 0);

                for (let i = 0; i < lines.length; i++) {
                    const line = lines[i];
                    const priceMatch = line.match(/AED\s*(\d+\.\d{2})/);
                    if (!priceMatch) continue;

                    const price = parseFloat(priceMatch[1]);
                    if (price <= 0 || price > 10000) continue;

                    // Look backwards for the product name
                    let name = '';
                    for (let j = i - 1; j >= Math.max(0, i - 8); j--) {
                        const candidate = lines[j];
                        if (candidate.length < 3 || candidate.length > 120) continue;
                        if (/^(AED|ADD|Qty|Remove|talabat|Home|Categories|\d|Shop|More|View)/i.test(candidate)) continue;
                        if (/^\d+\.\d{2}$/.test(candidate)) continue;
                        name = candidate;
                        break;
                    }
                    if (!name || name.length < 3) continue;

                    // Skip category/header lines
                    if (/^(Handpicked|International|Fruit|Bakery|Poultry|Deli|Fresh|Dairy|Beverages|Salty|Sweet|Ice|Frozen|Coffee|Breakfast|Condiments|Cooking|More|Minimum|Delivery|Total|Total items)/i.test(name)) continue;

                    const key = name.toLowerCase() + '|' + price;
                    if (seen.has(key)) continue;
                    seen.add(key);

                    // Check for original price (strikethrough / was price)
                    let original = null;
                    for (let j = i + 1; j <= Math.min(lines.length - 1, i + 3); j++) {
                        const nextLine = lines[j];
                        const origMatch = nextLine.match(/AED\s*(\d+\.\d{2})/);
                        if (origMatch) {
                            const origPrice = parseFloat(origMatch[1]);
                            if (origPrice > price) {
                                original = origPrice;
                                break;
                            }
                        }
                    }

                    // Check for badge/offers
                    let badge = '';
                    const badgeMatch = (body.substring(0, 5000)).match(
                        new RegExp(name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').substring(0, 20) + '.*?(\\d+%\\s*OFF|SAVE|DEAL)', 'i')
                    );
                    if (badgeMatch) badge = badgeMatch[1];

                    results.push({
                        name: name.substring(0, 200),
                        price: price,
                        original: original,
                        badge: badge,
                    });
                    if (results.length >= 25) break;
                }
                return results;
            }""")

            for item in raw_products:
                key = f"{item['name'].lower()}|{item['price']}"
                if key in seen_keys:
                    continue
                seen_keys.add(key)

                offer = self._build_offer(
                    item["price"], item.get("original"), badge=item.get("badge")
                )
                products.append(
                    GroceryProduct(
                        platform=self.platform_name,
                        title=item["name"],
                        price_aed=item["price"],
                        original_price_aed=item.get("original"),
                        offer=offer,
                        search_query=query,
                    )
                )
                if len(products) >= 25:
                    break

        except Exception as e:
            self.logger.debug(f"Talabat: error searching store {store_url}: {e}")

        return products

    def _query_to_category(self, query: str) -> str:
        query_lower = query.lower()
        if query_lower in CATEGORY_MAP:
            return CATEGORY_MAP[query_lower]
        for keyword, category in CATEGORY_MAP.items():
            if keyword in query_lower or query_lower in keyword:
                return category
        for word in query_lower.split():
            if word in CATEGORY_MAP:
                return CATEGORY_MAP[word]
        return "dairy-eggs"

    async def _dismiss_modals(self, page):
        try:
            await page.evaluate("""() => {
                document.querySelectorAll(
                    '[role="dialog"], .modal.show, .modal-backdrop, [class*="overlay"]'
                ).forEach(d => d.remove());
            }""")
        except Exception:
            pass

        for sel in [
            'button[aria-label="Close"]',
            '[class*="modal"] button[class*="close"]',
            '[class*="modal"] [class*="close"]',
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
                    return
            except Exception:
                continue
