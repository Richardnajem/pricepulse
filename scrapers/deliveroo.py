import asyncio
import re
from typing import List

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


# Deliveroo HOP storefronts open directly from a URL — no address modal, no
# location cookie. That is far more reliable than driving the homepage address
# picker (which sometimes never offers a matching suggestion, which used to
# return 0 products). The geohash is Dubai Marina, matching DEFAULT_COORDS-ish
# delivery areas; the store itself is the Choithrams HOP store.
DIRECT_STORES = (
    "https://deliveroo.ae/menu/Dubai/jbr/choithrams-deliveroo-hopaas-marina"
    "?geohash=thrnwtz91q3t&day=today&time=ASAP",
)


class DeliverooScraper(BaseScraper):
    def __init__(self):
        super().__init__("Deliveroo HOP", "https://deliveroo.ae")

    async def _open_store(self, page) -> bool:
        """Open a HOP storefront. Direct URL first, homepage discovery second."""
        for url in DIRECT_STORES:
            if self.out_of_time(reserve=20):
                return False
            if await self._safe_goto(page, url, timeout=30000):
                await self._human_delay(2500, 4000)
                title = ""
                try:
                    title = await page.title()
                except Exception:
                    pass
                if title and "page not found" not in title.lower():
                    self.logger.debug(f"Deliveroo: opened store directly ({title[:40]})")
                    return True

        # Fallback: homepage address picker + grocery links (older, flakier path).
        self.logger.debug("Deliveroo: direct store failed, trying homepage discovery")
        if not await self._safe_goto(page, f"{self.base_url}/en/", timeout=40000):
            return False
        await self._human_delay(2500, 3500)

        addr = await page.query_selector('#location-search')
        if not addr:
            return False
        try:
            await addr.click(timeout=5000)
            await self._human_delay(400, 800)
            await addr.fill("")
            await page.keyboard.type("Dubai Marina", delay=120)
            await self._human_delay(3500, 4500)

            items = await page.query_selector_all('ul li')
            clicked = False
            for item in items:
                try:
                    txt = await item.inner_text()
                    if "dubai marina" in txt.lower() and "united arab emirates" in txt.lower():
                        await item.click(timeout=3000)
                        clicked = True
                        break
                except Exception:
                    continue
            if not clicked:
                return False
            await self._human_delay(3500, 5000)
        except Exception as e:
            self.logger.debug(f"Deliveroo address selection failed: {e}")
            return False

        grocery_links = await page.evaluate("""() => {
            const anchors = document.querySelectorAll('a[href]');
            return Array.from(anchors).filter(a => {
                const href = a.getAttribute('href') || '';
                const text = (a.innerText || '').trim().toLowerCase();
                return (href.includes('hop') || href.includes('grocer') || text.includes('grocer') || text.includes('hop'));
            }).map(a => ({
                href: a.getAttribute('href') || '',
                text: (a.innerText || '').trim().substring(0, 60),
            })).slice(0, 10);
        }""")

        if not grocery_links:
            self.logger.debug("Deliveroo: no grocery links found on page")
            return False

        store_url = grocery_links[0]["href"]
        if not store_url.startswith("http"):
            store_url = f"{self.base_url}{store_url}"
        self.logger.debug(f"Deliveroo: discovered store: {store_url[:80]}")
        if not await self._safe_goto(page, store_url, timeout=40000):
            return False
        await self._human_delay(3500, 5000)
        return True

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products = []

        try:
            # Step 1-3: open a HOP storefront (direct URL, discovery as fallback)
            if not await self._open_store(page):
                return products

            # Step 4: Try to search within the store if there's a search box
            search_box = await page.query_selector('input[type="search"], input[placeholder*="search" i]')
            if search_box:
                try:
                    await search_box.click(timeout=5000)
                    await search_box.fill(query)
                    await self._human_delay(500, 1000)
                    await search_box.press("Enter")
                    await self._human_delay(3000, 5000)
                except Exception as e:
                    self.logger.debug(f"Deliveroo search failed: {e}")

            # Step 5: Scroll to load products
            await self._scroll_page(page, 3)
            await self._human_delay(2000, 3000)

            # Step 6: Extract products from DOM
            raw_products = await page.evaluate(r"""(QUERY) => {
                const results = [];
                const seen = new Set();
                const body = document.body.innerText || '';
                const lines = body.split('\n').map(l => l.trim()).filter(l => l.length > 0);
                QUERY = QUERY || '';

                for (let i = 0; i < lines.length; i++) {
                    const line = lines[i];
                    // Check if this line is a price (e.g. "AED 12.50" or "12.50")
                    const priceMatch = line.match(/AED\s*(\d+\.\d{2})/) || (/^(\d+\.\d{2})$/.test(line) ? [null, line] : null);
                    if (!priceMatch) continue;

                    const price = parseFloat(priceMatch[1]);
                    if (price <= 0 || price > 10000) continue;

                    // Look backwards for the product name
                    let name = '';
                    for (let j = i - 1; j >= Math.max(0, i - 6); j--) {
                        const candidate = lines[j];
                        if (candidate.length < 3 || candidate.length > 120) continue;
                        if (/^(AED|ADD|Qty|Remove|Total|Delivery|Service|\d+\.\d{2})$/i.test(candidate)) continue;
                        if (/^\d+$/.test(candidate)) continue;
                        name = candidate;
                        break;
                    }
                    if (!name || name.length < 3) continue;

                    // Skip non-product lines
                    if (/^(Home|Menu|Basket|Account|Login|Sign|Deliveroo|Search|Filter|Sort|View|Show|All|More)/i.test(name)) continue;

                    // Check relevance to query
                    const nameLower = name.toLowerCase();
                    const queryWords = QUERY.toLowerCase().split(/\s+/).filter(w => w.length > 2);
                    const isRelevant = queryWords.length === 0 || queryWords.some(w => nameLower.includes(w));

                    const key = name.toLowerCase() + '|' + price;
                    if (seen.has(key)) continue;
                    seen.add(key);

                    // Try to find the product URL
                    let url = '';
                    const anchors = document.querySelectorAll('a[href]');
                    for (const a of anchors) {
                        const text = (a.innerText || '').trim();
                        if (text.includes(name.substring(0, 15))) {
                            url = a.getAttribute('href') || '';
                            if (url && !url.startsWith('http')) url = 'https://deliveroo.ae' + url;
                            break;
                        }
                    }

                    results.push({
                        name: name.substring(0, 200),
                        price: price,
                        url: url,
                        relevant: isRelevant,
                    });
                    if (results.length >= 30) break;
                }

                // Prioritize relevant products
                results.sort((a, b) => (b.relevant ? 1 : 0) - (a.relevant ? 1 : 0));
                return results.slice(0, 15);
            }""", query)

            for item in raw_products:
                offer = self._build_offer(item["price"])
                products.append(
                    GroceryProduct(
                        platform=self.platform_name,
                        title=item["name"],
                        price_aed=item["price"],
                        url=item.get("url"),
                        offer=offer,
                        search_query=query,
                    )
                )

            self.logger.info(f"Extracted {len(products)} products from Deliveroo HOP")
            self._publish(products)

        except Exception as e:
            self.logger.error(f"Error scraping Deliveroo HOP: {e}")
        finally:
            try:
                await page.close()
            except Exception:
                pass

        return products
