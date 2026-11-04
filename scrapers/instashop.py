"""Instashop — UAE quick-commerce marketplace.

Instashop is an aggregator: one query fans out across the supermarkets it
partners with, so a single search can legitimately return several vendors'
rows. Its web app is a SPA whose grid is hydrated from JSON, so the primary
strategy here is to intercept those JSON responses and walk them for
product-shaped objects; the DOM pass is only a fallback for pages that render
without a usable payload.

Like every other scraper in this package it never invents a price: a row with
no parseable AED amount is dropped, and a page that yields nothing returns an
empty list so the engine can report the platform as empty rather than wrong.
"""

from __future__ import annotations

import re
import json
from typing import Any, List, Optional
from urllib.parse import quote_plus

from playwright.async_api import BrowserContext, Page

from .base import BaseScraper
from .models import GroceryProduct

# Field names that appear in Instashop's JSON payloads. The walker accepts any
# of these so a small rename upstream does not silently empty the platform.
TITLE_KEYS = ("name", "title", "productName", "product_name", "displayName")
PRICE_KEYS = (
    "price", "salePrice", "sale_price", "priceValue", "unitPrice",
    "currentPrice", "current_price", "finalPrice", "final_price",
)
ORIGINAL_KEYS = (
    "originalPrice", "original_price", "compareAtPrice", "compare_at_price",
    "oldPrice", "old_price", "listPrice", "list_price",
)
IMAGE_KEYS = ("image", "imageUrl", "image_url", "thumbnail", "photo", "img")
URL_KEYS = ("slug", "url", "link", "productUrl", "product_url", "href")
BADGE_KEYS = ("promotionLabel", "promotion_label", "badge", "discountLabel", "label")

# Entry points, tried in order until one yields rows. Instashop has changed its
# search route more than once, so a template that 404s must not end the scrape.
SEARCH_PATHS = (
    "/en-ae/search?q={q}",
    "/en-ae/search?query={q}",
    "/en-ae/?q={q}",
)

MAX_PER_QUERY = 20


class InstashopScraper(BaseScraper):
    def __init__(self):
        super().__init__("Instashop", "https://instashop.com")

    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        page = await context.new_page()
        products: List[GroceryProduct] = []
        payloads: List[Any] = []

        async def handle_response(response):
            try:
                if response.status != 200:
                    return
                content_type = response.headers.get("content-type") or ""
                if "json" not in content_type:
                    return
                url = response.url.lower()
                if not any(
                    key in url
                    for key in ("search", "product", "catalog", "listing", "store", "query")
                ):
                    return
                payloads.append(await response.json())
            except Exception:
                pass

        page.on("response", handle_response)

        try:
            for template in SEARCH_PATHS:
                if self.out_of_time(reserve=12):
                    self.logger.debug("Instashop: out of time before trying another entry point")
                    break

                url = self.base_url + template.format(q=quote_plus(query))
                if not await self._safe_goto(page, url, timeout=40000):
                    continue

                await self._dismiss_overlays(page)
                await self._human_delay(2500, 4000)
                await self._scroll_page(page, 2)

                rows = self._rows_from_payloads(payloads)
                if not rows:
                    rows = await self._rows_from_embedded_state(page)
                if not rows:
                    rows = await self._rows_from_dom(page)
                if not rows:
                    self.logger.debug(f"Instashop: no rows from {template}, trying next route")
                    continue

                products = self._to_products(rows, query)
                self._publish(products)
                self.logger.debug(f"Instashop: {len(rows)} rows from {template}")
                break

            self.logger.info(f"Extracted {len(products)} products from Instashop")

        except Exception as exc:
            self.logger.error(f"Error scraping Instashop: {exc}")
        finally:
            try:
                await page.close()
            except Exception:
                pass

        return products

    # ── Page preparation ────────────────────────────────────────────
    async def _dismiss_overlays(self, page: Page) -> None:
        """Hide cookie, app-install and address overlays that cover the grid."""
        try:
            await page.evaluate(
                """() => {
                    const sel = '[role="dialog"], [class*="modal"], [class*="overlay"], '
                              + '[class*="cookie"], [class*="popup"]';
                    document.querySelectorAll(sel).forEach(el => {
                        if (el && el.style) el.style.display = 'none';
                    });
                }"""
            )
        except Exception:
            pass

    # ── Payload walking ─────────────────────────────────────────────
    @staticmethod
    def _iter_nodes(obj: Any, depth: int = 0):
        """Yield every dict nested in *obj*, bounded in depth and size."""
        if depth > 8:
            return
        if isinstance(obj, dict):
            yield obj
            for value in obj.values():
                yield from InstashopScraper._iter_nodes(value, depth + 1)
        elif isinstance(obj, list):
            for item in obj[:400]:
                yield from InstashopScraper._iter_nodes(item, depth + 1)

    def _rows_from_payloads(self, payloads: List[Any]) -> List[dict]:
        rows: List[dict] = []
        seen = set()
        for payload in payloads:
            for node in self._iter_nodes(payload):
                row = self._row_from_node(node)
                if not row:
                    continue
                key = (row["title"].lower(), row["price"])
                if key in seen:
                    continue
                seen.add(key)
                rows.append(row)
        return rows[: MAX_PER_QUERY * 2]

    def _row_from_node(self, node: Any) -> Optional[dict]:
        if not isinstance(node, dict):
            return None

        title = ""
        for key in TITLE_KEYS:
            value = node.get(key)
            if isinstance(value, str) and len(value.strip()) >= 2:
                title = value.strip()
                break
        if not title:
            return None

        price = 0.0
        for key in PRICE_KEYS:
            value = node.get(key)
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)) and value > 0:
                price = float(value)
                break
            if isinstance(value, str):
                price = self._parse_price(value)
                if price > 0:
                    break
        if price <= 0 or price > 10000:
            return None

        original = None
        for key in ORIGINAL_KEYS:
            value = node.get(key)
            if isinstance(value, (int, float)) and 0 < float(value) > price:
                original = float(value)
                break
            if isinstance(value, str):
                parsed = self._parse_price(value)
                if parsed > price:
                    original = parsed
                    break

        image = ""
        for key in IMAGE_KEYS:
            value = node.get(key)
            if isinstance(value, str) and value.startswith(("http://", "https://")):
                image = value
                break
            if isinstance(value, dict):
                for sub in ("large", "medium", "url", "src"):
                    if isinstance(value.get(sub), str) and value[sub]:
                        image = value[sub]
                        break
                if image:
                    break

        url = ""
        for key in URL_KEYS:
            value = node.get(key)
            if isinstance(value, str) and value:
                if value.startswith("http"):
                    url = value
                elif value.startswith("/"):
                    url = self.base_url + value
                break

        badge = ""
        for key in BADGE_KEYS:
            value = node.get(key)
            if isinstance(value, str) and value.strip():
                badge = value.strip()[:40]
                break

        return {
            "title": title[:200],
            "price": price,
            "original": original,
            "image": image,
            "url": url,
            "badge": badge,
        }

    # ── Server-rendered state fallback ──────────────────────────────
    async def _rows_from_embedded_state(self, page: Page) -> List[dict]:
        """Parse the page's own hydration blob when the XHR listener missed it.

        A Next.js/Nuxt storefront often ships the first result page as embedded
        JSON (``__NEXT_DATA__``, ``__INITIAL_STATE__``, ``__PRELOADED_STATE__``)
        without a fetch this scraper can observe, so it is read directly.
        """
        try:
            blobs = await page.evaluate(
                r"""() => {
                    const out = [];
                    const next = document.querySelector('script#__NEXT_DATA__');
                    if (next && next.textContent) out.push(next.textContent);
                    for (const key of ['__INITIAL_STATE__', '__PRELOADED_STATE__', '__NUXT__']) {
                        try {
                            if (window[key]) out.push(JSON.stringify(window[key]));
                        } catch (e) { /* circular graph */ }
                    }
                    return out;
                }"""
            )
        except Exception as exc:
            self.logger.debug(f"Instashop: embedded state read failed: {exc}")
            return []

        rows: List[dict] = []
        for blob in blobs or []:
            try:
                rows.extend(self._rows_from_payloads([json.loads(blob)]))
            except Exception:
                continue
        return rows

    # ── DOM fallback ────────────────────────────────────────────────
    async def _rows_from_dom(self, page: Page) -> List[dict]:
        try:
            return await page.evaluate(
                r"""() => {
                    const out = [];
                    const seen = new Set();
                    const cards = document.querySelectorAll(
                        '[data-testid*="product" i], [class*="product-card" i], '
                        + '[class*="ProductCard"], [class*="product-item" i]'
                    );
                    for (const card of cards) {
                        const text = (card.innerText || '').trim();
                        if (!text) continue;
                        const m = text.match(/(?:AED|د\.إ)\s*(\d+(?:[.,]\d{1,2})?)/i)
                            || text.match(/(\d+[.,]\d{2})/);
                        if (!m) continue;
                        const price = parseFloat(m[1].replace(',', '.'));
                        if (!(price > 0) || price > 10000) continue;

                        const img = card.querySelector('img');
                        const firstLine = (text.split('\n')[0] || '').trim();
                        const title = ((img && img.alt) ? img.alt : firstLine).trim();
                        if (title.length < 2) continue;

                        const key = title.toLowerCase() + '|' + price;
                        if (seen.has(key)) continue;
                        seen.add(key);

                        const link = card.querySelector('a[href]');
                        out.push({
                            title: title.slice(0, 200),
                            price: price,
                            original: null,
                            image: img ? (img.src || '') : '',
                            url: link ? link.href : '',
                            badge: ''
                        });
                        if (out.length >= 40) break;
                    }
                    return out;
                }"""
            )
        except Exception as exc:
            self.logger.debug(f"Instashop: DOM pass failed: {exc}")
            return []

    # ── Assembly ────────────────────────────────────────────────────
    def _to_products(self, rows: List[dict], query: str) -> List[GroceryProduct]:
        products: List[GroceryProduct] = []
        for row in rows:
            price = float(row.get("price") or 0)
            if price <= 0:
                continue
            products.append(
                GroceryProduct(
                    platform=self.platform_name,
                    title=row["title"],
                    price_aed=round(price, 2),
                    original_price_aed=row.get("original"),
                    url=row.get("url") or None,
                    image_url=row.get("image") or None,
                    offer=self._build_offer(price, row.get("original"), row.get("badge") or None),
                    search_query=query,
                )
            )
            if len(products) >= MAX_PER_QUERY:
                break
        return products
