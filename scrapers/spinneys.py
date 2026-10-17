import re
from typing import List

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


class SpinneysScraper(BaseScraper):
    def __init__(self):
        super().__init__("Spinneys", "https://www.spinneys.com")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products = []

        try:
            url = f"{self.base_url}/en-ae/search/?q={query}"
            if not await self._safe_goto(page, url, timeout=45000):
                return products

            # Wait for products to load
            await self._human_delay(3000, 5000)

            # Scroll to trigger lazy loading
            await self._scroll_page(page, 3)

            # Wait for product elements
            try:
                await page.wait_for_selector(".js-product-wrapper", timeout=10000)
            except Exception:
                self.logger.debug("Timed out waiting for .js-product-wrapper, proceeding anyway")

            # Extract products using JavaScript
            raw_products = await page.evaluate(r"""() => {
                const results = [];
                const seen = new Set();
                
                // Spinneys uses .js-product-wrapper.product-bx for product cards
                const cards = document.querySelectorAll('.js-product-wrapper.product-bx, .js-product-wrapper.product-slide');
                
                for (const card of cards) {
                    try {
                        // Title
                        const titleEl = card.querySelector('.product-name, [class*="product-name"]');
                        let title = titleEl ? titleEl.innerText.trim() : '';
                        if (!title) {
                            const imgEl = card.querySelector('img');
                            title = imgEl ? (imgEl.alt || '').trim() : '';
                        }
                        if (!title || title.length < 2) continue;
                        
                        // Price
                        const priceEl = card.querySelector('.product-price, .price, [class*="price"]');
                        let priceText = priceEl ? priceEl.innerText.trim() : '';
                        
                        // Parse price - look for numbers
                        let price = 0;
                        const priceMatch = priceText.match(/(\d+\.?\d*)/);
                        if (priceMatch) {
                            price = parseFloat(priceMatch[1]);
                        }
                        if (price <= 0 || price > 10000) continue;
                        
                        // Original price (strikethrough)
                        let originalPrice = null;
                        const strikeEl = card.querySelector('del, s, .old-price, [class*="strike"], [class*="old"], [class*="was"]');
                        if (strikeEl) {
                            const origMatch = strikeEl.innerText.match(/(\d+\.?\d*)/);
                            if (origMatch) {
                                const origPrice = parseFloat(origMatch[1]);
                                if (origPrice > price) originalPrice = origPrice;
                            }
                        }
                        
                        // Badge/offer
                        let badge = '';
                        const badgeEl = card.querySelector('.product-badges, [class*="badge"], [class*="offer"]');
                        if (badgeEl) {
                            badge = badgeEl.innerText.trim();
                        } else {
                            const offMatch = priceText.match(/(\d+)%\s*OFF/i);
                            if (offMatch) badge = offMatch[0];
                        }
                        
                        // URL
                        const linkEl = card.querySelector('a[href]');
                        let productUrl = '';
                        if (linkEl) {
                            const href = linkEl.getAttribute('href') || '';
                            productUrl = href.startsWith('http') ? href : 'https://www.spinneys.com' + href;
                        }
                        
                        // Image
                        const imgEl = card.querySelector('img');
                        const imageUrl = imgEl ? (imgEl.src || imgEl.getAttribute('data-src') || '') : '';
                        
                        // Deduplicate by title+price
                        const key = title.toLowerCase() + '|' + price;
                        if (seen.has(key)) continue;
                        seen.add(key);
                        
                        results.push({
                            title: title.substring(0, 200),
                            price: price,
                            originalPrice: originalPrice,
                            badge: badge,
                            url: productUrl,
                            imageUrl: imageUrl,
                        });
                        
                        if (results.length >= 20) break;
                    } catch (e) {
                        continue;
                    }
                }
                return results;
            }""")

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

            self.logger.info(f"Extracted {len(products)} products from Spinneys")

        except Exception as e:
            self.logger.error(f"Error scraping Spinneys: {e}")
        finally:
            await page.close()

        return products
