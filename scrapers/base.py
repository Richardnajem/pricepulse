import asyncio
import logging
import random
import re
import time
from abc import ABC, abstractmethod
from typing import List, Optional

from playwright.async_api import BrowserContext, Page

from .models import GroceryProduct, OfferInfo, OfferType


class ScraperLogger:
    """Centralized logging for scrapers with structured output."""

    @staticmethod
    def get_logger(platform_name: str) -> logging.Logger:
        logger = logging.getLogger(f"scraper.{platform_name.lower().replace(' ', '_')}")
        if not logger.handlers:
            handler = logging.StreamHandler()
            handler.setFormatter(
                logging.Formatter(
                    "%(asctime)s [%(name)s] %(levelname)s: %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S",
                )
            )
            logger.addHandler(handler)
            logger.setLevel(logging.DEBUG)
        return logger


class BaseScraper(ABC):
    def __init__(self, platform_name: str, base_url: str):
        self.platform_name = platform_name
        self.base_url = base_url
        self.logger = ScraperLogger.get_logger(platform_name)

    @abstractmethod
    async def scrape(self, context: BrowserContext, query: str) -> List[GroceryProduct]:
        pass

    # Currency markers that are NOT the UAE dirham. If a price string carries one
    # of these without also carrying an AED/dirham marker, it is not an AED amount.
    FOREIGN_CURRENCY_MARKERS = re.compile(
        r"(?:\$|USD|SAR|KWD|QAR|BHD|OMR|EUR|€|£|GBP|INR|₹|PKR|PHP|TRY|CNY|AUD|CAD)",
        re.IGNORECASE,
    )
    AED_MARKERS = re.compile(r"(?:AED|د\.إ|dh(?:s)?)", re.IGNORECASE)

    def _is_aed_amount(self, text: str) -> bool:
        """Return True if the text is (or is assumed to be) priced in UAE dirham.

        AED/dirham markers (AED, د.إ, dh, dhs) are accepted, even alongside a
        foreign-currency conversion (e.g. 'AED 4.25 · USD 1.16'). Bare numbers are
        assumed to be dirham. Text carrying a foreign marker WITHOUT any dirham
        marker (e.g. 'USD 5.00') is rejected.
        """
        t = text or ""
        if not self.FOREIGN_CURRENCY_MARKERS.search(t):
            return True
        return bool(self.AED_MARKERS.search(t))

    def _parse_price(self, text: str) -> float:
        """Extract a UAE-dirham price from text like 'AED 12.50', 'د.إ 12.50', '12.50'.

        Only the first plausible price number is taken (e.g. 'AED 4.25 · USD 1.16'
        yields 4.25, not a mangled concatenation). Thousands separators and
        decimal commas are handled. Returns 0.0 if the text is empty, has no
        number, or is clearly priced in a foreign currency.
        """
        if not self._is_aed_amount(text):
            return 0.0
        m = re.search(r"\d[\d,]*\.\d{1,2}", text or "") or re.search(r"\d+(?:,\d{1,2})?(?![\d,])", text or "")
        if not m:
            return 0.0
        cleaned = m.group(0)
        if "," in cleaned and "." in cleaned:
            cleaned = cleaned.replace(",", "")      # thousands separator
        elif "," in cleaned:
            cleaned = cleaned.replace(",", ".")      # decimal comma
        try:
            return float(cleaned)
        except ValueError:
            return 0.0

    def _build_offer(
        self,
        current_price: float,
        original_price: Optional[float] = None,
        badge: Optional[str] = None,
        promo_code: Optional[str] = None,
        promo_desc: Optional[str] = None,
    ) -> OfferInfo:
        """Build an OfferInfo from current and original prices."""
        if original_price and original_price > current_price:
            discount = original_price - current_price
            pct = round((discount / original_price) * 100, 1)
            return OfferInfo(
                offer_type=OfferType.DISCOUNT,
                original_price=original_price,
                discount_percent=pct,
                discount_amount=round(discount, 2),
                promo_code=promo_code,
                promo_description=promo_desc,
                badge_text=badge or f"{pct}% OFF",
                savings=round(discount, 2),
            )
        if badge:
            return OfferInfo(
                offer_type=OfferType.SALE,
                badge_text=badge,
            )
        if promo_code:
            return OfferInfo(
                offer_type=OfferType.PROMO_CODE,
                promo_code=promo_code,
                promo_description=promo_desc,
                badge_text="PROMO",
            )
        return OfferInfo(offer_type=OfferType.NONE)

    async def _human_delay(self, min_ms: int = 500, max_ms: int = 2000):
        """Random delay to mimic human behavior."""
        await asyncio.sleep(random.randint(min_ms, max_ms) / 1000)

    async def _safe_goto(self, page: Page, url: str, timeout: int = 25000) -> bool:
        """Navigate to URL with error handling."""
        try:
            self.logger.debug(f"Navigating to: {url}")
            start = time.time()
            await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            elapsed = time.time() - start
            self.logger.debug(f"Navigation completed in {elapsed:.1f}s")
            return True
        except Exception as e:
            self.logger.error(f"Navigation error for {url}: {e}")
            return False

    async def _scroll_page(self, page: Page, scrolls: int = 3):
        """Scroll page to trigger lazy loading."""
        for i in range(scrolls):
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight);")
            await asyncio.sleep(0.8)
            self.logger.debug(f"Scroll {i+1}/{scrolls} completed")

    async def _get_page_content(self, page: Page) -> str:
        """Get page HTML content for debugging."""
        try:
            return await page.content()
        except Exception as e:
            self.logger.error(f"Failed to get page content: {e}")
            return ""

    # ── Query-relevance scoring ──────────────────────────────────────
    # Common grocery filler words that should NOT count as query tokens
    _STOP_WORDS = frozenset({
        "the", "a", "an", "and", "or", "of", "in", "for", "with",
        "by", "on", "at", "to", "is", "it", "no", "not", "net",
        "per", "each", "kg", "g", "gm", "ml", "ltr", "l",
        "pcs", "pc", "pack", "piece", "pieces", "approx",
        "fresh", "frozen", "organic", "imported", "local",
        "uae", "product", "item", "new",
    })

    @staticmethod
    def _tokenize(text: str) -> list:
        """Lowercase alphanumeric tokens from *text*, length >= 2."""
        import re as _re
        return [t for t in _re.split(r"[^a-z0-9]+", text.lower()) if len(t) >= 2]

    def compute_relevance(self, product_title: str, query: str) -> float:
        """Return a 0-1 relevance score for *product_title* against *query*.

        Scoring rules:
          - Every query token found in the title contributes equally.
          - Exact whole-word matches score higher than substring matches.
          - Query tokens found in the title but also present in common grocery
            filler words ("fresh", "organic", ...) contribute less.
          - A perfect token-set match gives 1.0.

        Products scoring below 0.15 are considered irrelevant and should be
        discarded by the engine.
        """
        q_tokens = [t for t in self._tokenize(query) if t not in self._STOP_WORDS]
        if not q_tokens:
            return 1.0  # nothing meaningful to match against

        t_lower = product_title.lower()
        t_tokens = set(self._tokenize(product_title))

        score = 0.0
        for qt in q_tokens:
            if qt in t_tokens:
                # Exact whole-word match
                score += 1.0
            elif qt in t_lower:
                # Substring match (e.g. "chicken" in "chickpeas")
                score += 0.35
            else:
                # Check stem/prefix overlap (4+ chars)
                for tt in t_tokens:
                    if len(qt) >= 4 and len(tt) >= 4 and (qt.startswith(tt[:4]) or tt.startswith(qt[:4])):
                        score += 0.2
                        break

        return min(score / len(q_tokens), 1.0)

    def filter_by_relevance(
        self,
        products: list,
        query: str,
        threshold: float = 0.15,
    ) -> list:
        """Drop products whose relevance_score < *threshold*.

        Also stamps each remaining product with its computed relevance_score.
        """
        kept = []
        for p in products:
            p.relevance_score = self.compute_relevance(p.title, query)
            if p.relevance_score >= threshold:
                kept.append(p)
            else:
                self.logger.debug(
                    f"Discarded irrelevant product '{p.title[:60]}' "
                    f"(relevance={p.relevance_score:.2f} < {threshold})"
                )
        return kept
