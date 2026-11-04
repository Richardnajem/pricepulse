import asyncio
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
            # ── Strategy 1: Go to homepage and drive search box ──────
            search_box_worked = False
            if await self._safe_goto(page, f"{self.base_url}/mafuae/en", timeout=40000):
                await self._human_delay(3000, 4500)

                try:
                    await self._dismiss_cookie_banner(page)
                except Exception:
                    pass

                box = None
                for sel in [
                    '#search-bar',
                    'input[type="search"]',
                    'input[placeholder*="search" i]',
                    'input[placeholder*="product" i]',
                    '[class*="search"] input',
                    'input[name="q"]',
                    'input[name="keyword"]',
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
                        search_box_worked = True
                    except Exception as e:
                        self.logger.debug(f"Carrefour search box interaction failed: {e}")

            # ── Strategy 2: Direct search URL (various patterns) ──────
            if not search_box_worked:
                search_urls = [
                    f"{self.base_url}/mafuae/en/search?keyword={query}",
                    f"{self.base_url}/mafuae/en/search?q={query}",
                    f"{self.base_url}/mafuae/en/search?query={query}",
                    f"{self.base_url}/mafuae/en/catalogsearch/result/?q={query}",
                ]
                for url in search_urls:
                    try:
                        if await self._safe_goto(page, url, timeout=30000):
                            await self._human_delay(4000, 6000)
                            # Check if we got results
                            n = await page.evaluate(
                                "document.querySelectorAll('a[href*=\"/p/\"]').length"
                            )
                            if n >= 1:
                                break
                    except Exception:
                        continue

            # Wait for the SPA to land on the results page and render product
            # cards (anchors with the /p/ product pattern).
            for _ in range(25):
                await asyncio.sleep(1)
                if "search" in page.url:
                    break
            for _ in range(20):
                try:
                    n = await page.evaluate(
                        "document.querySelectorAll('a[href*=\"/p/\"]').length"
                    )
                    if n >= 3:
                        break
                except Exception:
                    pass
                await asyncio.sleep(1)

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
                                if len(products) >= 20:
                                    break
                            except Exception:
                                continue
                        if len(products) >= 20:
                            break
                except Exception:
                    continue
                if len(products) >= 20:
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
                            if len(products) >= 20:
                                break
                        except Exception:
                            continue
                    if len(products) >= 20:
                        break

            # 3. DOM extraction — the site renders product cards where each card
            #    holds exactly one `a[href*="/p/"]` anchor, a `line-clamp` title
            #    and a price row whose AED label splits "9" + ".49" into separate
            #    elements. Cards whose title cannot be extracted are skipped (the
            #    same product usually appears again in the real results grid).
            if not products:
                self.logger.debug("Carrefour: Trying DOM extraction")
                raw_products = await page.evaluate(r"""(QUERY) => {
                    const results = [];
                    const seen = new Set();
                    const anchors = Array.from(document.querySelectorAll('a[href*="/p/"]'));
                    QUERY = QUERY || '';

                    for (const a of anchors) {
                        try {
                            let card = a;
                            for (let i = 0; i < 8 && card.parentElement; i++) {
                                card = card.parentElement;
                                const anchorCount = card.querySelectorAll('a[href*="/p/"]').length;
                                if (anchorCount === 1 && (card.innerText || '').includes('AED')) break;
                            }
                            const text = (card.innerText || '');

                            // --- Title ---
                            const titleEl = card.querySelector('[class*="line-clamp"], [class*="title"], h2, h3, h4, [class*="name"]');
                            let title = titleEl ? (titleEl.innerText || '').trim() : '';
                            if (title.replace(/["']/g, '').toLowerCase() === QUERY.toLowerCase()) title = '';
                            if (title.length < 3 || /^(home|shop|search results?|results?|login|register|menu|account|cart|all|fresh|frozen)$/i.test(title)) {
                                const lines = text.split('\n').map(l => l.trim()).filter(l => l.length > 3 && !/^AED$/.test(l) && !/^\d+$/.test(l) && !/\d+%\s*OFF/i.test(l) && !/^(home|shop|search results?|results?|login|register|menu|account|cart)$/i.test(l));
                                title = lines.find(l => /[A-Za-z]{3,}/.test(l)) || lines[0] || '';
                            }
                            if (!title || title.length < 3) continue;
                            if (/^(home|shop|search results?|results?|login|register|menu|account|cart|deals?|offers?|categories?|fresh|frozen|delivery)$/i.test(title.trim())) continue;

                            // --- Price + original from the price row around the AED label ---
                            let price = 0;
                            let original = null;
                            const aedEl = Array.from(card.querySelectorAll('div, span'))
                                .find(e => e.children.length === 0 && (e.innerText || '').trim() === 'AED');
                            if (aedEl) {
                                let row = aedEl.parentElement;
                                for (let j = 0; j < 4 && row; j++) {
                                    const rt = (row.innerText || '').replace(/\s+/g, '');
                                    if (/\d+\.\d{1,2}/.test(rt)) break;
                                    row = row.parentElement;
                                }
                                const rowNorm = ((row ? row.innerText : '') || '').replace(/\s+/g, '');
                                const rowNums = rowNorm.match(/\d+\.\d{1,2}/g) || [];
                                if (rowNums.length) {
                                    price = parseFloat(rowNums[0]);
                                    for (const n of rowNums.slice(1)) {
                                        const v = parseFloat(n);
                                        if (v > price + 0.01 && v < price * 10) { original = v; break; }
                                    }
                                }
                            }
                            if (!price) {
                                const norm = text.replace(/\s+/g, '');
                                const m = norm.match(/\d+\.\d{2}/);
                                if (m) price = parseFloat(m[1]);
                            }
                            if (!(price > 0) || price > 10000) continue;

                            // --- Original price fallback (conservative) ---
                            if (!original) {
                                const norm = text.replace(/\s+/g, '');
                                const nums = norm.match(/\d+\.\d{2}/g) || [];
                                for (const n of nums) {
                                    const v = parseFloat(n);
                                    if (v > price + 0.01 && v < price * 2) { original = v; break; }
                                }
                            }

                            // --- Badge ---
                            let badge = '';
                            const bm = text.match(/(\d+%\s*OFF|MEGA\s*DEAL|LOW\s*PRICES|SAVE\s*\d+%?)/i);
                            if (bm) badge = bm[1];

                            const href = a.getAttribute('href') || '';
                            const url = href.startsWith('http') ? href : 'https://www.carrefouruae.com' + href;
                            const img = card.querySelector('img');
                            const imgUrl = img ? (img.getAttribute('src') || '') : '';

                            const urlKey = url.split('?')[0];
                            const key = title.toLowerCase() + '|' + price;
                            if (seen.has(urlKey) || seen.has(key)) continue;
                            seen.add(urlKey);
                            seen.add(key);
                            results.push({ title: title.substring(0, 200), price, original, badge, url, imgUrl });
                            if (results.length >= 20) break;
                        } catch (e) { continue; }
                    }
                    return results;
                }""", query)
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

            self.logger.info(f"Extracted {len(products)} products from Carrefour")

        except Exception as e:
            self.logger.error(f"Error scraping Carrefour: {e}")
        finally:
            try:
                await page.close()
            except Exception:
                pass

        return products

    async def _dismiss_cookie_banner(self, page):
        """Dismiss the cookie-consent banner that overlays Carrefour's page.

        Left as the original pointer click on purpose: a rewrite that JS-clicked
        the OneTrust button first made every search return 0 products (the banner
        stayed up and blocked the search box), so the working behaviour wins over
        the ~3s per run it costs when the click times out.
        """
        for text in ("Continue", "Accept All", "Accept"):
            try:
                els = await page.query_selector_all(f"text={text}")
                if els:
                    await els[-1].click(timeout=3000)
                    self.logger.debug(f"Carrefour: dismissed cookie banner via '{text}'")
                    await self._human_delay(1000, 2000)
                    return
            except Exception as e:
                self.logger.debug(f"Carrefour cookie dismiss '{text}' failed: {e}")
                continue
