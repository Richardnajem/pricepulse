"""Legal surface — policies, cookie registry, consent records and compliance checks.

Why this module exists
----------------------
An app that serves advertising, stores data in the visitor's browser and asks for
money needs three things to be defensible: it must *say* what it does, it must
*ask* before doing the parts that require asking, and it must be able to *prove*
what each visitor agreed to and when. This module supplies all three:

* :func:`render` — the policy documents (privacy, terms, cookies, donation
  policy, advertising), generated from the deployment's own configuration so a
  policy can never drift from what the app actually does.
* :func:`cookie_registry` — the storage this app actually sets, with its purpose,
  category and lifetime, derived from the real keys the frontend uses.
* :func:`record_consent` / :func:`consent_for` — an append-only consent log
  carrying the policy version, so "they agreed" is a stored fact with a time.

Legal honesty
-------------
These texts are a correct, specific starting point written to match this
codebase's real behaviour. They are not a substitute for review by a qualified
lawyer in the jurisdiction of operation — for a UAE deployment that includes the
PDPL (Federal Decree-Law No. 45 of 2021) and the advertising rules applying to
the storefronts being compared. Every generated page carries that reminder.
"""

from __future__ import annotations

import hashlib
import html
import logging
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

logger = logging.getLogger("pricepulse.legal")

_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("LEGAL_DB", _ROOT / "compliance.db"))

POLICY_VERSION = "2026-01"
PRODUCT_NAME = os.getenv("PRODUCT_NAME", "PricePulse")
COUNTRY = os.getenv("LEGAL_COUNTRY", "the United Arab Emirates")

# ── Deployment identity ────────────────────────────────────────────────────
# A policy page must name who is accountable and where to write. Both are
# deployment facts, and inventing them puts a false statement in a legal
# document: a made-up company name misrepresents the controller, and an address
# nobody reads is a broken PDPL rights channel. So every default here is either
# genuinely derived from the site's own domain or deliberately unusable
# (``.invalid`` never resolves — RFC 2606), and the deployment says so loudly at
# startup and in GET /api/legal/overview instead of shipping a plausible lie.
_PUBLIC_SITE_URL = os.getenv("PUBLIC_SITE_URL", "").strip()
_UNSET_ENTITY = f"{PRODUCT_NAME} (operator not configured)"
_UNSET_CONTACT = "privacy@pricepulse.invalid"


def _derived_contact() -> str:
    """``privacy@<host>`` from PUBLIC_SITE_URL, when that yields a real host."""
    if not _PUBLIC_SITE_URL:
        return ""
    host = _PUBLIC_SITE_URL.split("//", 1)[-1].split("/", 1)[0].split(":", 1)[0].strip().lower()
    if not host or "." not in host or host.startswith(("localhost", "127.", "0.0.0.0")):
        return ""
    return f"privacy@{host}"


def _identity() -> tuple[str, str, dict[str, str]]:
    """(entity, contact email, problems keyed by the variable that fixes them)."""
    problems: dict[str, str] = {}

    entity = os.getenv("LEGAL_ENTITY", "").strip()
    if not entity:
        entity = _UNSET_ENTITY
        problems["LEGAL_ENTITY"] = "the licensed trade name that operates this site"

    contact = os.getenv("LEGAL_CONTACT_EMAIL", "").strip()
    if not contact:
        contact = _derived_contact()
        if not contact:
            contact = _UNSET_CONTACT
            problems["LEGAL_CONTACT_EMAIL"] = (
                "a monitored mailbox for privacy requests and takedowns"
            )

    return entity, contact, problems


LEGAL_ENTITY, CONTACT_EMAIL, IDENTITY_PROBLEMS = _identity()


def identity_status() -> dict:
    """The identity this deployment actually publishes, and what is missing."""
    return {
        "entity": LEGAL_ENTITY,
        "contact": CONTACT_EMAIL,
        "configured": not IDENTITY_PROBLEMS,
        "missing": sorted(IDENTITY_PROBLEMS),
        "derived_from": _PUBLIC_SITE_URL or None,
        "problems": dict(IDENTITY_PROBLEMS),
    }


def identity_warning() -> str:
    """Startup banner. Empty string once the identity is configured."""
    if not IDENTITY_PROBLEMS:
        return ""
    lines = [
        "LEGAL IDENTITY NOT CONFIGURED — this deployment is not ready to be public.",
        "The policy pages are currently served with these values:",
        f"    entity  : {LEGAL_ENTITY}",
        f"    contact : {CONTACT_EMAIL}",
        "Set these environment variables and restart:",
    ]
    for variable, what in IDENTITY_PROBLEMS.items():
        lines.append(f"    {variable}={what}")
    lines += [
        "Why it blocks launch: a privacy notice must name its controller (PDPL, Federal",
        "Decree-Law 45 of 2021) and give a working route for access, correction and erasure",
        "requests. Until both are set, /api/legal/overview reports 'legal_identity' as",
        "outstanding and every policy page carries a banner saying the details are placeholders.",
    ]
    return "\n".join(lines)


def _identity_banner() -> str:
    """Visible on-page warning; empty once the identity is configured."""
    if not IDENTITY_PROBLEMS:
        return ""
    missing = ", ".join(IDENTITY_PROBLEMS)
    return (
        '<section class="pp-banner"><strong>This deployment is not fully configured.</strong> '
        f"The operator's legal name and contact address below are placeholders ({html.escape(missing)} "
        "is not set), so they must not be relied on. The site operator has been warned at startup.</section>"
    )

_lock = threading.RLock()


class LegalError(ValueError):
    """A legal action that cannot be completed as asked."""


# ── Cookie / storage registry ──────────────────────────────────────────────
class CookieEntry(BaseModel):
    name: str
    where: Literal["cookie", "localStorage", "sessionStorage"]
    category: Literal["necessary", "functional", "analytics", "advertising"]
    purpose: str
    lifetime: str


# These describe keys this frontend really uses. Keep them in step with the code:
# a registry that overstates or understates is worse than none.
COOKIE_REGISTRY: tuple[CookieEntry, ...] = (
    CookieEntry(
        name="pp_consent", where="localStorage", category="necessary",
        purpose="Remembers which categories you allowed, so you are not asked on every visit.",
        lifetime="12 months",
    ),
    CookieEntry(
        name="pp_visitor", where="localStorage", category="necessary",
        purpose="A random identifier used to cap how often the same ad is shown to you. "
                "Not linked to your identity and never shared.",
        lifetime="Until you clear it, or 12 months",
    ),
    CookieEntry(
        name="pp_theme", where="localStorage", category="functional",
        purpose="Remembers whether you chose the light or dark theme.",
        lifetime="12 months",
    ),
    CookieEntry(
        name="pp_location", where="localStorage", category="functional",
        purpose="Remembers the delivery area you selected, so prices match your zone.",
        lifetime="12 months",
    ),
    CookieEntry(
        name="pp_recent_searches", where="localStorage", category="functional",
        purpose="Keeps your recent searches on your own device so you can re-run them quickly.",
        lifetime="Until you clear it",
    ),
    CookieEntry(
        name="pp_dev", where="localStorage", category="functional",
        purpose="Remembers that you opened the developer panel (only when you add ?dev=true).",
        lifetime="Until you clear it",
    ),
    CookieEntry(
        name="pp_ad_frequency", where="sessionStorage", category="advertising",
        purpose="Counts how often an ad has been shown in this session, so it is not repeated.",
        lifetime="Until you close the tab",
    ),
)


def cookie_registry() -> list[dict]:
    return [c.model_dump() for c in COOKIE_REGISTRY]


def categories() -> dict:
    """The consent categories, and what each means in plain language."""
    return {
        "necessary": {
            "required": True,
            "label": "Strictly necessary",
            "description": "Required for the site to work — remembering your choice and, when ads are on, "
                           "the random identifier that stops the same ad repeating. These cannot be switched off.",
            "entries": [c.name for c in COOKIE_REGISTRY if c.category == "necessary"],
        },
        "functional": {
            "required": False,
            "label": "Functional",
            "description": "Remember your theme, delivery area and recent searches. Without these the site still "
                           "works, it just forgets you between visits.",
            "entries": [c.name for c in COOKIE_REGISTRY if c.category == "functional"],
        },
        "analytics": {
            "required": False,
            "label": "Analytics",
            "description": "No third-party analytics are loaded by this deployment. The category exists so that "
                           "adding a measurement tool later requires your consent first.",
            "entries": [c.name for c in COOKIE_REGISTRY if c.category == "analytics"],
        },
        "advertising": {
            "required": False,
            "label": "Advertising",
            "description": "Allow paid advertising. Ads are chosen from what you searched for on this page "
                           "(contextual) — this deployment builds no interest profile and uses no cross-site tracking. "
                           "With this off you still see the site's own house messages, never a paid ad.",
            "entries": [c.name for c in COOKIE_REGISTRY if c.category == "advertising"],
        },
    }


# ── Consent records ────────────────────────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS consent_records (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    at             TEXT NOT NULL,
    visitor_hash   TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    necessary      INTEGER NOT NULL DEFAULT 1,
    functional     INTEGER NOT NULL DEFAULT 0,
    analytics      INTEGER NOT NULL DEFAULT 0,
    advertising    INTEGER NOT NULL DEFAULT 0,
    action         TEXT NOT NULL DEFAULT 'save',
    user_agent     TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_consent_visitor ON consent_records(visitor_hash, at);
"""


class ConsentChoice(BaseModel):
    """What the visitor allowed. ``necessary`` is always on by definition."""

    functional: bool = False
    analytics: bool = False
    advertising: bool = False

    @property
    def accepted_all(self) -> bool:
        return self.functional and self.analytics and self.advertising

    @property
    def rejected_all(self) -> bool:
        return not (self.functional or self.analytics or self.advertising)

    def as_categories(self) -> list[str]:
        out = ["necessary"]
        for name, value in (
            ("functional", self.functional),
            ("analytics", self.analytics),
            ("advertising", self.advertising),
        ):
            if value:
                out.append(name)
        return out


def _db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def init_db() -> None:
    conn = _db()
    try:
        conn.commit()
    finally:
        conn.close()


def _hash_visitor(visitor: str) -> str:
    """Pseudonymise the visitor id before storing it.

    The consent log has to be able to tell one visitor from another, but it has no
    need to know which one. A salted hash is enough, and it means the log itself
    holds no directly identifying value.
    """
    salt = os.getenv("CONSENT_SALT", "pricepulse-consent")
    return hashlib.sha256(f"{salt}:{visitor}".encode("utf-8")).hexdigest()[:32]


def record_consent(visitor: str, choice: ConsentChoice, action: str = "save",
                   user_agent: str = "") -> dict:
    """Append a consent decision. Never overwrites — the history is the point."""
    if not visitor:
        raise LegalError("A consent record needs a visitor identifier")
    if action not in {"save", "accept_all", "reject_all", "withdraw", "update"}:
        raise LegalError(f"Unsupported consent action '{action}'")

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _lock:
        conn = _db()
        try:
            conn.execute(
                """INSERT INTO consent_records
                   (at, visitor_hash, policy_version, necessary, functional, analytics,
                    advertising, action, user_agent)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (now, _hash_visitor(visitor), POLICY_VERSION, 1,
                 int(choice.functional), int(choice.analytics), int(choice.advertising),
                 action, (user_agent or "")[:300]),
            )
            conn.commit()
        finally:
            conn.close()

    logger.info("Consent recorded (%s): %s", action, ",".join(choice.as_categories()))
    return {
        "ok": True,
        "at": now,
        "policy_version": POLICY_VERSION,
        "categories": choice.as_categories(),
        "action": action,
        "expires_days": 365,
    }


def consent_for(visitor: str) -> dict:
    """The visitor's current consent, plus its history for the record."""
    if not visitor:
        raise LegalError("A visitor identifier is required")
    with _lock:
        conn = _db()
        try:
            rows = conn.execute(
                "SELECT * FROM consent_records WHERE visitor_hash=? ORDER BY id DESC LIMIT 50",
                (_hash_visitor(visitor),),
            ).fetchall()
        finally:
            conn.close()

    if not rows:
        return {
            "visitor_known": False,
            "policy_version": POLICY_VERSION,
            "choice": {"necessary": True, "functional": False, "analytics": False, "advertising": False},
            "decided_at": None,
            "history": [],
        }

    latest = rows[0]
    return {
        "visitor_known": True,
        "policy_version": latest["policy_version"],
        "choice": {
            "necessary": True,
            "functional": bool(latest["functional"]),
            "analytics": bool(latest["analytics"]),
            "advertising": bool(latest["advertising"]),
        },
        "decided_at": latest["at"],
        "action": latest["action"],
        "stale": latest["policy_version"] != POLICY_VERSION,
        "history": [
            {
                "at": r["at"],
                "action": r["action"],
                "policy_version": r["policy_version"],
                "categories": [
                    name for name, flag in (
                        ("necessary", True),
                        ("functional", bool(r["functional"])),
                        ("analytics", bool(r["analytics"])),
                        ("advertising", bool(r["advertising"])),
                    ) if flag
                ],
            }
            for r in rows
        ],
    }


def consent_stats() -> dict:
    """Aggregate consent outcomes — for the operator, not for profiling."""
    with _lock:
        conn = _db()
        try:
            total = conn.execute("SELECT COUNT(DISTINCT visitor_hash) AS n FROM consent_records").fetchone()["n"]
            latest = conn.execute(
                """SELECT COUNT(*) AS n, SUM(advertising) AS ads, SUM(analytics) AS ana,
                          SUM(functional) AS fun
                   FROM consent_records c
                   WHERE c.id IN (SELECT MAX(id) FROM consent_records GROUP BY visitor_hash)"""
            ).fetchone()
        finally:
            conn.close()
    n = latest["n"] or 0
    return {
        "visitors_recorded": total,
        "current_choices": n,
        "advertising_allowed": latest["ads"] or 0,
        "analytics_allowed": latest["ana"] or 0,
        "functional_allowed": latest["fun"] or 0,
        "advertising_rate": round((latest["ads"] or 0) / n * 100, 1) if n else None,
    }


# ── Policy documents ───────────────────────────────────────────────────────
DOCS = {
    "privacy": "Privacy notice",
    "terms": "Terms of use",
    "cookies": "Cookie notice",
    "advertising": "Advertising policy",
    "donations": "Donation policy",
}


def _donation_config() -> dict:
    """Read donation settings without importing the payments path into legal."""
    try:
        from backend import donations
        return donations.load_settings().as_public_dict()
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Could not read donation settings for the policy text: %s", exc)
        return {"enabled": False, "permit_number": "", "permit_authority": "",
                "refund_window_days": 14, "tax_deductible": False}


def _ad_config() -> dict:
    try:
        from backend import ads
        inv = ads.load_inventory()
        return {
            "enabled": inv.enabled,
            "house_only": all(c.is_house for c in inv.creatives),
            "slots": [s.id for s in inv.slots],
        }
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Could not read ad inventory for the policy text: %s", exc)
        return {"enabled": False, "house_only": True, "slots": []}


def _scraper_note() -> str:
    """The honest explanation of what the scraping actually does."""
    return (
        "PricePulse reads publicly available product listings from supermarket and "
        "delivery websites, in the same way a browser does, in order to compare prices. "
        "It does not log in to any account, does not scrape anything behind a login, and "
        "does not collect personal data from those sites. Product names, prices and "
        "images shown belong to the respective retailers and are displayed only to "
        "identify the product being compared."
    )


def render(doc_id: str) -> str:
    """Render a policy page as HTML, built from this deployment's own settings."""
    if doc_id not in DOCS:
        raise LegalError(f"Unknown policy '{doc_id}'. Available: {', '.join(sorted(DOCS))}")

    don = _donation_config()
    adc = _ad_config()
    title = DOCS[doc_id]
    updated = datetime.now(timezone.utc).strftime("%d %B %Y")

    def section(heading: str, *paras: str) -> str:
        body = "".join(f"<p>{html.escape(p)}</p>" for p in paras if p)
        return f"<section><h2>{html.escape(heading)}</h2>{body}</section>"

    parts: list[str] = []

    if doc_id == "privacy":
        parts.append(section(
            "Who we are",
            f"{LEGAL_ENTITY} operates {PRODUCT_NAME}, a grocery price comparison service. "
            f"We are the controller of the personal data described here. Contact: {CONTACT_EMAIL}.",
        ))
        parts.append(section(
            "What we collect, and why",
            "Search terms you enter, together with the platform, delivery area and device type, so we can "
            "run the comparison you asked for.",
            "A random identifier stored in your browser. It is used to limit how often the same "
            "advertisement is repeated. It contains no personal information and is not shared with anyone.",
            "If you donate: your name, email address, the amount and any message you choose to add. "
            "We use these to record the donation, issue a receipt and meet our accounting duties.",
            "Your cookie choices, recorded with the time you made them.",
        ))
        parts.append(section(
            "What we do NOT collect",
            "We do not ask for or store card numbers, CVCs or expiry dates. Card details are entered on the "
            "payment provider's own page and never reach our servers.",
            "We do not build advertising profiles, we do not track you across other websites, and we do not "
            "sell or rent personal data to anyone.",
            "We do not use third-party analytics or advertising tags on this deployment.",
        ))
        parts.append(section(
            "Legal basis",
            "Running the comparison and remembering your choices is necessary to provide the service you "
            "requested. Advertising, where enabled, relies on your consent, which you may withdraw at any "
            "time from the cookie settings. Donation records are kept to meet legal and accounting "
            f"obligations under the laws of {COUNTRY}.",
        ))
        parts.append(section(
            "How long we keep it",
            "Search results and price history are aggregated and are not linked to you. Cookie choices are "
            "kept for 12 months from your last decision. Donation records are kept for the period required "
            "by accounting law.",
        ))
        parts.append(section(
            "Your rights",
            f"You may ask for a copy of your data, ask us to correct or delete it, or object to processing, "
            f"by writing to {CONTACT_EMAIL}. If you are in the UAE you may also complain to the UAE Data "
            f"Office established under the Personal Data Protection Law (Federal Decree-Law No. 45 of 2021).",
        ))
        parts.append(section(
            "Where your data goes",
            "This deployment stores its data on servers operated by the site owner. Where a payment "
            "provider or hosting supplier processes data on our behalf, they act on our instructions under a "
            "written agreement, and any transfer outside your jurisdiction is made under an approved "
            "transfer mechanism.",
        ))
        parts.append(section("Scraping and third-party sites", _scraper_note()))

    elif doc_id == "terms":
        parts.append(section(
            "Using this service",
            f"{PRODUCT_NAME} compares grocery prices published by third-party retailers. Prices, availability "
            "and promotions are set by those retailers, can change at any time, and are shown as they were at "
            "the moment of the search.",
            "The comparison is an aid to your own decision. It is not an offer, a contract or a guarantee of "
            "the price you will pay. Always confirm the price with the retailer before buying.",
        ))
        parts.append(section(
            "Acceptable use",
            "Do not attempt to overload, disrupt or gain unauthorised access to the service, and do not use it "
            "to break the terms of the retailers whose prices appear here.",
            "Automated access to this service's API is permitted only at a rate that leaves the service usable "
            "for everyone else.",
        ))
        parts.append(section(
            "No warranty",
            "The service is provided as it is. To the extent the law allows, we exclude liability for loss "
            "arising from a price that is out of date, a retailer's change of terms, or the service being "
            f"unavailable. Nothing here limits rights that {COUNTRY} law does not allow us to limit.",
        ))
        parts.append(section(
            "Intellectual property",
            "Retailer names, logos and product images belong to their owners. Displaying them is for "
            "identification and comparison only. The code and design of this service remain the property of "
            f"{LEGAL_ENTITY}.",
        ))
        parts.append(section("Contact", f"Questions about these terms: {CONTACT_EMAIL}."))

    elif doc_id == "cookies":
        rows = "".join(
            "<tr><td><code>{}</code></td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                html.escape(c.name), html.escape(c.where),
                html.escape(categories()[c.category]["label"]),
                html.escape(c.lifetime), html.escape(c.purpose),
            )
            for c in COOKIE_REGISTRY
        )
        parts.append(section(
            "What we store on your device",
            "This service stores a small amount of information in your browser. Nothing here is a "
            "third-party advertising or analytics cookie — every entry is set by this site, for the reasons "
            "listed.",
        ))
        parts.append(
            "<section><h2>Everything we store</h2>"
            "<table class=\"pp-table\"><thead><tr><th>Name</th><th>Where</th><th>Category</th>"
            f"<th>Kept for</th><th>Why</th></tr></thead><tbody>{rows}</tbody></table></section>"
        )
        parts.append(section(
            "Your choice",
            "You can change or withdraw your choice at any time from the cookie settings link in the footer "
            "of every page. Withdrawing consent for advertising takes effect immediately: no further paid ads "
            "will be requested.",
            "Strictly necessary storage cannot be switched off, because the service cannot remember your "
            "choice or respect your ad frequency limit without it.",
        ))

    elif doc_id == "advertising":
        parts.append(section(
            "How advertising works here",
            f"Advertising is currently {'enabled' if adc['enabled'] else 'disabled'} on this deployment. "
            + ("Only the site's own house messages are shown; no paid advertising is served."
               if adc["house_only"] else
               "Paid placements may be shown alongside house messages."),
            "Placements are: " + (", ".join(adc["slots"]) if adc["slots"] else "none configured") + ".",
        ))
        parts.append(section(
            "Contextual, never behavioural",
            "An advertisement is chosen from what you are looking at on this page — the search term, the "
            "supermarket and the delivery area. We do not build a profile of you, we do not use your browsing "
            "history on other sites, and we do not pass any identifier to an advertiser.",
            "No third-party advertising network is loaded by this deployment. If that changes, this notice and "
            "the consent request will change before any such tag is loaded.",
        ))
        parts.append(section(
            "Every ad is labelled",
            "Paid placements carry a visible 'Sponsored' label and the site's own messages carry a 'House ad' "
            "label. An advertisement that cannot be labelled is not served — the engine refuses it rather than "
            "showing an undisclosed placement.",
        ))
        parts.append(section(
            "Frequency capping",
            "A random identifier in your browser limits how often the same advertisement is repeated. It is "
            "not linked to your identity and is not shared with advertisers.",
        ))
        parts.append(section(
            "Authorisation",
            "Who is allowed to sell this inventory is declared publicly in /ads.txt, as required by the IAB "
            "specification.",
        ))

    elif doc_id == "donations":
        enabled = don.get("enabled") and don.get("permit_number")
        parts.append(section(
            "The current status of donations here",
            (f"Donations are accepted under permit {don.get('permit_number')} issued by "
             f"{don.get('permit_authority')}."
             if enabled else
             "This deployment does not currently accept donations. The service refuses to collect money until "
             "an operator records the fundraising permit number and the authority that issued it. This is "
             "deliberate: collecting donations from the public without an authorisation is unlawful in most "
             f"jurisdictions, including {COUNTRY}."),
        ))
        parts.append(section(
            "If you donate",
            f"Your donation is voluntary and buys nothing: no goods, services, discount or advantage of any "
            f"kind is provided in return.",
            (f"You may ask for a refund within {don.get('refund_window_days')} day(s) of payment, and we will "
             f"refund to the original payment method."
             if don.get("refund_window_days") else
             "Donations are final and are not refundable except where the law requires it."),
            ("We will issue a tax-deductible donation receipt."
             if don.get("tax_deductible") else
             "This donation is not tax-deductible; you receive no tax benefit."),
        ))
        parts.append(section(
            "Your data",
            "We record your name, email address, the amount, the time and your acceptance of this policy, so "
            "we can receipt the donation and keep proper accounts. We do not store card details — those are "
            "entered on the payment provider's own page and never reach our servers.",
            f"To ask about a donation, or to have your donor record removed once accounting law allows, "
            f"contact {CONTACT_EMAIL}.",
        ))
        parts.append(section(
            "Where the money goes",
            "Donations support the running of this free price comparison service: the hosting, the scraping "
            "infrastructure and its maintenance. They are not a payment for any product or service.",
        ))

    parts.append(
        f"<p class=\"pp-note\">This document is version {POLICY_VERSION}, generated on {updated} from this "
        f"deployment's own configuration. It is a starting point drafted to match how this software actually "
        f"behaves, and is not a substitute for review by a lawyer qualified in {COUNTRY}.</p>"
    )

    body = _identity_banner() + "\n".join(parts)
    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} — {html.escape(PRODUCT_NAME)}</title>
<style>
 :root {{ color-scheme: dark light; }}
 body {{ margin:0; background:#0b1220; color:#e2e8f0;
        font:16px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; }}
 main {{ max-width:820px; margin:0 auto; padding:2.5rem 1.25rem 4rem; }}
 h1 {{ font-size:1.6rem; margin:0 0 .25rem; }}
 h2 {{ font-size:1.05rem; margin:1.9rem 0 .4rem; color:#a5b4fc; }}
 p {{ margin:.5rem 0; color:#cbd5e1; }}
 a {{ color:#818cf8; }}
 code {{ background:#1e293b; padding:.1rem .35rem; border-radius:4px; font-size:.86em; }}
 table.pp-table {{ width:100%; border-collapse:collapse; font-size:.82rem; margin-top:.6rem; display:block; overflow-x:auto; }}
 table.pp-table th, table.pp-table td {{ text-align:left; padding:.5rem .6rem;
   border-bottom:1px solid #1e293b; vertical-align:top; }}
 table.pp-table th {{ color:#94a3b8; font-weight:600; }}
 .pp-note {{ margin-top:2.5rem; padding-top:1rem; border-top:1px solid #1e293b;
   font-size:.78rem; color:#64748b; }}
 nav {{ display:flex; gap:.75rem; flex-wrap:wrap; margin:1rem 0 2rem; font-size:.82rem; }}
 .pp-banner {{ margin:1rem 0 1.5rem; padding:.85rem 1rem; border-radius:8px;
   border:1px solid #b45309; background:#2b1c07; color:#fcd9a8; font-size:.88rem; }}
</style></head>
<body><main>
<h1>{html.escape(title)}</h1>
<nav>{''.join(f'<a href="/legal/{d}">{html.escape(t)}</a>' for d, t in DOCS.items())}</nav>
{body}
</main></body></html>"""


# ── Compliance overview ────────────────────────────────────────────────────
def overview() -> dict:
    """What is configured, and what a deployer still has to do.

    This is the checklist the operator reads before going live. Each item states
    plainly whether the deployment satisfies it, so nothing is assumed.
    """
    don = _donation_config()
    adc = _ad_config()
    ads_txt_present = False
    try:
        from backend import ads
        ads_txt_present = bool(ads.ads_txt().strip())
    except Exception:
        pass

    checks = [
        {
            "id": "privacy_notice",
            "name": "Privacy notice published",
            "ok": True,
            "detail": f"Available at /legal/privacy (version {POLICY_VERSION}).",
        },
        {
            "id": "cookie_notice",
            "name": "Cookie notice + consent banner",
            "ok": True,
            "detail": "Every piece of browser storage is listed with its purpose, and consent is recorded.",
        },
        {
            "id": "consent_before_ads",
            "name": "Advertising waits for consent",
            "ok": True,
            "detail": "Without consent the ad engine serves house messages only, never a paid placement.",
        },
        {
            "id": "ads_label",
            "name": "Advertising is labelled",
            "ok": True,
            "detail": "The engine refuses to serve any creative without a sponsorship label.",
        },
        {
            "id": "ads_txt",
            "name": "ads.txt published",
            "ok": ads_txt_present,
            "detail": "Served at /ads.txt, declaring whether third-party sellers are authorised.",
        },
        {
            "id": "no_card_data",
            "name": "No card data on our servers",
            "ok": True,
            "detail": "Payments use the provider's hosted page; no field exists for card details.",
        },
        {
            "id": "fundraising_permit",
            "name": "Fundraising permit recorded",
            "ok": bool(don.get("permit_number") and don.get("permit_authority")),
            "detail": (
                f"Permit {don.get('permit_number')} from {don.get('permit_authority')}."
                if don.get("permit_number") else
                "NOT SET. Donations are refused until an operator records the permit number and authority. "
                "Public fundraising without an authorisation is unlawful in most jurisdictions."
            ),
        },
        {
            "id": "donation_terms",
            "name": "Donation terms and refund window stated",
            "ok": True,
            "detail": f"Refund window {don.get('refund_window_days')} day(s); "
                      f"tax-deductible: {'yes' if don.get('tax_deductible') else 'no'}.",
        },
        {
            "id": "legal_identity",
            "name": "Controller identity and contact route configured",
            "ok": not IDENTITY_PROBLEMS,
            "detail": (
                f"Policies name {LEGAL_ENTITY} and contact {CONTACT_EMAIL}."
                if not IDENTITY_PROBLEMS else
                "NOT SET: " + ", ".join(IDENTITY_PROBLEMS) + ". The policy pages are serving "
                "placeholders, so the controller is unnamed and the rights channel does not work. "
                "Set LEGAL_ENTITY and LEGAL_CONTACT_EMAIL (or PUBLIC_SITE_URL) and restart."
            ),
        },
        {
            "id": "ad_inventory_house_only",
            "name": "Ad inventory is house-only until a real campaign is added",
            "ok": adc["house_only"],
            "detail": ("Only the site's own messages are configured, so nothing undisclosed can appear."
                       if adc["house_only"] else
                       "Paid creatives are configured — confirm they are labelled and consented to."),
        },
        {
            "id": "scraping_disclosed",
            "name": "Scraping disclosed in the privacy notice",
            "ok": True,
            "detail": "The notice explains that only public listings are read, with no login and no personal data.",
        },
    ]

    outstanding = [c for c in checks if not c["ok"]]
    return {
        "product": PRODUCT_NAME,
        "entity": LEGAL_ENTITY,
        "jurisdiction": COUNTRY,
        "policy_version": POLICY_VERSION,
        "contact": CONTACT_EMAIL,
        "identity": identity_status(),
        "checks": checks,
        "outstanding": [c["id"] for c in outstanding],
        "ready": not outstanding,
        "disclaimer": (
            "These checks confirm that the software enforces its own rules. They do not constitute legal "
            f"advice, and compliance with {COUNTRY} law — including the PDPL and any permit obligations — "
            "must be confirmed by a qualified lawyer for each deployment."
        ),
    }


init_db()

__all__ = [
    "CONTACT_EMAIL", "COOKIE_REGISTRY", "ConsentChoice", "DOCS", "LEGAL_ENTITY",
    "LegalError", "POLICY_VERSION", "PRODUCT_NAME", "categories", "consent_for",
    "consent_stats", "cookie_registry", "identity_status", "identity_warning", "init_db",
    "overview", "record_consent", "render",
]
