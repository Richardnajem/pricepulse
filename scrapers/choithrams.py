from typing import List
from urllib.parse import quote_plus

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


# Choithrams was rebuilt as an Angular storefront (2026): the old
# /en/search?q=… route is gone — it now answers with a "Page not found" page —
# and product tiles are `a.tile` cards. Results live at /category?search=… .
SEARCH_PATH = "/category?search={query}"

# Product cards across both the current storefront (`a.tile`) and the previous
# one (`.prd-col`), so a future-but-partial redesign still yields something.
CARD_SELECTOR = 'a.tile[href*="/product/"], .prd-col'

EXTRACT_JS = r"""() => {
    const results = [];
    const seen = new Set();
    const cards = document.querySelectorAll('a.tile[href*="/product/"], .prd-col');

    for (const card of cards) {
        try {
            const cardText = card.innerText || '';
            // Skip sold-out tiles: they carry no usable price.
            if (/out of stock|sold out|notify me/i.test(cardText)) continue;

            const anchor = card.matches('a[href]') ? card : card.querySelector('a[href]');
            const href = anchor ? (anchor.getAttribute('href') || '') : '';
            if (!href) continue;

            // Title: the tile heading (it also carries a full `title` attribute),
            // then the product image alt, then the first text line.
            let title = '';
            const heading = card.querySelector('h4[title], .product-name, [class*="product-name"]');
            if (heading) {
                title = (heading.getAttribute('title') || heading.innerText || '').trim();
            }
            if (!title) {
                const img = card.querySelector('img[alt]');
                if (img) title = (img.getAttribute('alt') || '').trim();
            }
            if (!title) {
                const lines = cardText.split('\n').map(l => l.trim())
                    .filter(l => l.length > 2 && !/^(add|save|ea|are|sau|nld|kg|d)$/i.test(l));
                title = lines[0] || '';
            }
            if (!title || title.length < 2) continue;
            if (/save to my lists|add to wishlist|add to favourite|login|sign in|register/i.test(title)) continue;

            // Price: `.price-row` holds the current price and, when discounted,
            // the struck-through original ("D 12.75  D 13.75").
            const priceRow = card.querySelector('.price-row') || card;
            const numbers = (priceRow.innerText || '').match(/\d[\d,]*\.\d{1,2}/g) || [];
            if (!numbers.length) continue;
            const price = parseFloat(numbers[0].replace(/,/g, ''));
            if (!(price > 0) || price > 10000) continue;
            let originalPrice = null;
            for (let i = 1; i < numbers.length; i++) {
                const n = parseFloat(numbers[i].replace(/,/g, ''));
                if (n > price && n <= 10000) { originalPrice = n; break; }
            }

            // Badge ("SAVE 7%", "NEW", ...)
            let badge = '';
            const badgeEl = card.querySelector('.badge-chip, [class*="badge"]');
            if (badgeEl) badge = (badgeEl.innerText || '').trim();

            const img = card.querySelector('img');
            const imageUrl = img ? (img.getAttribute('src') || img.getAttribute('data-src') || '') : '';

            const key = title.toLowerCase() + '|' + price;
            if (seen.has(key)) continue;
            seen.add(key);

            results.push({
                title: title.substring(0, 200),
                price: price,
                originalPrice: originalPrice,
                badge: badge,
                url: href.startsWith('http') ? href : 'https://www.choithrams.com' + href,
                imageUrl: imageUrl,
            });
            if (results.length >= 20) break;
        } catch (e) {
            continue;
        }
    }
    return results;
}"""


class ChoithramsScraper(BaseScraper):
    def __init__(self):
        super().__init__("Choithrams", "https://www.choithrams.com")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products: List[GroceryProduct] = []

        try:
            url = f"{self.base_url}{SEARCH_PATH.format(query=quote_plus(query))}"
            if not await self._safe_goto(page, url, timeout=35000):
                return products

            # The grid is client-rendered: wait for real tiles, not a fixed sleep.
            try:
                await page.wait_for_selector(CARD_SELECTOR, timeout=15000)
            except Exception:
                self.logger.debug("Choithrams: no product tiles appeared")

            # Lazy grid: a couple of scrolls loads the next rows.
            await self._scroll_page(page, 2)
            try:
                await page.wait_for_timeout(1200)
            except Exception:
                pass

            raw_products = await page.evaluate(EXTRACT_JS)

            for item in raw_products:
                offer = self._build_offer(
                    item["price"],
                    item.get("originalPrice"),
                    item.get("badge"),
                )
                products.append(
                    GroceryProduct(
                        platform=self.platform_name,
                        title=item["title"],
                        price_aed=item["price"],
                        original_price_aed=item.get("originalPrice"),
                        url=item.get("url"),
                        image_url=item.get("imageUrl"),
                        offer=offer,
                        search_query=query,
                    )
                )
                if len(products) >= 20:
                    break

            self.logger.info(f"Extracted {len(products)} products from Choithrams")
            self._publish(products)

        except Exception as e:
            self.logger.error(f"Error scraping Choithrams: {e}")
        finally:
            try:
                await page.close()
            except Exception:
                pass

        return products
