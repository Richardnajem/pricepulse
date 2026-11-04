"""Advanced ad placement — slots, campaigns, targeting, pacing and serving.

Design
------
The app previously exposed a single "simulated ad" blob. This module replaces
that with a real placement engine:

* **Slots** — a named position on the page (header banner, in-results native,
  footer leaderboard, sidebar…), each bound to a geometry preset from
  :mod:`backend.media` so a creative can be validated and auto-resized to fit.
* **Creatives** — the actual ad, with a schedule, a rotation weight, a priority
  tier, impression caps, per-visitor frequency capping and contextual targeting.
* **Serving** — :func:`serve` picks what to show for one page view. It is
  deterministic (a rotating cursor, not a random draw), so the same page load
  always resolves the same way and tests can assert on it.
* **Honesty** — when nothing is eligible the engine returns *no ad* with a
  reason, unless a house creative is configured. It never invents a fill.

Legal posture (deliberate, not incidental)
------------------------------------------
* **Contextual targeting only.** Targeting keys are the search term, platform,
  delivery area and device class. There is no cross-site identifier, no
  interest profile and no third-party tag, so the engine stays inside
  "necessary/functional" processing rather than behavioural advertising.
* **Every creative carries a sponsorship label** which the frontend must render;
  :func:`serve` refuses to return a creative without one.
* **Consent-aware.** :func:`serve` takes :class:`ConsentState`. If consent is
  absent the slot serves only house/contextual creatives — never a paid ad — so
  the app behaves correctly before the visitor has chosen.
* **Ads.txt** authorization is emitted by :func:`ads_txt` from the configured
  publisher accounts.

State lives in ``ads_inventory.json`` (inventory) and ``ads_metrics.json``
(delivery counters) beside the other persisted config files.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from backend import media

logger = logging.getLogger("pricepulse.ads")

_ROUTE_VERSION = "1.0"

# Paths — overridable so tests can point at a scratch directory.
_ROOT = Path(__file__).resolve().parent.parent
INVENTORY_PATH = Path(os.getenv("ADS_INVENTORY_PATH", _ROOT / "ads_inventory.json"))
METRICS_PATH = Path(os.getenv("ADS_METRICS_PATH", _ROOT / "ads_metrics.json"))
# Where uploaded creatives live and are written back to. Configurable so a
# deployment can put media on a mounted volume, and so tests stay hermetic.
UPLOADS_DIR = Path(os.getenv("UPLOADS_DIR", _ROOT / "uploads"))

DEVICES = ("mobile", "tablet", "desktop")
PLACEMENTS = ("header", "results", "footer", "sidebar", "inline")
HOUSE_LABEL = "House ad"

# A creative's markup is rendered in a sandboxed frame, but there is no reason
# for it to be big: refuse an HTML creative that is clearly a bundled page.
MAX_HTML_CHARS = int(os.getenv("ADS_MAX_HTML_CHARS", "30000"))
# Delivery counters are persisted in batches — rewriting the metrics file for
# every impression made ad serving (up to six slots per page view) disk-bound.
METRICS_FLUSH_SECONDS = float(os.getenv("ADS_METRICS_FLUSH_SECONDS", "5"))
# Impressions kept in memory for reporting. Daily frequency caps use their own
# exact per-day counters, so trimming this can never loosen a cap.
MAX_IMPRESSIONS_IN_MEMORY = int(os.getenv("ADS_MAX_IMPRESSIONS", "5000"))

_lock = threading.RLock()


class InventoryError(ValueError):
    """An inventory change that would leave the engine in a broken state."""


# ── Models ─────────────────────────────────────────────────────────────────
class Targeting(BaseModel):
    """Contextual targeting — what the *page* is, never who the *visitor* is."""

    queries: list[str] = Field(default_factory=list, description="Search terms to match (substring, case-insensitive)")
    platforms: list[str] = Field(default_factory=list, description="Platform keys (noon, carrefour, …)")
    locations: list[str] = Field(default_factory=list, description="Delivery-area names")
    devices: list[str] = Field(default_factory=list, description="mobile | tablet | desktop")

    @field_validator("devices")
    @classmethod
    def _check_devices(cls, v: list[str]) -> list[str]:
        bad = [d for d in v if d not in DEVICES]
        if bad:
            raise ValueError(f"unknown device(s) {bad}; use {list(DEVICES)}")
        return v

    def matches(self, ctx: "ServeContext") -> bool:
        """True when this targeting accepts the page view. Empty list = anyone."""
        def _any(values: list[str], probe: str) -> bool:
            if not values:
                return True
            probe = (probe or "").lower()
            return any(v.lower() in probe for v in values)

        if not _any(self.queries, ctx.query):
            return False
        if self.platforms and (ctx.platform or "").lower() not in {p.lower() for p in self.platforms}:
            return False
        if not _any(self.locations, ctx.location):
            return False
        if self.devices and ctx.device not in self.devices:
            return False
        return True

    def is_targeted(self) -> bool:
        return bool(self.queries or self.platforms or self.locations or self.devices)


class Slot(BaseModel):
    """A page position that can carry a creative."""

    id: str
    label: str
    spec_id: str = Field(description="A media preset id (e.g. leaderboard) or WIDTHxHEIGHT")
    placement: Literal["header", "results", "footer", "sidebar", "inline"] = "results"
    enabled: bool = True
    breakpoints: list[str] = Field(default_factory=lambda: list(DEVICES))
    max_creatives: int = Field(default=1, ge=1, le=8)
    serve_house_when_empty: bool = True
    note: str = ""

    @field_validator("breakpoints")
    @classmethod
    def _check_bp(cls, v: list[str]) -> list[str]:
        bad = [d for d in v if d not in DEVICES]
        if bad:
            raise ValueError(f"unknown breakpoint(s) {bad}; use {list(DEVICES)}")
        return v or list(DEVICES)

    def spec(self) -> media.AdSpec:
        return media.resolve_spec(self.spec_id)

    def as_dict(self) -> dict:
        spec = self.spec()
        return {
            **self.model_dump(),
            "geometry": spec.aspect,
            "width": spec.width,
            "height": spec.height,
            "kind": spec.kind,
            "max_bytes": spec.max_bytes,
        }


class Creative(BaseModel):
    """One advertisement that can fill a slot."""

    id: str
    name: str = ""
    slot_id: str
    kind: Literal["image", "video", "html"] = "image"
    file: str = Field(default="", description="/uploads/… URL of the asset")
    html: str = Field(default="", description="for kind=html: the markup to render")
    link_url: str = ""
    headline: str = ""
    body: str = ""
    weight: int = Field(default=100, ge=1, le=1000)
    priority: int = Field(default=0, description="Higher wins. House creatives sit at 0 or below.")
    enabled: bool = True
    is_house: bool = False
    sponsorship_label: str = "Sponsored"
    starts_at: Optional[str] = None
    ends_at: Optional[str] = None
    daily_cap: Optional[int] = Field(default=None, ge=1, description="Max impressions per visitor per day")
    total_cap: Optional[int] = Field(default=None, ge=1, description="Max impressions overall")
    targeting: Targeting = Field(default_factory=Targeting)

    @field_validator("link_url", "file")
    @classmethod
    def _check_asset_url(cls, v: str) -> str:
        """Only http(s) or same-origin paths.

        A ``javascript:`` (or ``data:``) URL in an ad's link or media field
        would turn every impression into an XSS vector, so it is refused at the
        model boundary rather than only when rendering.
        """
        value = (v or "").strip()
        if not value:
            return ""
        lowered = value.lower()
        if lowered.startswith(("http://", "https://")) or value.startswith("/"):
            return value
        raise ValueError("must be an absolute http(s) URL or a path starting with '/'")

    @field_validator("html")
    @classmethod
    def _check_html_size(cls, v: str) -> str:
        if len(v or "") > MAX_HTML_CHARS:
            raise ValueError(f"markup is larger than the {MAX_HTML_CHARS} character limit")
        return v

    def label(self) -> str:
        """The disclosure that must be rendered with this creative.

        Never empty: a paid placement that somehow has no label falls back to
        "Sponsored", because serving an undisclosed advertisement is the one
        outcome the engine must make impossible.
        """
        return (self.sponsorship_label or "").strip() or ("House ad" if self.is_house else "Sponsored")

    def in_schedule(self, now: Optional[datetime] = None) -> bool:
        now = now or datetime.now(timezone.utc)
        for bound, is_start in ((self.starts_at, True), (self.ends_at, False)):
            if not bound:
                continue
            try:
                when = datetime.fromisoformat(bound.replace("Z", "+00:00"))
            except ValueError:
                logger.warning("Creative %s has an unparseable %s date: %r",
                               self.id, "start" if is_start else "end", bound)
                return False
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            if is_start and now < when:
                return False
            if not is_start and now > when:
                return False
        return True


class Inventory(BaseModel):
    """The whole ad book."""

    version: str = _ROUTE_VERSION
    enabled: bool = True
    publisher_id: str = "pp-pub-12345"
    network: str = "pricepulse"
    authorized_sellers: list[str] = Field(default_factory=list)
    slots: list[Slot] = Field(default_factory=list)
    creatives: list[Creative] = Field(default_factory=list)
    rotation_cursor: dict[str, int] = Field(default_factory=dict)
    rotation_state: dict[str, dict[str, int]] = Field(
        default_factory=dict,
        description="Per-slot smooth-weighted-round-robin counters, kept so rotation "
                    "stays evenly spread across restarts instead of clustering.",
    )
    updated_at: str = ""


class ServeContext(BaseModel):
    """What is known about one page view. Purely contextual."""

    query: str = ""
    platform: str = ""
    location: str = ""
    device: Literal["mobile", "tablet", "desktop"] = "desktop"
    consent: bool = True
    visitor: str = "anonymous"
    path: str = "/"


class Impression(BaseModel):
    ts: str
    creative_id: str
    slot_id: str
    visitor: str
    query: str = ""
    platform: str = ""
    device: str = "desktop"


# ── Persistent state ───────────────────────────────────────────────────────
def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_inventory() -> Inventory:
    """A working, honest inventory: house creatives only.

    Nothing here is a paid placement pretending to be real advertising — these
    are the app's own promotional slots, labelled as house ads.
    """
    return Inventory(
        slots=[
            Slot(id="header-banner", label="Header banner", spec_id="leaderboard",
                 placement="header", note="Below the masthead, above the search box."),
            Slot(id="results-native", label="In-results native", spec_id="large-rectangle",
                 placement="results", note="Between result cards; matches the card width."),
            Slot(id="results-inline-wide", label="Inline wide", spec_id="super-leaderboard",
                 placement="inline", breakpoints=["desktop", "tablet"],
                 note="Wide unit between result blocks; hidden on phones."),
            Slot(id="sidebar-skyscraper", label="Sidebar skyscraper", spec_id="half-page",
                 placement="sidebar", breakpoints=["desktop"],
                 note="Desktop-only rail next to the results."),
            Slot(id="mobile-anchor", label="Mobile anchor", spec_id="mobile-banner",
                 placement="footer", breakpoints=["mobile"],
                 note="Sticky 320x50 anchor on phones."),
            Slot(id="footer-leaderboard", label="Footer leaderboard", spec_id="leaderboard",
                 placement="footer", note="End of the page, under the results."),
        ],
        creatives=[
            Creative(
                id="house-avocados", name="House — Organic avocados",
                slot_id="header-banner", kind="image", is_house=True,
                headline="Special offer: 20% off organic avocados",
                file="/static/public/ads/house-avocados.jpg",
                link_url="https://example.com/avocados",
                sponsorship_label=HOUSE_LABEL,
            ),
            Creative(
                id="house-free-delivery", name="House — Free delivery",
                slot_id="footer-leaderboard", kind="image", is_house=True,
                headline="Fresh veggies and fruit delivered free",
                file="/static/public/ads/house-free-delivery.jpg",
                link_url="https://example.com/free-delivery",
                sponsorship_label=HOUSE_LABEL,
            ),
            Creative(
                id="house-price-alerts", name="House — Price alerts",
                slot_id="results-native", kind="image", is_house=True,
                headline="Track any grocery item and get told when it drops",
                file="/static/public/ads/house-price-alerts.jpg",
                link_url="https://example.com/alerts",
                sponsorship_label=HOUSE_LABEL,
            ),
            Creative(
                id="house-price-alerts-wide", name="House — Price alerts (wide)",
                slot_id="results-inline-wide", kind="image", is_house=True,
                headline="Track any grocery item and get told when the price drops",
                file="/static/public/ads/house-price-alerts-wide.jpg",
                link_url="https://example.com/alerts",
                sponsorship_label=HOUSE_LABEL,
            ),
            Creative(
                id="house-mobile-anchor", name="House — Free delivery (mobile)",
                slot_id="mobile-anchor", kind="image", is_house=True,
                headline="Free delivery on fresh produce",
                file="/static/public/ads/house-mobile-anchor.jpg",
                link_url="https://example.com/free-delivery",
                sponsorship_label=HOUSE_LABEL,
            ),
        ],
        updated_at=_now_iso(),
    )


def load_inventory() -> Inventory:
    """Read the ad book, falling back to the default on first run."""
    with _lock:
        if not INVENTORY_PATH.exists():
            inv = default_inventory()
            save_inventory(inv)
            return inv
        try:
            data = json.loads(INVENTORY_PATH.read_text(encoding="utf-8"))
            inv = Inventory(**data)
            _validate_inventory(inv)
            return inv
        except Exception as exc:
            logger.error("ads_inventory.json is unreadable (%s) — using defaults", exc)
            return default_inventory()


def _atomic_write(path: Path, text: str, attempts: int = 3) -> None:
    """Write a file through a temp file, retrying transient Windows locks.

    ``os.replace`` can fail with a sharing violation while a sync client or an
    antivirus scan briefly holds the old file; a short retry keeps a serving
    request from failing over something that resolves itself.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    last: Optional[OSError] = None
    for attempt in range(attempts):
        try:
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, path)
            return
        except OSError as exc:      # transient lock, disk pressure, …
            last = exc
            time.sleep(0.05 * (attempt + 1))
    if last is not None:
        raise last


def save_inventory(inv: Inventory) -> None:
    """Persist the ad book atomically so a crash cannot truncate it."""
    with _lock:
        inv.updated_at = _now_iso()
        _atomic_write(
            INVENTORY_PATH,
            json.dumps(inv.model_dump(), indent=2, ensure_ascii=False),
        )


def _validate_inventory(inv: Inventory) -> None:
    """Reject an ad book that would serve something broken."""
    slot_ids = {s.id for s in inv.slots}
    dupes = {s.id for s in inv.slots if [x.id for x in inv.slots].count(s.id) > 1}
    if dupes:
        raise InventoryError(f"duplicate slot id(s): {sorted(dupes)}")
    for slot in inv.slots:
        try:
            media.resolve_spec(slot.spec_id)
        except media.MediaError as exc:
            raise InventoryError(f"slot '{slot.id}': {exc}") from exc
    for cr in inv.creatives:
        if cr.slot_id not in slot_ids:
            raise InventoryError(f"creative '{cr.id}' targets unknown slot '{cr.slot_id}'")
        if cr.kind == "html" and not cr.html.strip():
            raise InventoryError(f"creative '{cr.id}' is kind=html but has no markup")
        if cr.kind != "html" and not cr.file.strip():
            raise InventoryError(f"creative '{cr.id}' has no asset file")
        if not cr.label().strip():
            raise InventoryError(f"creative '{cr.id}' has no sponsorship label — it cannot be served")
    ids = [c.id for c in inv.creatives]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise InventoryError(f"duplicate creative id(s): {sorted(dupes)}")


# ── Delivery metrics (frequency capping, reporting) ────────────────────────
class Metrics:
    """Impression/click counters with per-visitor daily capping.

    Counters are updated in memory on every delivery and written to disk in
    batches (see ``METRICS_FLUSH_SECONDS``) plus on process exit, so serving an
    ad never waits on a file write. Daily caps read an exact per-day counter
    instead of the rolling impression list, so trimming that list for memory
    can never let a campaign exceed its cap.
    """

    def __init__(self, path: Path = METRICS_PATH):
        self.path = path
        self._impressions: list[Impression] = []
        self._clicks: dict[str, int] = {}
        self._total_impressions: dict[str, int] = {}
        self._daily: dict[str, int] = {}
        self._last_flush = 0.0
        self._dirty = False
        self._load()

    @staticmethod
    def _day_key(creative_id: str, visitor: str, day: str) -> str:
        return f"{day}|{creative_id}|{(visitor or 'anonymous')[:80]}"

    @staticmethod
    def _today() -> str:
        return datetime.now(timezone.utc).date().isoformat()

    def _load(self) -> None:
        try:
            if not self.path.exists():
                return
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self._impressions = [Impression(**i) for i in data.get("impressions", [])]
            self._clicks = {k: int(v) for k, v in (data.get("clicks") or {}).items()}
            self._total_impressions = {
                k: int(v) for k, v in (data.get("totals") or {}).items()
            }
            self._daily = {k: int(v) for k, v in (data.get("daily") or {}).items()}
            self._prune_daily()
        except Exception as exc:
            logger.warning("Could not read ads_metrics.json (%s) — starting fresh", exc)

    def _prune_daily(self) -> None:
        """Drop per-day counters older than today; they can never be consulted."""
        today = self._today()
        for key in [k for k in self._daily if not k.startswith(today + "|")]:
            self._daily.pop(key, None)

    def _persist(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "impressions": [i.model_dump() for i in self._impressions[-MAX_IMPRESSIONS_IN_MEMORY:]],
                "clicks": self._clicks,
                "totals": self._total_impressions,
                "daily": self._daily,
            }
            _atomic_write(self.path, json.dumps(payload, indent=2))
            self._last_flush = time.time()
            self._dirty = False
        except Exception as exc:
            logger.warning("Could not persist ad metrics: %s", exc)

    def flush(self, force: bool = False) -> None:
        """Write pending counters now (called on process exit)."""
        with _lock:
            if self._dirty or force:
                self._persist()

    def _maybe_persist(self) -> None:
        if not self._dirty:
            return
        if time.time() - self._last_flush >= METRICS_FLUSH_SECONDS:
            self._persist()

    def record_impression(self, creative_id: str, slot_id: str, ctx: ServeContext) -> int:
        """Count one delivery; returns the creative's new total."""
        with _lock:
            visitor = ctx.visitor or "anonymous"
            self._impressions.append(Impression(
                ts=_now_iso(), creative_id=creative_id, slot_id=slot_id,
                visitor=visitor, query=ctx.query[:120],
                platform=ctx.platform, device=ctx.device,
            ))
            if len(self._impressions) > MAX_IMPRESSIONS_IN_MEMORY:
                self._impressions = self._impressions[-MAX_IMPRESSIONS_IN_MEMORY:]
            total = self._total_impressions.get(creative_id, 0) + 1
            self._total_impressions[creative_id] = total
            key = self._day_key(creative_id, visitor, self._today())
            self._daily[key] = self._daily.get(key, 0) + 1
            if len(self._daily) > 20000:      # a long-running process spans days
                self._prune_daily()
            self._dirty = True
            self._maybe_persist()
            return total

    def record_click(self, creative_id: str) -> int:
        with _lock:
            self._clicks[creative_id] = self._clicks.get(creative_id, 0) + 1
            self._dirty = True
            self._persist()   # clicks are rare — write them straight away
            return self._clicks[creative_id]

    def total_for(self, creative_id: str) -> int:
        with _lock:
            return self._total_impressions.get(creative_id, 0)

    def today_for(self, creative_id: str, visitor: str, now: Optional[datetime] = None) -> int:
        """Impressions of one creative to one visitor since UTC midnight."""
        day = (now or datetime.now(timezone.utc)).date().isoformat()
        with _lock:
            return self._daily.get(self._day_key(creative_id, visitor, day), 0)

    def summary(self, inventory: Inventory, days: int = 7) -> dict:
        """Per-creative delivery, clicks and click-through rate."""
        since = datetime.now(timezone.utc) - timedelta(days=days)
        window: dict[str, int] = {}
        with _lock:
            impressions = list(self._impressions)
        for imp in impressions:
            try:
                ts = datetime.fromisoformat(imp.ts.replace("Z", "+00:00"))
            except ValueError:
                continue
            if ts >= since:
                window[imp.creative_id] = window.get(imp.creative_id, 0) + 1

        creatives = []
        for cr in inventory.creatives:
            shown = window.get(cr.id, 0)
            clicks = self._clicks.get(cr.id, 0)
            creatives.append({
                "creative_id": cr.id,
                "name": cr.name or cr.id,
                "slot_id": cr.slot_id,
                "house": cr.is_house,
                "impressions_window": shown,
                "impressions_total": self._total_impressions.get(cr.id, 0),
                "clicks": clicks,
                "ctr": round(clicks / shown, 4) if shown else None,
                "capped": bool(cr.total_cap and self._total_impressions.get(cr.id, 0) >= cr.total_cap),
            })
        return {
            "window_days": days,
            "totals": {
                "impressions": sum(window.values()),
                "clicks": sum(self._clicks.values()),
                "creatives": len(creatives),
                "house_creatives": sum(1 for c in creatives if c["house"]),
            },
            "creatives": sorted(creatives, key=lambda c: (-c["impressions_window"], c["creative_id"])),
        }


metrics = Metrics()

# Counters are batched; make sure whatever is in memory still reaches disk when
# the process exits normally (a hard kill can lose at most a few seconds).
atexit.register(metrics.flush)


# ── Eligibility + serving ──────────────────────────────────────────────────
def _eligible(cr: Creative, slot: Slot, ctx: ServeContext, inv: Inventory) -> tuple[bool, str]:
    """Why a creative may (or may not) fill this slot on this page view."""
    if not cr.enabled:
        return False, "disabled"
    if cr.slot_id != slot.id:
        return False, "different slot"
    if not cr.in_schedule():
        return False, "out of schedule"
    if not cr.label():
        return False, "no sponsorship label"
    if cr.total_cap and metrics.total_for(cr.id) >= cr.total_cap:
        return False, "total cap reached"
    if cr.daily_cap and metrics.today_for(cr.id, ctx.visitor) >= cr.daily_cap:
        return False, "daily frequency cap reached"
    if cr.targeting.is_targeted() and not cr.targeting.matches(ctx):
        return False, "targeting mismatch"
    # Consent gate: without consent only house creatives may be served, and only
    # when they carry no targeting of their own.
    if not ctx.consent and (not cr.is_house or cr.targeting.is_targeted()):
        return False, "no advertising consent"
    return True, "eligible"


def _pick_smooth(candidates: list[Creative], state: dict[str, int]) -> Creative:
    """Smooth weighted round-robin.

    Weight is a share of the rotation: weight 300 is served three times as often
    as weight 100. Unlike a cursor-and-modulo scheme, the extra serves are spread
    *through* the rotation rather than clustered — with 300/100 the order is
    A, A, B, A, not 300 A's followed by one B, so a heavy creative cannot starve
    the others for a whole cycle.

    ``state`` is the persistent per-creative running total for this slot; it is
    mutated in place so the rotation continues where it left off across requests.
    """
    ordered = sorted(candidates, key=lambda c: c.id)   # deterministic tie-break
    total = sum(c.weight for c in ordered) or len(ordered)
    for cr in ordered:
        state[cr.id] = state.get(cr.id, 0) + cr.weight
    chosen = max(ordered, key=lambda c: (state.get(c.id, 0), -ordered.index(c)))
    state[chosen.id] = state.get(chosen.id, 0) - total
    return chosen


def serve(
    slot_id: str,
    ctx: Optional[ServeContext] = None,
    *,
    record: bool = True,
    inventory: Optional[Inventory] = None,
    persist: bool = True,
    exclude: Optional[set] = None,
) -> dict:
    """Resolve what to show in one slot for one page view.

    Returns a decision dict — always with ``filled``, ``reason`` and, when
    filled, the creative plus the label the UI must display. Recording the
    impression is opt-out so a preview request does not distort the counts.
    ``persist`` is opt-out too: :func:`serve_page` resolves every slot and then
    writes the rotation state once instead of once per slot. ``exclude`` holds
    creative ids already placed on this page, so one ad cannot appear twice.
    """
    inv = inventory or load_inventory()
    ctx = ctx or ServeContext()
    seen = exclude or set()

    if not inv.enabled:
        return {"slot_id": slot_id, "filled": False, "reason": "advertising disabled"}

    slot = next((s for s in inv.slots if s.id == slot_id), None)
    if slot is None:
        return {"slot_id": slot_id, "filled": False, "reason": f"unknown slot '{slot_id}'"}
    if not slot.enabled:
        return {"slot_id": slot_id, "filled": False, "reason": "slot disabled"}
    if ctx.device not in slot.breakpoints:
        return {"slot_id": slot_id, "filled": False, "reason": f"slot hidden on {ctx.device}"}

    in_slot = [c for c in inv.creatives if c.slot_id == slot.id]
    reasons: dict[str, int] = {}
    eligible: list[Creative] = []
    for cr in in_slot:
        if cr.id in seen:
            reasons["already shown on this page"] = reasons.get("already shown on this page", 0) + 1
            continue
        ok, why = _eligible(cr, slot, ctx, inv)
        if ok:
            eligible.append(cr)
        else:
            reasons[why] = reasons.get(why, 0) + 1

    if eligible:
        # Highest priority tier first; within the tier, rotate by weight.
        top = max(c.priority for c in eligible)
        tier = sorted([c for c in eligible if c.priority == top], key=lambda c: c.id)
        paid = [c for c in tier if not c.is_house]
        pool = paid or tier
        with _lock:
            state = inv.rotation_state.setdefault(slot.id, {})
            chosen = _pick_smooth(pool, state)
            inv.rotation_cursor[slot.id] = inv.rotation_cursor.get(slot.id, 0) + 1
            if persist:
                try:
                    save_inventory(inv)
                except OSError as exc:
                    # A disk hiccup must not take the page down; the next
                    # successful write resumes from this in-memory rotation.
                    logger.error("Could not persist rotation state (%s) — serving continued", exc)

        if record:
            metrics.record_impression(chosen.id, slot.id, ctx)
        decision = {
            "slot_id": slot.id,
            "slot_label": slot.label,
            "placement": slot.placement,
            "filled": True,
            "reason": "filled",
            "house": chosen.is_house,
            "sponsored": True,
            "sponsorship_label": chosen.label(),
            "geometry": slot.spec().aspect,
            "creative": {
                "id": chosen.id,
                "name": chosen.name,
                "kind": chosen.kind,
                "file": chosen.file,
                "html": chosen.html,
                "headline": chosen.headline,
                "body": chosen.body,
                "link_url": chosen.link_url,
            },
        }
        if reasons:
            # Report *why* the other creatives lost, even on a fill — this is
            # what makes an unexpected ad (or a missing one) diagnosable.
            decision["skipped"] = reasons
        return decision

    # Nothing eligible. House fallback only if the slot asks for it and a house
    # creative is actually configured — otherwise report the empty slot honestly.
    if slot.serve_house_when_empty:
        house = [
            c for c in in_slot
            if c.is_house and c.enabled and c.in_schedule() and c.id not in seen
        ]
        if house:
            chosen = sorted(house, key=lambda c: c.id)[0]
            if record:
                metrics.record_impression(chosen.id, slot.id, ctx)
            decision = {
                "slot_id": slot.id,
                "slot_label": slot.label,
                "placement": slot.placement,
                "filled": True,
                "reason": "house fallback",
                "house": True,
                "sponsored": True,
                "sponsorship_label": chosen.label(),
                "geometry": slot.spec().aspect,
                "creative": {
                    "id": chosen.id, "name": chosen.name, "kind": chosen.kind,
                    "file": chosen.file, "html": chosen.html,
                    "headline": chosen.headline, "body": chosen.body,
                    "link_url": chosen.link_url,
                },
            }
            if reasons:
                decision["skipped"] = reasons
            return decision

    return {
        "slot_id": slot.id,
        "slot_label": slot.label,
        "placement": slot.placement,
        "filled": False,
        "reason": "no eligible creative",
        "skipped": reasons,
        "house": False,
    }


def serve_page(ctx: ServeContext, *, record: bool = True) -> dict:
    """Resolve every enabled slot for one page view.

    One inventory load, one rotation-state write and no creative repeated
    across slots — a page view is a single consistent decision, not six
    independent ones racing over the same file.
    """
    inv = load_inventory()
    placements = []
    used: set = set()
    for slot in inv.slots:
        if not slot.enabled or ctx.device not in slot.breakpoints:
            continue
        decision = serve(slot.id, ctx, record=record, inventory=inv,
                         persist=False, exclude=used)
        if decision.get("filled") and decision.get("creative"):
            used.add(decision["creative"]["id"])
        placements.append(decision)
    if used:
        with _lock:
            try:
                save_inventory(inv)
            except OSError as exc:
                logger.error("Could not persist rotation state (%s) — serving continued", exc)
    return {
        "enabled": inv.enabled,
        "network": inv.network,
        "publisher_id": inv.publisher_id,
        "consent": ctx.consent,
        "device": ctx.device,
        "slots": [s.as_dict() for s in inv.slots],
        "placements": placements,
    }


# ── Inventory editing (the admin surface) ──────────────────────────────────
def upsert_slot(slot: Slot) -> Slot:
    """Add or replace a slot after checking its geometry is real."""
    try:
        media.resolve_spec(slot.spec_id)
    except media.MediaError as exc:
        raise InventoryError(str(exc)) from exc
    with _lock:
        inv = load_inventory()
        inv.slots = [s for s in inv.slots if s.id != slot.id] + [slot]
        _validate_inventory(inv)
        save_inventory(inv)
        logger.info("Ad slot upserted: %s (%s)", slot.id, slot.spec_id)
        return slot


def delete_slot(slot_id: str) -> bool:
    """Remove a slot and every creative that lived in it."""
    with _lock:
        inv = load_inventory()
        before = len(inv.slots)
        inv.slots = [s for s in inv.slots if s.id != slot_id]
        if len(inv.slots) == before:
            return False
        removed = [c.id for c in inv.creatives if c.slot_id == slot_id]
        inv.creatives = [c for c in inv.creatives if c.slot_id != slot_id]
        inv.rotation_cursor.pop(slot_id, None)
        inv.rotation_state.pop(slot_id, None)
        save_inventory(inv)
        logger.info("Ad slot %s deleted (with %d creative(s))", slot_id, len(removed))
        return True


def upsert_creative(creative: Creative, validate_asset: bool = True) -> dict:
    """Add or replace a creative.

    When the asset is a local upload it is checked against the slot's geometry
    and, if it does not fit, optionally resized — so a slot never receives a
    stretched or letterboxed creative.
    """
    with _lock:
        inv = load_inventory()
        slot = next((s for s in inv.slots if s.id == creative.slot_id), None)
        if slot is None:
            raise InventoryError(f"unknown slot '{creative.slot_id}'")
        if not creative.label():
            raise InventoryError("a creative needs a sponsorship label before it can be served")

        report: dict = {"resized": False}
        if not (creative.sponsorship_label or "").strip():
            # Refuse at write time: an undisclosed placement must never even
            # exist in the book, whatever label() would fall back to.
            raise InventoryError(
                "a creative needs a sponsorship label before it can be added "
                "(use 'House ad' for the site's own messages)"
            )
        if validate_asset and creative.kind != "html" and creative.file:
            local = _local_asset_path(creative.file)
            if local and local.is_file():
                check = media.validate_creative(local, slot.spec())
                report["validation"] = check
                if not check["ok"]:
                    report["needs_review"] = check["problems"]

        inv.creatives = [c for c in inv.creatives if c.id != creative.id] + [creative]
        _validate_inventory(inv)
        save_inventory(inv)
        logger.info("Ad creative upserted: %s → slot %s", creative.id, creative.slot_id)
        return {"creative": creative.model_dump(), **report}


def delete_creative(creative_id: str) -> bool:
    with _lock:
        inv = load_inventory()
        before = len(inv.creatives)
        inv.creatives = [c for c in inv.creatives if c.id != creative_id]
        if len(inv.creatives) == before:
            return False
        save_inventory(inv)
        return True


def _local_asset_path(url: str) -> Optional[Path]:
    """Map a served URL back to a file on disk, when it is one of ours."""
    if not url or url.startswith("http://") or url.startswith("https://"):
        return None
    cleaned = url.split("?", 1)[0]
    for prefix, base in (("/uploads/", UPLOADS_DIR), ("/static/", _ROOT / "frontend")):
        if cleaned.startswith(prefix):
            rel = cleaned[len(prefix):]
            candidate = (base / rel).resolve()
            if base.resolve() in candidate.parents:
                return candidate
    return None


def fit_creative(
    creative_id: str,
    spec_id: Optional[str] = None,
    mode: str = "contain",
    fmt: str = "jpeg",
    quality: int = 85,
) -> dict:
    """Resize a creative's asset to its slot geometry and repoint the creative.

    This is the "make the ad fit" action: the original upload is left untouched,
    a sized copy is written, and the creative is updated to serve the copy.
    """
    with _lock:
        inv = load_inventory()
        creative = next((c for c in inv.creatives if c.id == creative_id), None)
        if creative is None:
            raise InventoryError(f"unknown creative '{creative_id}'")
        slot = next((s for s in inv.slots if s.id == creative.slot_id), None)
        if slot is None:
            raise InventoryError(f"creative '{creative_id}' has no slot")

        src = _local_asset_path(creative.file)
        if src is None or not src.is_file():
            raise InventoryError(
                "Only creatives served from this deployment can be resized — "
                f"'{creative.file}' is remote or missing"
            )

        spec = media.resolve_spec(spec_id) if spec_id else slot.spec()
        if creative.kind == "video" or media.detect_kind(src) == "video":
            result = media.resize_video(src, spec, UPLOADS_DIR, mode=mode)
        else:
            result = media.resize_image(src, spec, UPLOADS_DIR, mode=mode,
                                        fmt=fmt, quality=quality)

        creative.file = f"/uploads/{result['file']}"
        inv.creatives = [c for c in inv.creatives if c.id != creative.id] + [creative]
        save_inventory(inv)
        logger.info("Creative %s fitted to %s (%s)", creative_id, spec.aspect, result["file"])
        return {"creative_id": creative_id, "file": creative.file, "resize": result}


def validate_creative(creative_or_url, spec: Optional[str] = None) -> dict:
    """Check a creative asset against a slot geometry without changing anything.

    Accepts a local path, or one of this deployment's served URLs
    (``/uploads/…``, ``/static/…``). A remote URL is refused: there is no file
    to measure, and guessing would defeat the purpose of a check.
    """
    source = creative_or_url
    if isinstance(source, str):
        if source.startswith(("http://", "https://")):
            raise InventoryError(
                "Only creatives served from this deployment can be validated — "
                f"'{source}' is remote"
            )
        local = _local_asset_path(source)
        if local is not None:
            source = local
    return media.validate_creative(source, spec or "leaderboard")


def reset_inventory() -> Inventory:
    """Restore the shipped defaults (house creatives only)."""
    with _lock:
        inv = default_inventory()
        save_inventory(inv)
        return inv


# ── ads.txt + config surface ───────────────────────────────────────────────
def ads_txt() -> str:
    """The IAB ads.txt authorisation file for our publisher id.

    Served at ``/ads.txt`` so buyers can verify who is allowed to sell this
    inventory. With no third-party sellers configured it declares exactly that,
    which is the honest answer rather than an empty file.
    """
    inv = load_inventory()
    lines = [
        f"# ads.txt for {inv.network} ({inv.publisher_id})",
        "# Managed by backend/ads.py — edit the inventory, not this file.",
    ]
    if not inv.authorized_sellers:
        lines.append("# No third-party sellers are authorised for this inventory.")
        lines.append("# Direct inventory only; contact the publisher to buy.")
        lines.append(f"placeholder.example.com, {inv.publisher_id}, DIRECT, # not a real seller")
    else:
        for entry in inv.authorized_sellers:
            lines.append(entry)
    return "\n".join(lines) + "\n"


def public_config(ctx: ServeContext, *, record: bool = False) -> dict:
    """Everything the frontend needs to render ads for this page view."""
    page = serve_page(ctx, record=record)
    page["capabilities"] = media.capabilities()
    return page


def admin_snapshot() -> dict:
    """The full ad book plus delivery stats — the admin panel's data source."""
    inv = load_inventory()
    return {
        "inventory": inv.model_dump(),
        "slots": [s.as_dict() for s in inv.slots],
        "creatives": [c.model_dump() for c in inv.creatives],
        "metrics": metrics.summary(inv),
        "presets": media.list_specs(),
        "capabilities": media.capabilities(),
    }


__all__ = [
    "Creative", "Impression", "Inventory", "InventoryError", "Metrics",
    "ServeContext", "Slot", "Targeting",
    "admin_snapshot", "ads_txt", "default_inventory", "delete_creative",
    "delete_slot", "fit_creative", "load_inventory", "metrics",
    "public_config", "reset_inventory", "save_inventory", "serve", "serve_page",
    "upsert_creative", "upsert_slot", "validate_creative",
]
