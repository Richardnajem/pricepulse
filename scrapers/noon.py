import asyncio
from typing import List, Optional, Set

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


# Known noon Minutes store patterns for fallback discovery
KNOWN_NOON_MINUTES_STORES = [
    "noon-daily", "viva", "lulu", "al-meera", "carrefour",
    "kibsons", "noon-grocery",
]


class NoonScraper(BaseScraper):
    def __init__(self):
        super().__init__("Noon", "https://www.noon.com/uae-en")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products: List[GroceryProduct] = []
        seen_keys: Set[str] = set()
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
            # ── Step 1: Land on grocery search and drive search box ────
            # Try the grocery-specific category search first
            grocery_search_urls = [
                f"{self.base_url}/search/?q={query}&category=1",  # grocery category
                f"{self.base_url}/search/?q={query}&isGroc=true",
                f"{self.base_url}/search/?q={query}",
            ]

            search_worked = False

            # First try driving the search box on the homepage (most reliable
            # for triggering the catalog API)
            if await self._safe_goto(page, f"{self.base_url}/", timeout=40000):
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
                        search_worked = True
                    except Exception as e:
                        self.logger.debug(f"Noon search box interaction failed: {e}")

            # Fallback: direct search URLs
            if not search_worked:
                for url in grocery_search_urls:
                    try:
                        if await self._safe_goto(page, url, timeout=30000):
                            await self._human_delay(4000, 6000)
                            # Check if we got product results
                            n = await page.evaluate(
                                "() => document.querySelectorAll("
                                "'[class*=\"productBox\"], [data-qa*=\"product\"]'"
                                ", 'a[href*=\"/uae-en/\"]').length"
                            )
                            if n >= 3:
                                search_worked = True
                                break
                    except Exception:
                        continue

            # ── Step 2: Scroll extensively to trigger more API calls ────
            # Noon lazy-loads more products as you scroll, triggering additional
            # catalog API calls that include products from different sellers
            for i in range(6):
                try:
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                except Exception:
                    break
                await asyncio.sleep(1.5)
                # Check if new API responses came in
                if len(search_responses) >= 5:
                    break
            await self._human_delay(1500, 2500)

            # ── Step 3: Parse the captured search API responses ────────
            # Noon's catalog API returns hits with seller/vendor info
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

                        # Noon: "price" is the reference/full price,
                        # "sale_price" the discounted one
                        original = None
                        if sale and 0 < sale < price:
                            original = price

                        # Extract seller/vendor info — Noon includes this in
                        # various fields depending on the API version
                        seller = ""
                        for key in ("seller", "vendor", "merchant", "seller_name",
                                    "brand", "brand_name", "store", "store_name"):
                            val = hit.get(key)
                            if val and isinstance(val, str) and len(val) > 1:
                                seller = val
                                break
                        # Sometimes seller is a dict
                        if not seller:
                            for key in ("seller", "vendor", "merchant"):
                                val = hit.get(key)
                                if isinstance(val, dict):
                                    seller = val.get("name", "") or val.get("display_name", "")
                                    if seller:
                                        break

                        slug = hit.get("url", "")
                        product_url = None
                        if slug:
                            product_url = (
                                slug if slug.startswith("http")
                                else f"https://www.noon.com/{slug}"
                            )

                        # Badges arrive in "nudges" (e.g. "-30%")
                        badge = ""
                        for n in (hit.get("nudges") or []):
                            t = n.get("text")
                            if t:
                                badge = t
                                break

                        # Deduplicate: use title + price + seller as key
                        # (same product from different sellers counts as separate)
                        dedup_title = title.lower().strip()
                        dedup_price = round(current, 2)
                        key = f"{dedup_title}|{dedup_price}|{seller.lower()}"
                        if key in seen_keys:
                            continue
                        seen_keys.add(key)

                        # Also add without seller to catch true duplicates
                        key_no_seller = f"{dedup_title}|{dedup_price}"
                        if key_no_seller in seen_keys:
                            continue
                        seen_keys.add(key_no_seller)

                        # Build display title — append seller if available
                        display_title = title[:200]
                        if seller and seller.lower() not in title.lower():
                            display_title = f"{title[:180]} — {seller}"

                        offer = self._build_offer(current, original, badge)
                        products.append(
                            GroceryProduct(
                                platform=self.platform_name,
                                title=display_title,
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
                        if len(products) >= 30:
                            break
                    except Exception:
                        continue
                if len(products) >= 30:
                    break

            # ── Step 4: Fallback — DOM extraction ────────────────────
            # Product cards are links to /<slug>/N<sku>/p/. The price must come
            # from a price element (never "the last number in the card", which
            # used to pick up ratings, unit prices and percentages).
            if not products:
                raw_products = await page.evaluate(r"""() => {
                    const results = [];
                    const seen = new Set();
                    const links = document.querySelectorAll('a[href*="/p/"]');

                    const titleOf = (link) => {
                        const sel = '[class*="productTitle" i], [class*="product-title" i], h2, [class*="name" i]';
                        const el = link.querySelector(sel);
                        let t = el ? (el.getAttribute('title') || el.innerText || '').trim() : '';
                        if (!t) {
                            const img = link.querySelector('img[alt]');
                            t = img ? (img.getAttribute('alt') || '').trim() : '';
                        }
                        if (!t) {
                            const href = link.getAttribute('href') || '';
                            const slug = (href.split('/')[2] || '').replace(/-/g, ' ').trim();
                            t = slug ? slug.charAt(0).toUpperCase() + slug.slice(1) : '';
                        }
                        // Trim trailing rating / review counts from card text.
                        return t.replace(/\s+\d(\.\d)?\s+\d*\s*$/, '').trim();
                    };

                    const priceOf = (link) => {
                        // Price elements nest, so read them in DOM order and take
                        // the FIRST number of the first one that has digits: that
                        // is the current price ("D 15.79 30.73 48% OFF" → 15.79).
                        // Anything larger in the same block is the struck-through
                        // original; unit prices ("0.39/100ml") are smaller.
                        const els = Array.from(link.querySelectorAll('[class*="price" i]'));
                        for (const el of els) {
                            const text = (el.innerText || '').replace(/\s+/g, ' ').trim();
                            const m = text.match(/(\d{1,5}(?:,\d{3})*\.\d{1,2}|\d{1,5}(?:,\d{3})*)/);
                            if (!m) continue;
                            const price = parseFloat(m[0].replace(/,/g, ''));
                            if (!(price > 0) || price > 10000) continue;
                            let original = null;
                            for (const raw of (text.match(/\d{1,5}(?:,\d{3})*\.\d{1,2}/g) || [])) {
                                const n = parseFloat(raw.replace(/,/g, ''));
                                if (n > price && n <= 10000 && (original === null || n < original)) {
                                    original = n;
                                }
                            }
                            return {price, original};
                        }
                        return {price: 0, original: null};
                    };

                    for (const link of links) {
                        try {
                            const href = link.getAttribute('href');
                            if (!href) continue;
                            const title = titleOf(link);
                            if (!title || title.length < 3) continue;
                            const {price, original} = priceOf(link);
                            if (!(price > 0) || price > 10000) continue;

                            const key = title.toLowerCase() + '|' + price;
                            if (seen.has(key)) continue;
                            seen.add(key);

                            const img = link.querySelector('img');
                            results.push({
                                title: title.substring(0, 200),
                                price: price,
                                original: original,
                                url: href.startsWith('http') ? href : 'https://www.noon.com' + href,
                                image: img ? (img.getAttribute('src') || '') : ''
                            });
                            if (results.length >= 20) break;
                        } catch (e) { continue; }
                    }
                    return results;
                }""")
                for item in raw_products:
                    if item["price"] <= 0:
                        continue
                    original = item.get("original")
                    offer = self._build_offer(item["price"], original)
                    products.append(
                        GroceryProduct(
                            platform=self.platform_name,
                            title=item["title"],
                            price_aed=item["price"],
                            original_price_aed=original,
                            url=item.get("url"),
                            image_url=item.get("image") or None,
                            offer=offer,
                            search_query=query,
                        )
                    )

            self.logger.info(
                f"Extracted {len(products)} products from Noon "
                f"(captured {len(search_responses)} API responses)"
            )
            self._publish(products)

        except Exception as e:
            self.logger.error(f"Error scraping Noon: {e}")
        finally:
            try:
                await page.close()
            except Exception:
                pass

        # ── Noon Minutes (minutes.noon.com) — quick-commerce items ──
        # Merge noon Minutes results into the same Noon scraper to avoid
        # duplicate platform entries. Each Minutes store costs several
        # navigations, so it is only worth doing when the main search came up
        # short — otherwise it eats the platform budget and returns nothing.
        if len(products) >= 8 or self.out_of_time(reserve=25):
            self.logger.debug(
                f"Noon: skipping noon Minutes (already have {len(products)} products)"
            )
            self._publish(products)
            return products

        try:
            minutes_products = await self._scrape_minutes(context, query)
            # Deduplicate against existing noon.com results
            existing_keys = {
                f"{p.title.lower().strip()}|{round(p.price_aed, 2)}"
                for p in products
            }
            added = 0
            for mp in minutes_products:
                mk = f"{mp.title.lower().strip()}|{round(mp.price_aed, 2)}"
                if mk not in existing_keys:
                    products.append(mp)
                    existing_keys.add(mk)
                    added += 1
            if added:
                self.logger.info(
                    f"Noon Minutes: added {added} additional products "
                    f"(from {len(minutes_products)} scraped)"
                )
        except Exception as e:
            self.logger.debug(f"Noon Minutes scraping failed (ignored): {e}")

        self._publish(products)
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

    async def _scrape_minutes(
        self, context, query: str
    ) -> List[GroceryProduct]:
        """Scrape noon Minutes (minutes.noon.com) for quick-commerce items."""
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
            # Discover stores on noon Minutes
            store_urls = await self._discover_minutes_stores(page)
            if not store_urls:
                store_urls = ["https://minutes.noon.com/uae-en"]

            self.logger.info(f"noon Minutes: discovered {len(store_urls)} stores")

            stores_searched = 0
            for store_url in store_urls:
                if len(products) >= 25:
                    break
                if stores_searched >= 8:
                    break
                if self.out_of_time(reserve=10):
                    self.logger.debug("noon Minutes: out of time, stopping store loop")
                    break
                try:
                    new_products = await self._search_minutes_store(
                        page, store_url, query, seen_keys
                    )
                    products.extend(new_products)
                    stores_searched += 1
                    self._publish(products)
                except Exception:
                    continue

            # Also try API responses captured across all stores
            for data in api_data:
                hits = []
                if isinstance(data, dict):
                    hits = data.get("hits", [])
                elif isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict) and "hits" in item:
                            hits.extend(item["hits"])
                for hit in hits:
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
                        original = price if sale and 0 < sale < price else None
                        dedup = f"{title.lower().strip()}|{round(current, 2)}"
                        if dedup in seen_keys:
                            continue
                        seen_keys.add(dedup)
                        slug = hit.get("url", "")
                        product_url = (
                            slug if slug and slug.startswith("http")
                            else f"https://minutes.noon.com/{slug}" if slug else None
                        )
                        offer = self._build_offer(current, original)
                        products.append(
                            GroceryProduct(
                                platform=self.platform_name,
                                title=title[:200],
                                price_aed=current,
                                original_price_aed=original,
                                url=product_url,
                                offer=offer,
                                search_query=query,
                            )
                        )
                        if len(products) >= 30:
                            break
                    except Exception:
                        continue
                if len(products) >= 30:
                    break

            self.logger.info(
                f"noon Minutes: extracted {len(products)} products "
                f"across {stores_searched} stores"
            )
            self._publish(products)

        except Exception as e:
            self.logger.debug(f"noon Minutes scraping error: {e}")
        finally:
            try:
                await page.close()
            except Exception:
                pass

        return products

    async def _discover_minutes_stores(self, page) -> List[str]:
        """Discover available stores on noon Minutes."""
        store_urls = []
        try:
            if not await self._safe_goto(page, "https://minutes.noon.com/uae-en/", timeout=40000):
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
            discovered = await page.evaluate("""() => {
                const stores = new Set();
                const links = document.querySelectorAll('a[href]');
                for (const a of links) {
                    const href = a.getAttribute('href') || '';
                    const m = href.match(/minutes\\.noon\\.com\\/uae-en\\/([a-z0-9-]+)/i);
                    if (m) {
                        const slug = m[1].toLowerCase();
                        const skip = ['search', 'cart', 'account', 'login', 'signup',
                                       'help', 'about', 'terms', 'privacy', 'blog'];
                        if (!skip.includes(slug)) stores.add(slug);
                    }
                }
                return Array.from(stores);
            }""")
            for slug in discovered:
                url = f"https://minutes.noon.com/uae-en/{slug}"
                if url not in store_urls:
                    store_urls.append(url)
        except Exception:
            pass
        # Fallback: use known stores
        if not store_urls:
            for slug in KNOWN_NOON_MINUTES_STORES[:6]:
                store_urls.append(f"https://minutes.noon.com/uae-en/{slug}")
        return store_urls

    async def _search_minutes_store(
        self, page, store_url: str, query: str, seen_keys: Set[str]
    ) -> List[GroceryProduct]:
        """Search within a specific noon Minutes store."""
        products = []
        try:
            search_urls = [
                f"{store_url}/search/?q={query}",
                f"{store_url}/search?q={query}",
                store_url,
            ]
            search_worked = False
            for url in search_urls:
                try:
                    if not await self._safe_goto(page, url, timeout=30000):
                        continue
                    await self._human_delay(3000, 5000)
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
            await self._scroll_page(page, 3)
            await self._human_delay(2000, 3000)
            raw_products = await page.evaluate(r"""() => {
                const results = [];
                const seen = new Set();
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
                        let price = 0;
                        let original = null;
                        const nums = text.match(/(\d+\.\d{2})/g) || [];
                        if (nums.length > 0) price = parseFloat(nums[0]);
                        if (price <= 0 || price > 10000) continue;
                        if (nums.length > 1) {
                            const v = parseFloat(nums[1]);
                            if (v > price && v < price * 5) original = v;
                        }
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
            self.logger.debug(f"noon Minutes store search error: {e}")
        return products
