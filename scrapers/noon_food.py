"""
Noon Food Scraper — UAE
Searches restaurant menus for food items on Noon's food delivery platform.
"""
import asyncio
import re
from typing import List, Set

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


class NoonFoodScraper(BaseScraper):
    def __init__(self):
        super().__init__("Noon Food", "https://food.noon.com")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products: List[GroceryProduct] = []

        try:
            # Navigate to Noon Food UAE restaurant search
            search_url = f"{self.base_url}/uae-en/search/?q={query}"
            if not await self._safe_goto(page, search_url, timeout=40000):
                # Fallback: main page
                if not await self._safe_goto(page, f"{self.base_url}/uae-en/", timeout=40000):
                    self.logger.warning("Noon Food: Could not load site")
                    return products

            await self._human_delay(3000, 5000)
            await self._dismiss_popups(page)

            # If not on search page, try search box
            if "/search" not in page.url:
                search_box = await self._find_search_box(page)
                if search_box:
                    try:
                        await search_box.click(timeout=5000)
                        await self._human_delay(300, 500)
                        await search_box.fill(query)
                        await self._human_delay(800, 1200)
                        await search_box.press("Enter")
                        await self._human_delay(3000, 5000)
                    except Exception as e:
                        self.logger.debug(f"Noon Food search box failed: {e}")

            # Scroll to load results
            await self._scroll_page(page, 3)
            await self._human_delay(2000, 3000)

            # Extract restaurant items from DOM
            raw_products = await page.evaluate(r"""(QUERY) => {
                const results = [];
                const seen = new Set();
                const body = document.body.innerText || '';
                const lines = body.split('\n').map(l => l.trim()).filter(l => l.length > 0);
                QUERY = (QUERY || '').toLowerCase();

                for (let i = 0; i < lines.length; i++) {
                    const line = lines[i];

                    // Match prices
                    const priceMatch = line.match(/AED\s*(\d+\.?\d{0,2})/i)
                        || line.match(/(\d+\.?\d{0,2})\s*AED/i)
                        || (/^(\d+\.?\d{0,2})$/.test(line) ? [null, line] : null);
                    if (!priceMatch) continue;

                    const price = parseFloat(priceMatch[1]);
                    if (price <= 0 || price > 500) continue;

                    // Look backwards for item name
                    let itemName = '';
                    let restaurantName = '';
                    for (let j = i - 1; j >= Math.max(0, i - 8); j--) {
                        const candidate = lines[j];
                        if (candidate.length < 3 || candidate.length > 120) continue;
                        if (/^(AED|ADD|Qty|Order|Cart|Total|Delivery|noon|Home|Menu|Track|Service|Minimum)/i.test(candidate)) continue;
                        if (/^\d+\.?\d*$/.test(candidate)) continue;
                        if (/^(min|mins|minutes|free|delivery|open|closed)/i.test(candidate)) continue;

                        if (!itemName) {
                            itemName = candidate;
                        } else if (!restaurantName) {
                            restaurantName = candidate;
                            break;
                        }
                    }
                    if (!itemName || itemName.length < 3) continue;

                    // Relevance check
                    const nameLower = itemName.toLowerCase();
                    const queryWords = QUERY.split(/\s+/).filter(w => w.length > 2);
                    const isRelevant = queryWords.length === 0 || queryWords.some(w => nameLower.includes(w));
                    if (!isRelevant && queryWords.length > 0) continue;

                    const key = nameLower + '|' + price;
                    if (seen.has(key)) continue;
                    seen.add(key);

                    // Delivery time
                    let deliveryTime = '';
                    for (let j = i + 1; j <= Math.min(lines.length - 1, i + 4); j++) {
                        const m = lines[j].match(/(\d+)\s*-?\s*(\d*)\s*min/i);
                        if (m) { deliveryTime = m[0]; break; }
                    }

                    // URL
                    let url = '';
                    const anchors = document.querySelectorAll('a[href]');
                    for (const a of anchors) {
                        const text = (a.innerText || '').trim();
                        if (text.includes(itemName.substring(0, 15)) || text.includes(restaurantName.substring(0, 15))) {
                            const href = a.getAttribute('href') || '';
                            url = href.startsWith('http') ? href : (href.startsWith('/') ? 'https://food.noon.com' + href : '');
                            if (url) break;
                        }
                    }

                    const title = restaurantName
                        ? `${itemName} — ${restaurantName}`
                        : itemName;

                    results.push({
                        title: title.substring(0, 200),
                        price,
                        url,
                        deliveryTime,
                    });
                    if (results.length >= 20) break;
                }
                return results;
            }""", query)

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

            self.logger.info(f"Extracted {len(products)} items from Noon Food")

        except Exception as e:
            self.logger.error(f"Error scraping Noon Food: {e}")
        finally:
            await page.close()

        return products

    async def _find_search_box(self, page):
        for sel in [
            'input[placeholder*="search" i]',
            'input[placeholder*="restaurant" i]',
            'input[placeholder*="food" i]',
            'input[placeholder*="find" i]',
            'input[placeholder*="craving" i]',
            'input[type="search"]',
            'input[name="search"]',
        ]:
            try:
                box = await page.query_selector(sel)
                if box and await box.is_visible():
                    return box
            except Exception:
                continue
        return None

    async def _dismiss_popups(self, page):
        for sel in [
            'button[id*="accept"]',
            'button[class*="accept"]',
            '[role="dialog"] button[class*="close"]',
            'button[aria-label="Close"]',
        ]:
            try:
                el = await page.query_selector(sel)
                if el and await el.is_visible():
                    await el.click(timeout=2000)
                    await self._human_delay(300, 700)
                    return
            except Exception:
                continue
