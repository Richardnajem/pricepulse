import re
from typing import List

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


class ChoithramsScraper(BaseScraper):
    def __init__(self):
        super().__init__("Choithrams", "https://www.choithrams.com")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products = []

        try:
            # Use the working search URL
            url = f"{self.base_url}/en/search?q={query}"
            if not await self._safe_goto(page, url, timeout=30000):
                return products

            # Wait for products to load
            await self._human_delay(3000, 5000)

            # Scroll to trigger lazy loading
            await self._scroll_page(page, 3)

            # Wait for product elements
            try:
                await page.wait_for_selector(".prd-col", timeout=10000)
            except Exception:
                self.logger.debug("Timed out waiting for .prd-col, proceeding anyway")

            # Extract products using JavaScript
            raw_products = await page.evaluate(r"""() => {
                const results = [];
                const seen = new Set();
                
                // Choithrams uses .prd-col for product cards
                const cards = document.querySelectorAll('.prd-col');
                
                for (const card of cards) {
                    try {
                        // Only real product cards link somewhere
                        const linkEl = card.querySelector('a[href]');
                        if (!linkEl) continue;
                        // Title: dedicated name selectors first, then the last
                        // real text line (product names sit at the end of the
                        // card), then the product-link image alt as a last resort.
                        let title = '';
                        const titleEl = card.querySelector('.name, .product-name, [class*="product-name"], h2, h3, h4, [class*="name"]');
                        if (titleEl) title = titleEl.innerText.trim();
                        if (!title || title.length < 2) {
                            const lines = (card.innerText || '').split(String.fromCharCode(10)).map(l => l.trim()).filter(l => l.length > 3);
                            const skipLine = /save to my lists|create a new list|^each$|add to favourite|add to favorites/i;
                            for (let i = lines.length - 1; i >= 0; i--) {
                                if (!skipLine.test(lines[i])) { title = lines[i]; break; }
                            }
                        }
                        if (!title || title.length < 2) {
                            const prodImg = linkEl.querySelector('img') || card.querySelector('img');
                            if (prodImg) title = (prodImg.alt || '').trim();
                        }
                        if (!title || title.length < 2) continue;
                        // Skip UI widgets that aren't products
                        if (/save to my lists|add to wishlist|add to favourite|add to favorites|login|sign in|register|create account/i.test(title)) continue;
                        
                        // Price - uses .price class
                        const priceEl = card.querySelector('.price, [class*="price"]');
                        let priceText = priceEl ? priceEl.innerText.trim() : '';
                        
                        // Parse price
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
                        const badgeEl = card.querySelector('[class*="badge"], [class*="offer"], [class*="promo"]');
                        if (badgeEl) {
                            badge = badgeEl.innerText.trim();
                        } else {
                            // Check for discount text in the card
                            const cardText = card.innerText;
                            const offMatch = cardText.match(/(\d+)%\s*OFF/i);
                            if (offMatch) badge = offMatch[0];
                        }
                        
                        // URL
                        const productAnchor = card.querySelector('a[href]');
                        let productUrl = '';
                        if (productAnchor) {
                            const href = productAnchor.getAttribute('href') || '';
                            productUrl = href.startsWith('http') ? href : 'https://www.choithrams.com' + href;
                        }
                        
                        // Image
                        const imageEl = card.querySelector('img');
                        const imageUrl = imageEl ? (imageEl.src || imageEl.getAttribute('data-src') || '') : '';
                        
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

            self.logger.info(f"Extracted {len(products)} products from Choithrams")

        except Exception as e:
            self.logger.error(f"Error scraping Choithrams: {e}")
        finally:
            await page.close()

        return products
