import asyncio
import re
from typing import List
from urllib.parse import quote_plus

from playwright.async_api import BrowserContext

from .base import BaseScraper
from .models import GroceryProduct


# Grandiose is a Magento 2 storefront. Their own search page answers "no results"
# for plenty of products that they actually sell (salmon, meat, fish, tahini …),
# while the category pages for the same items list them with prices. So the
# product grid below is read with Magento's real markup (works on both the search
# page and a category page), and a category page is used as the fallback.
_EXTRACT_CARDS_JS = r"""() => {
    const parsePrice = (el) => {
        if (!el) return 0;
        // Magento prints the amount in data-price-amount; the visible number is
        // split into .price-currency-symbol (“AED”) + .price-amount.
        const attr = el.getAttribute ? el.getAttribute('data-price-amount') : null;
        if (attr) {
            const v = parseFloat(attr);
            if (v > 0 && v < 10000) return v;
        }
        const m = (el.innerText || el.textContent || '').match(/(\d+(?:[.,]\d{1,2})?)/);
        if (!m) return 0;
        const val = parseFloat(m[1].replace(',', '.'));
        return (val > 0 && val < 10000) ? val : 0;
    };
    const out = [];
    const seen = new Set();
    const cards = Array.from(document.querySelectorAll(
        'li.item.product, [class*="product-item"]'
    ));
    for (const card of cards) {
        try {
            const link = card.querySelector('.product-item-link')
                || card.querySelector('a.product.photo[href]')
                || card.querySelector('a[href*="grandiose.ae/"]');
            let title = link ? (link.innerText || link.textContent || '').trim() : '';
            if (!title) {
                const img = card.querySelector('img[alt]');
                title = img ? (img.alt || '').trim() : '';
            }
            title = title.replace(/\s+/g, ' ');
            if (!title || title.length < 3 || title.length > 200) continue;

            let url = '';
            const hrefSrc = link ? (link.getAttribute('href') || '') : '';
            if (hrefSrc && hrefSrc !== '#') url = link.href || hrefSrc;

            // Current price first (Magento renders special-price before old-price).
            const price = parsePrice(card.querySelector('[data-price-type="finalPrice"]'))
                || parsePrice(card.querySelector('.special-price .price-amount, .price-final_price .price-amount, .price-amount, .price'));
            if (!price) continue;
            const original = parsePrice(card.querySelector('[data-price-type="oldPrice"]'))
                || parsePrice(card.querySelector('.old-price .price-amount'));

            const badgeEl = card.querySelector('.saving-percentage-badge');
            const badge = badgeEl ? (badgeEl.innerText || '').trim() : '';

            const img = card.querySelector('img.product-image-photo, img[src*="/media/catalog/product"]');
            const imgUrl = img ? (img.getAttribute('src') || img.getAttribute('data-src') || '') : '';

            const key = title.toLowerCase() + '|' + price;
            if (seen.has(key)) continue;
            seen.add(key);
            out.push({ title, price, original: original > price ? original : null,
                       badge, url, imgUrl });
            if (out.length >= 20) break;
        } catch (e) { continue; }
    }
    return out;
}"""


class GrandioseScraper(BaseScraper):
    def __init__(self):
        super().__init__("Grandiose", "https://www.grandiose.ae")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products = []

        try:
            # Grandiose is a Magento store. Go straight to its search results
            # page: driving the homepage search box landed on the same URL but
            # left whatever the homepage happened to render on screen, and the
            # card reader then reported those unrelated tiles as matches.
            search_url = f"{self.base_url}/search/?q={quote_plus(query)}"
            # A walled or slow search page is not the end of the search: the
            # category page for the same product still lists it, so fall through
            # to the category step instead of returning nothing.
            search_ok = await self._goto_past_challenge(page, search_url, timeout=30000)
            if not search_ok:
                self.logger.debug(
                    "Grandiose: search page unavailable; using category pages"
                )

            await self._human_delay(1500, 2500)

            # The product grid on the search results page. An empty grid is a
            # normal answer here (their index misses plenty of real products),
            # and whatever tiles the page does render still have to mention the
            # query to count.
            if search_ok:
                try:
                    await self._scroll_page(page, 3)
                except Exception as exc:
                    self.logger.debug(f"Grandiose scroll skipped: {exc}")
                await self._human_delay(2000, 3000)
                self.logger.debug(
                    f"Grandiose: reading the search results grid (url={page.url})"
                )
                products = self._keep_relevant(await self._read_cards(page, query), query)

            # The site's search index is incomplete (a real product can answer
            # "no results found"). Fall back to the category that holds the
            # query — e.g. "salmon" → /fish-seafood/salmon — and read its grid.
            if not products:
                products = await self._scrape_matching_categories(
                    context, query, await self._read_nav(page)
                )
                if products:
                    # The fallback found real rows even if the search page was
                    # walled; there is nothing blocked to report.
                    self.blocked_reason = None

            self.logger.info(f"Extracted {len(products)} products from Grandiose")

        except Exception as e:
            self.logger.error(f"Error scraping Grandiose: {e}")
        finally:
            await page.close()

        return products

    # ── Anti-bot challenge ──────────────────────────────────────────
    async def _wait_out_challenge(self, page, seconds: float = 20.0) -> bool:
        """Wait for the Fastly 'Client Challenge' page to solve itself.

        Grandiose fronts the whole site with a JS challenge that then loads the
        real page. Reading it as a wall (the default _safe_goto behaviour) makes
        a working storefront look blocked, which is how salmon ended up with
        zero results.
        """
        waited = 0.0
        while waited < seconds:
            try:
                title = (await page.title() or "").lower()
            except Exception:
                title = ""
            if "client challenge" not in title:
                return True
            await asyncio.sleep(0.5)
            waited += 0.5
        return False

    async def _goto_past_challenge(self, page, url: str, timeout: int = 45000) -> bool:
        """Navigate, letting the JS challenge resolve before judging the page."""
        try:
            response = await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
        except Exception as exc:
            self.logger.error(f"Navigation error for {url}: {exc}")
            return False
        if not await self._wait_out_challenge(page):
            self.blocked_reason = "JS challenge did not clear"
            self.logger.warning(f"{self.platform_name}: challenge at {url} did not clear")
            return False
        status = response.status if response is not None else None
        reason = await self.detect_block(page, status)
        if reason:
            self.blocked_reason = reason
            self.logger.warning(f"{self.platform_name}: anti-bot wall at {url} — {reason}")
            return False
        return True

    # ── Category nav ─────────────────────────────────────────────────
    async def _read_nav(self, page):
        """Collect the shop's category links plus their names."""
        try:
            return await page.evaluate(
                r"""() => {
                    const out = [];
                    const seen = new Set();
                    document.querySelectorAll('a[href]').forEach(a => {
                        const href = a.getAttribute('href') || '';
                        const text = (a.innerText || '').replace(/\s+/g, ' ').trim();
                        if (!text) return;
                        if (!/^https:\/\/www\.grandiose\.ae\/[a-z0-9-]+\/[a-z0-9-]+\/?$/.test(href)) return;
                        if (seen.has(href)) return;
                        seen.add(href);
                        out.push({ name: text, url: href });
                    });
                    return out;
                }"""
            ) or []
        except Exception:
            return []

    # ── Product grid ─────────────────────────────────────────────────
    @staticmethod
    def _query_tokens(query: str):
        return [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) >= 3]

    def _keep_relevant(self, products: List[GroceryProduct], query: str):
        """Drop rows whose title does not mention the query at all."""
        tokens = self._query_tokens(query)
        if not tokens:
            return products
        kept = [p for p in products if any(t in p.title.lower() for t in tokens)]
        return kept

    async def _read_cards(self, page, query: str, limit: int = 15) -> List[GroceryProduct]:
        """Read Magento product cards from the page currently open."""
        out: List[GroceryProduct] = []
        try:
            raw = await page.evaluate(_EXTRACT_CARDS_JS)
        except Exception as exc:
            self.logger.debug(f"Grandiose card extraction failed: {exc}")
            return out
        for item in raw or []:
            offer = self._build_offer(item["price"], item.get("original"), badge=item.get("badge"))
            out.append(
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
            if len(out) >= limit:
                break
        return out

    # ── Category fallback ────────────────────────────────────────────
    def _matching_categories(self, nav, query: str, limit: int = 3):
        """Categories whose name/slug covers the query, best match first."""
        tokens = self._query_tokens(query)
        if not tokens:
            return []
        scored = []
        for cat in nav or []:
            name = (cat.get("name") or "").lower()
            slug = (cat.get("url") or "").rstrip("/").rsplit("/", 1)[-1]
            slug = slug.replace("-", " ").lower()
            hits = sum(1 for t in tokens if t in name or t in slug)
            if hits:
                scored.append((hits, cat))
        scored.sort(key=lambda pair: -pair[0])
        out, seen = [], set()
        for _, cat in scored:
            if cat["url"] in seen:
                continue
            seen.add(cat["url"])
            out.append(cat)
            if len(out) >= limit:
                break
        return out

    async def _scrape_matching_categories(
        self, context: BrowserContext, query: str, nav
    ) -> List[GroceryProduct]:
        """Read the category pages that match the query and keep relevant rows."""
        if not nav:
            # The page we came from had no nav (e.g. an anti-bot wall); the
            # homepage still carries the full category tree.
            home = await context.new_page()
            try:
                if await self._goto_past_challenge(home, self.base_url + "/", timeout=40000):
                    await self._human_delay(800, 1500)
                    nav = await self._read_nav(home)
            except Exception as exc:
                self.logger.debug(f"Grandiose nav fallback failed: {exc}")
            finally:
                await home.close()
        categories = self._matching_categories(nav, query)
        if not categories:
            return []
        self.logger.info(
            "Grandiose: site search found nothing; checking categories "
            + ", ".join(c["name"] for c in categories)
        )
        tokens = self._query_tokens(query)
        products: List[GroceryProduct] = []
        for cat in categories:
            if self.out_of_time(reserve=8) or len(products) >= 15:
                break
            page = await context.new_page()
            try:
                if not await self._goto_past_challenge(page, cat["url"], timeout=30000):
                    continue
                await self._human_delay(1200, 2000)
                await self._scroll_page(page, 2)
                await self._human_delay(800, 1500)
                found = await self._read_cards(page, query, limit=15)
                # Keep what the category page actually lists for the query; an
                # exact category name ("Salmon") is trusted wholesale.
                exact = cat["name"].strip().lower() in query.lower() or query.lower() in cat["name"].strip().lower()
                relevant = [
                    p for p in found
                    if exact or any(t in p.title.lower() for t in tokens)
                ]
                for prod in relevant:
                    if any(p.title.lower() == prod.title.lower() and p.price_aed == prod.price_aed
                           for p in products):
                        continue
                    products.append(prod)
                    if len(products) >= 15:
                        break
                self.logger.debug(
                    f"Grandiose category '{cat['name']}': "
                    f"{len(found)} cards, {len(relevant)} relevant"
                )
            except Exception as exc:
                self.logger.debug(f"Grandiose category '{cat['name']}' failed: {exc}")
            finally:
                await page.close()
        return products
