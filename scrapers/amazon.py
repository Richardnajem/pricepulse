import asyncio
import re
from typing import List

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


class AmazonFreshScraper(BaseScraper):
    def __init__(self):
        super().__init__("Amazon Fresh", "https://www.amazon.ae")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products = []
        api_data = []

        async def handle_response(response):
            try:
                if response.status == 200 and "json" in response.headers.get("content-type", ""):
                    url = response.url
                    if any(kw in url for kw in ["search", "api", "catalog", "suggestions"]):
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
            # Amazon.ae grocery search — filter to grocery category
            search_url = f"{self.base_url}/s?k={query}&i=grocery"
            if not await self._safe_goto(page, search_url, timeout=40000):
                return products

            await self._human_delay(4000, 6000)
            await self._scroll_page(page, 3)
            await self._human_delay(2000, 3000)

            # Amazon grocery search results are rendered as standard search result
            # cards. We extract from the DOM directly since Amazon's API responses
            # are heavily obfuscated.
            self.logger.debug("Amazon Fresh: Extracting from DOM")
            raw_products = await page.evaluate(r"""() => {
                const results = [];
                const seen = new Set();

                // Amazon search result cards
                const cards = document.querySelectorAll(
                    '[data-component-type="s-search-result"]'
                );

                for (const card of cards) {
                    try {
                        // Title — Amazon UAE puts the full product title in an
                        // <a> with class s-line-clamp-*; the h2 only holds the
                        // brand name.  Try multiple selectors in priority order.
                        let title = '';
                        const titleSelectors = [
                            'a.s-line-clamp-4', 'a.s-line-clamp-3',
                            'h2 a span', 'h2 span a', 'h2 a',
                            'a[class*="s-line-clamp"]',
                        ];
                        for (const ts of titleSelectors) {
                            const el = card.querySelector(ts);
                            if (el) {
                                title = el.innerText.trim();
                                if (title.length > 5) break;
                            }
                        }
                        if (!title || title.length < 3) continue;

                        // Price — look for the whole-price element
                        let price = 0;
                        let original = null;

                        // Amazon UAE shows prices like "AED 9.95" or "9.95"
                        const priceWhole = card.querySelector('.a-price-whole');
                        const priceFraction = card.querySelector('.a-price-fraction');
                        if (priceWhole) {
                            const whole = priceWhole.innerText.replace(/[^0-9]/g, '');
                            const frac = priceFraction ? priceFraction.innerText.replace(/[^0-9]/g, '') : '00';
                            price = parseFloat(whole + '.' + frac);
                        }

                        // Fallback: find AED pattern in card text
                        if (!price) {
                            const cardText = card.innerText || '';
                            const priceMatch = cardText.match(/AED\s*(\d+\.?\d*)/);
                            if (priceMatch) price = parseFloat(priceMatch[1]);
                        }
                        // Fallback: look for standalone price pattern
                        if (!price) {
                            const priceEls = card.querySelectorAll('.a-price .a-offscreen, [class*="price"] .a-offscreen');
                            for (const pe of priceEls) {
                                const m = pe.innerText.match(/(\d+\.?\d*)/);
                                if (m) {
                                    price = parseFloat(m[1]);
                                    break;
                                }
                            }
                        }

                        if (!price || price <= 0 || price > 10000) continue;

                        // Original / was price
                        const wasEl = card.querySelector('.a-text-price .a-offscreen, [data-a-strike] .a-offscreen');
                        if (wasEl) {
                            const m = wasEl.innerText.match(/(\d+\.?\d*)/);
                            if (m) {
                                const wasPrice = parseFloat(m[1]);
                                if (wasPrice > price) original = wasPrice;
                            }
                        }

                        // Rating
                        let rating = null;
                        const ratingEl = card.querySelector('.a-icon-alt, [class*="a-icon-star"] .a-icon-alt');
                        if (ratingEl) {
                            const rm = ratingEl.innerText.match(/([\d.]+)\s*out/);
                            if (rm) rating = parseFloat(rm[1]);
                        }

                        // URL
                        const linkEl = card.querySelector('h2 a, a.s-line-clamp-4, a[class*="s-line-clamp"]');
                        let url = '';
                        if (linkEl) {
                            const h = linkEl.getAttribute('href') || '';
                            url = h.startsWith('http') ? h : 'https://www.amazon.ae' + h;
                        }

                        // Image
                        const imgEl = card.querySelector('img.s-image');
                        const imgUrl = imgEl ? (imgEl.src || '') : '';

                        // Badge (deal / coupon)
                        let badge = '';
                        const badgeEl = card.querySelector('[class*="s-badge-text"], [class*="deal"], .a-color-price');
                        if (badgeEl) badge = badgeEl.innerText.trim();
                        const couponEl = card.querySelector('[class*="coupon"]');
                        if (couponEl) badge = couponEl.innerText.trim();

                        const key = title.toLowerCase() + '|' + price;
                        if (seen.has(key)) continue;
                        seen.add(key);

                        results.push({
                            title: title.substring(0, 200),
                            price,
                            original,
                            rating,
                            url,
                            imgUrl,
                            badge,
                        });
                        if (results.length >= 15) break;
                    } catch (e) { continue; }
                }
                return results;
            }""")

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
                        rating=item.get("rating"),
                        search_query=query,
                    )
                )

            self.logger.info(f"Extracted {len(products)} products from Amazon Fresh")

        except Exception as e:
            self.logger.error(f"Error scraping Amazon Fresh: {e}")
        finally:
            await page.close()

        return products
