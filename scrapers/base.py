import asyncio
import logging
import random
import re
import time
from abc import ABC, abstractmethod
from typing import List, Optional

from playwright.async_api import BrowserContext, Page

from .models import GroceryProduct, OfferInfo, OfferType


class PlatformBlockedError(Exception):
    """A storefront answered with an anti-bot wall instead of products.

    A blocked store must never look like a store with no matches, so the
    engine reports this reason in the search errors instead of returning [].
    """


# Anti-bot walls we have actually seen, matched case-insensitively against the
# page title and the start of its text: (marker, what it means).
_BLOCK_MARKERS = (
    ("just a moment", "Cloudflare 'Just a moment…' JS challenge"),
    ("attention required", "Cloudflare 'Attention Required' block"),
    ("you have been blocked", "Cloudflare 'you have been blocked'"),
    ("access denied", "Akamai 'Access Denied'"),
    ("request unsuccessful", "Akamai 'Request unsuccessful'"),
    ("enter the characters seen in the image", "image CAPTCHA challenge"),
    ("client challenge", "CAPTCHA / JS challenge"),
    ("verify you are human", "human-verification wall"),
)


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
        # The engine sets both of these before calling scrape():
        #   deadline        — monotonic time the scraper must return by, so a
        #                     multi-phase scraper can stop early instead of
        #                     being killed and losing everything it found.
        #   partial_products — whatever was extracted so far, handed back by the
        #                     engine if the hard timeout still fires.
        self.deadline: Optional[float] = None
        self.partial_products: List[GroceryProduct] = []
        # Set by _safe_goto when the storefront served an anti-bot wall. The
        # engine reads it when a scraper comes back empty and reports it, so a
        # blocked store is never silently counted as "no matches".
        self.blocked_reason: Optional[str] = None

    # ── Deadline helpers ─────────────────────────────────────────────
    def time_left(self) -> Optional[float]:
        """Seconds until the engine deadline, or None when run standalone."""
        if self.deadline is None:
            return None
        return self.deadline - time.monotonic()

    def out_of_time(self, reserve: float = 5.0) -> bool:
        """True when fewer than *reserve* seconds are left (stop starting work)."""
        left = self.time_left()
        return left is not None and left <= reserve

    def _publish(self, products: List[GroceryProduct]) -> None:
        """Record the products extracted so far so a timeout can keep them."""
        self.partial_products = list(products)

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
            # The store printed the percentage itself ("13% OFF"), so it is a
            # reported figure — not an inferred one. Keep it as a tag so a deal
            # can be sorted and filtered without a struck-through price.
            pct = None
            m = re.search(r"(\d{1,2}(?:\.\d)?)\s*%\s*OFF", badge, re.IGNORECASE)
            if m:
                try:
                    pct = float(m.group(1))
                except ValueError:
                    pct = None
            return OfferInfo(
                offer_type=OfferType.SALE,
                badge_text=badge,
                discount_percent=pct,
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

    async def detect_block(self, page: Page, status=None) -> Optional[str]:
        """Return a human reason when the page is an anti-bot wall, else None.

        Checked on the title and the first few KB of visible text, plus the
        HTTP status. Every marker here is a wall observed on a real storefront;
        none of them is a guess about a page that renders normally.
        """
        title = ""
        text = ""
        try:
            title = await page.title()
        except Exception:
            pass
        try:
            text = await page.evaluate(
                "() => ((document.body && document.body.innerText) || '').slice(0, 4000)"
            )
        except Exception:
            pass
        blob = f"{title}\n{text}".lower()
        for marker, reason in _BLOCK_MARKERS:
            if marker in blob:
                suffix = f" (HTTP {status})" if status else ""
                return f"{reason}{suffix}"
        if status in (403, 429):
            return f"HTTP {status} — the storefront rejected the request (anti-bot)"
        return None

    async def _safe_goto(self, page: Page, url: str, timeout: int = 25000) -> bool:
        """Navigate to URL, returning False on failure or an anti-bot wall.

        On a wall it records `blocked_reason` and returns False so the scraper
        stops instead of burning its remaining seconds on a page that holds no
        products.
        """
        try:
            self.logger.debug(f"Navigating to: {url}")
            start = time.time()
            response = await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            elapsed = time.time() - start
            self.logger.debug(f"Navigation completed in {elapsed:.1f}s")
            status = response.status if response is not None else None
            reason = await self.detect_block(page, status)
            if reason:
                self.blocked_reason = reason
                self.logger.warning(
                    f"{self.platform_name}: anti-bot wall at {url} — {reason}"
                )
                return False
            # Deliberately not cleared here: one URL can be walled while the
            # next one loads, and the reason is only used when the scraper ends
            # with no products at all. The engine resets it per run.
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
                    f"(relevance={self.compute_relevance(p.title, query):.2f} < {threshold})"
                )
        return kept

    # ── Weight / volume parsing for per-unit price comparison ──────
    # Patterns like "1 kg", "500g", "2.5 L", "1ltr", "750 ml", etc.
    _WEIGHT_RE = re.compile(
        r'(\d+(?:[.,]\d+)?)\s*(kg|g|gm|grams?|kilograms?|ltr?|l|ml|cl|lit(?:er)?s?|litres?)\b',
        re.IGNORECASE,
    )
    _PACK_RE = re.compile(
        r'(\d+)\s*(?:x|×|\*)\s*(\d+(?:[.,]\d+)?)\s*(kg|g|gm|ltr?|l|ml|lit(?:er)?s?)\b',
        re.IGNORECASE,
    )
    _UNIT_MAP = {
        'kg': ('kg', 1.0),
        'kilogram': ('kg', 1.0),
        'kilograms': ('kg', 1.0),
        'g': ('kg', 0.001),
        'gm': ('kg', 0.001),
        'gram': ('kg', 0.001),
        'grams': ('kg', 0.001),
        'l': ('l', 1.0),
        'ltr': ('l', 1.0),
        'ltrs': ('l', 1.0),
        'liter': ('l', 1.0),
        'liters': ('l', 1.0),
        'litre': ('l', 1.0),
        'litres': ('l', 1.0),
        'ml': ('l', 0.001),
        'cl': ('l', 0.01),
    }

    def parse_weight_volume(self, title: str) -> tuple:
        """Extract weight/volume from a product title.

        Returns (amount, unit_type) where:
          - amount: float in base unit (kg or L)
          - unit_type: 'kg' | 'l' | None

        Handles:
          - "1 kg", "500g", "2.5 L", "750 ml"
          - "6 x 250ml" (pack of small units)
          - Titles with no weight info return (0, None)
        """
        if not title:
            return (0, None)

        # Try pack pattern first: "6 x 250ml"
        pack_match = self._PACK_RE.search(title)
        if pack_match:
            count = float(pack_match.group(1))
            amount = float(pack_match.group(2).replace(',', '.'))
            unit_key = pack_match.group(3).lower()
            unit_info = self._UNIT_MAP.get(unit_key)
            if unit_info:
                unit_type, factor = unit_info
                return (count * amount * factor, unit_type)

        # Single weight/volume pattern
        match = self._WEIGHT_RE.search(title)
        if match:
            amount = float(match.group(1).replace(',', '.'))
            unit_key = match.group(2).lower()
            unit_info = self._UNIT_MAP.get(unit_key)
            if unit_info:
                unit_type, factor = unit_info
                return (amount * factor, unit_type)

        return (0, None)

    def compute_price_per_unit(self, product) -> float:
        """Compute price per kg or per litre for a product.

        Returns 0 if the product has no parseable weight/volume.
        The returned value is in AED/kg or AED/L depending on the unit.
        """
        amount, unit_type = self.parse_weight_volume(product.title)
        # Also check the weight field if available
        if amount == 0 and product.weight:
            amount, unit_type = self.parse_weight_volume(product.weight)
        if amount <= 0 or product.price_aed <= 0:
            return 0.0
        return round(product.price_aed / amount, 2)
