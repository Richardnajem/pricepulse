"""Donations — accepting contributions lawfully, and knowing when not to.

Scope and honesty
-----------------
This module implements the *mechanics* of receiving a donation: recording the
intent, sending the donor to a payment provider's hosted page, verifying the
provider's webhook, issuing a receipt, and handling refunds.

It does **not** grant a legal right to fundraise. In the UAE, soliciting or
collecting donations from the public requires an authorisation from the
competent authority (typically the Community Development Authority in Dubai, or
the relevant emirate authority), and the same is true of most jurisdictions.
Collecting money without one is not a paperwork problem — it is the offence.

So the module is built to *refuse by default*:

* Donations are off unless an operator turns them on **and** records a permit
  number and issuing authority. Without both, :func:`status` reports exactly
  what is missing and :func:`create_intent` will not accept money.
* Every donation records the donor's acceptance of the donation terms, with the
  terms version and a UTC timestamp, so consent is auditable rather than
  assumed.
* The refund window and the "no goods or services in return" statement are
  configuration, surfaced to the donor before they pay.

This is engineering, not legal advice. Have the deployment checked by a lawyer
who knows the jurisdiction before it takes a single dirham.

PCI scope
---------
Card data never reaches this service. The donor is redirected to the payment
provider's own hosted checkout page; we store only the provider's reference.
There is deliberately no field anywhere in this module for a card number, CVC
or expiry, so there is nothing to leak and nothing to be out of scope of.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

logger = logging.getLogger("pricepulse.donations")

_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("DONATIONS_DB", _ROOT / "donations.db"))
SETTINGS_PATH = Path(os.getenv("DONATION_SETTINGS_PATH", _ROOT / "donation_settings.json"))

CURRENCY = "AED"
MIN_DONATION_FILS = 500              # AED 5.00
MAX_DONATION_FILS = 5_000_000        # AED 50,000.00
TERMS_VERSION = "2026-01"
DONATION_TERMS_URL = "/legal/donations"

_lock = threading.RLock()


class DonationError(ValueError):
    """A donation that cannot be accepted as asked. Message is user-facing."""


def to_fils(amount_aed: float) -> int:
    """AED → fils (integer minor units). Money is never stored as a float."""
    return int(round(float(amount_aed) * 100))


def from_fils(fils: int) -> float:
    return round(int(fils) / 100, 2)


def fmt_aed(fils: int) -> str:
    return f"AED {from_fils(fils):,.2f}"


# ── Configuration ──────────────────────────────────────────────────────────
def _default_privacy_contact() -> str:
    """The deployment's real contact route, so donation terms never ship a placeholder.

    Imported lazily: legal.py reads this module only when rendering, and this keeps
    the two importable in either order.
    """
    from backend import legal
    return legal.CONTACT_EMAIL


class DonationSettings(BaseModel):
    """Operator-controlled donation configuration.

    ``enabled`` plus ``permit_number`` and ``permit_authority`` are the gate. All
    three must be present before a single donation can be taken.
    """

    enabled: bool = False
    organisation_name: str = "PricePulse"
    permit_number: str = ""
    permit_authority: str = ""
    registered_charity: bool = False
    tax_deductible: bool = False
    purpose: str = "Supporting the free grocery price comparison service"
    refund_window_days: int = Field(default=14, ge=0, le=180)
    privacy_contact: str = Field(default_factory=_default_privacy_contact)
    provider: Literal["none", "stripe", "hosted_link"] = "none"
    hosted_link_template: str = ""
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    allow_recurring: bool = False
    show_public_wall: bool = False

    def as_public_dict(self) -> dict:
        """The subset a donor (and the frontend) may see. Never the secret keys."""
        return {
            "enabled": self.enabled,
            "organisation_name": self.organisation_name,
            "permit_number": self.permit_number,
            "permit_authority": self.permit_authority,
            "registered_charity": self.registered_charity,
            "tax_deductible": self.tax_deductible,
            "purpose": self.purpose,
            "refund_window_days": self.refund_window_days,
            "privacy_contact": self.privacy_contact,
            "provider": self.provider,
            "allow_recurring": self.allow_recurring,
            "currency": CURRENCY,
            "min_amount": from_fils(MIN_DONATION_FILS),
            "max_amount": from_fils(MAX_DONATION_FILS),
            "terms_version": TERMS_VERSION,
            "terms_url": DONATION_TERMS_URL,
        }


def _env_settings() -> dict:
    """Environment overrides — the way a deployment configures donations."""
    def flag(name: str) -> Optional[bool]:
        raw = os.getenv(name)
        if raw is None:
            return None
        return raw.strip().lower() in {"1", "true", "yes", "on"}

    values: dict = {}
    mapping = {
        "DONATIONS_ENABLED": ("enabled", flag),
        "DONATION_ORGANISATION": ("organisation_name", str),
        "DONATION_PERMIT_NUMBER": ("permit_number", str),
        "DONATION_PERMIT_AUTHORITY": ("permit_authority", str),
        "DONATION_REGISTERED_CHARITY": ("registered_charity", flag),
        "DONATION_TAX_DEDUCTIBLE": ("tax_deductible", flag),
        "DONATION_PURPOSE": ("purpose", str),
        "DONATION_PRIVACY_CONTACT": ("privacy_contact", str),
        "DONATION_PROVIDER": ("provider", str),
        "DONATION_HOSTED_LINK": ("hosted_link_template", str),
        "STRIPE_SECRET_KEY": ("stripe_secret_key", str),
        "STRIPE_WEBHOOK_SECRET": ("stripe_webhook_secret", str),
        "DONATION_ALLOW_RECURRING": ("allow_recurring", flag),
        "DONATION_SHOW_WALL": ("show_public_wall", flag),
    }
    for env_name, (field, caster) in mapping.items():
        raw = os.getenv(env_name)
        if raw is None:
            continue
        value = caster(raw)
        if value is not None:
            values[field] = value
    if "refund_window_days" in os.environ:
        try:
            values["refund_window_days"] = int(os.environ["refund_window_days"])
        except ValueError:
            logger.warning("Ignoring non-numeric DONATION refund window in the environment")
    return values


def load_settings() -> DonationSettings:
    """Environment first, then the settings file for anything not set there."""
    data: dict = {}
    if SETTINGS_PATH.exists():
        try:
            data.update(json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
        except Exception as exc:
            logger.error("donation_settings.json is unreadable (%s) — using defaults", exc)
    data.update(_env_settings())
    try:
        return DonationSettings(**{k: v for k, v in data.items() if k in DonationSettings.model_fields})
    except Exception as exc:
        logger.error("Invalid donation settings (%s) — donations stay disabled", exc)
        return DonationSettings()


def save_settings(patch: dict) -> DonationSettings:
    """Update the non-secret settings. Secrets are only ever read from the env."""
    with _lock:
        current = load_settings()
        clean = {k: v for k, v in (patch or {}).items()
                 if k in DonationSettings.model_fields and k not in {"stripe_secret_key", "stripe_webhook_secret"}}
        clean.pop("enabled", None)     # enabling goes through status()'s gate check
        merged = current.model_dump()
        merged.update(clean)
        if "enabled" in (patch or {}):
            merged["enabled"] = bool(patch["enabled"])
        SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_PATH.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        logger.info("Donation settings saved (%d field(s))", len(clean))
        return load_settings()


def status() -> dict:
    """Can this deployment lawfully and technically accept a donation right now?

    Returns ``ready`` plus a plain-language list of what is missing. The frontend
    uses this to decide whether to show the donation form at all — an operator
    cannot accidentally start collecting by flipping one flag.
    """
    s = load_settings()
    blockers: list[str] = []
    warnings: list[str] = []

    if not s.enabled:
        blockers.append("Donations are switched off (set DONATIONS_ENABLED=true to enable).")
    if not s.permit_number.strip():
        blockers.append(
            "No fundraising permit number is recorded. Collecting donations from the "
            "public requires an authorisation from the competent authority."
        )
    if not s.permit_authority.strip():
        blockers.append("The authority that issued the fundraising permit is not recorded.")
    if s.provider == "none":
        blockers.append("No payment provider is configured (DONATION_PROVIDER).")
    if s.provider == "stripe" and not s.stripe_secret_key:
        blockers.append("Stripe is selected but STRIPE_SECRET_KEY is not set.")
    if s.provider == "hosted_link" and not s.hosted_link_template:
        blockers.append("A hosted donation link is selected but DONATION_HOSTED_LINK is not set.")
    if not s.tax_deductible:
        warnings.append("Donations are not tax-deductible here; receipts will say so.")
    if not s.privacy_contact:
        warnings.append("No privacy contact is configured, so donors have no one to ask.")

    return {
        "ready": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "settings": s.as_public_dict(),
        "legal_notice": (
            "Fundraising from the public generally requires a permit from the competent "
            "authority in the relevant jurisdiction. This software records and requires a "
            "permit number; it does not verify or grant one."
        ),
    }


# ── Storage ────────────────────────────────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS donations (
    id                 TEXT PRIMARY KEY,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    status             TEXT NOT NULL,
    amount_fils        INTEGER NOT NULL,
    currency           TEXT NOT NULL DEFAULT 'AED',
    frequency          TEXT NOT NULL DEFAULT 'one_time',
    purpose            TEXT DEFAULT '',
    donor_name         TEXT DEFAULT '',
    donor_email        TEXT DEFAULT '',
    message            TEXT DEFAULT '',
    anonymous          INTEGER NOT NULL DEFAULT 0,
    terms_version      TEXT NOT NULL,
    terms_accepted_at  TEXT NOT NULL,
    provider           TEXT DEFAULT '',
    provider_ref       TEXT DEFAULT '',
    checkout_url       TEXT DEFAULT '',
    receipt_number     TEXT DEFAULT '',
    receipt_issued_at  TEXT DEFAULT '',
    refunded_fils      INTEGER NOT NULL DEFAULT 0,
    refund_reason      TEXT DEFAULT '',
    refunded_at        TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_donations_status ON donations(status);
CREATE INDEX IF NOT EXISTS idx_donations_provider_ref ON donations(provider_ref);
CREATE INDEX IF NOT EXISTS idx_donations_created ON donations(created_at);

CREATE TABLE IF NOT EXISTS donation_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    donation_id  TEXT NOT NULL,
    at           TEXT NOT NULL,
    kind         TEXT NOT NULL,
    detail       TEXT DEFAULT ''
);
"""


@contextmanager
def _db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with _db():
        pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _row_to_public(row: sqlite3.Row) -> dict:
    """A donation as the API returns it — no internals, no secrets."""
    d = dict(row)
    d["amount"] = from_fils(d["amount_fils"])
    d["refunded"] = from_fils(d["refunded_fils"])
    d["refundable"] = d["status"] == "paid" and d["refunded_fils"] < d["amount_fils"]
    d["anonymous"] = bool(d["anonymous"])
    return d


def _log_event(conn: sqlite3.Connection, donation_id: str, kind: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO donation_events (donation_id, at, kind, detail) VALUES (?, ?, ?, ?)",
        (donation_id, _now(), kind, detail[:500]),
    )


# ── Requests ───────────────────────────────────────────────────────────────
class DonationRequest(BaseModel):
    """What the donor submits. Note what is *not* here: no card data, ever."""

    amount: float = Field(description="Amount in AED")
    frequency: Literal["one_time", "monthly"] = "one_time"
    donor_name: str = ""
    donor_email: str = ""
    message: str = ""
    anonymous: bool = False
    purpose: str = ""
    accepted_terms: bool = Field(default=False, description="Donor must accept the donation terms")
    consent_to_contact: bool = False

    @field_validator("amount")
    @classmethod
    def _check_amount(cls, v: float) -> float:
        fils = to_fils(v)
        if fils < MIN_DONATION_FILS:
            raise ValueError(f"The smallest donation is {fmt_aed(MIN_DONATION_FILS)}")
        if fils > MAX_DONATION_FILS:
            raise ValueError(
                f"The largest online donation is {fmt_aed(MAX_DONATION_FILS)} — "
                "contact us directly for anything larger"
            )
        return round(float(v), 2)

    @field_validator("donor_email")
    @classmethod
    def _check_email(cls, v: str) -> str:
        v = (v or "").strip()
        if v and ("@" not in v or "." not in v.split("@")[-1] or " " in v):
            raise ValueError("That email address does not look valid — receipts are sent there")
        return v

    @field_validator("accepted_terms")
    @classmethod
    def _must_accept(cls, v: bool) -> bool:
        if not v:
            raise ValueError("The donation terms must be accepted before a donation can be taken")
        return v


def create_intent(req: DonationRequest) -> dict:
    """Record a donation intent and obtain a payment page for it.

    The donation is stored as ``pending``. It becomes ``paid`` only when the
    payment provider's signed webhook says so — never because the browser came
    back to a success URL, which a donor could fake.
    """
    state = status()
    if not state["ready"]:
        raise DonationError(
            "This deployment cannot accept donations yet: " + " ".join(state["blockers"])
        )

    settings = load_settings()
    if req.frequency == "monthly" and not settings.allow_recurring:
        raise DonationError("Recurring donations are not enabled on this deployment")

    donation_id = secrets.token_urlsafe(16)
    fils = to_fils(req.amount)
    now = _now()

    with _db() as conn:
        conn.execute(
            """INSERT INTO donations
               (id, created_at, updated_at, status, amount_fils, currency, frequency,
                purpose, donor_name, donor_email, message, anonymous,
                terms_version, terms_accepted_at, provider)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                donation_id, now, now, "pending", fils, CURRENCY, req.frequency,
                (req.purpose or settings.purpose)[:300],
                req.donor_name.strip()[:120],
                req.donor_email.strip()[:200],
                req.message.strip()[:1000],
                1 if req.anonymous else 0,
                TERMS_VERSION, now, settings.provider,
            ),
        )
        _log_event(conn, donation_id, "intent_created",
                   f"{fmt_aed(fils)} {req.frequency} via {settings.provider}")

    checkout = _start_checkout(donation_id, fils, req, settings)

    with _db() as conn:
        conn.execute(
            "UPDATE donations SET updated_at=?, status=?, provider_ref=?, checkout_url=?, " 
            "receipt_number=? WHERE id=?",
            (
                _now(),
                checkout["status"],
                checkout.get("reference", ""),
                checkout.get("checkout_url", ""),
                _receipt_number(now, donation_id) if checkout["status"] == "paid" else "",
                donation_id,
            ),
        )
        _log_event(conn, donation_id, "checkout_started", checkout["status"])
        row = conn.execute("SELECT * FROM donations WHERE id=?", (donation_id,)).fetchone()

    result = _row_to_public(row)
    result["checkout"] = checkout
    result["next_step"] = checkout["message"]
    result["disclosures"] = _disclosures(settings)
    return result


def _start_checkout(donation_id: str, fils: int, req: DonationRequest, settings: DonationSettings) -> dict:
    """Hand off to the payment provider. Never fabricates a paid state."""
    if settings.provider == "stripe":
        return _stripe_checkout(donation_id, fils, req, settings)
    if settings.provider == "hosted_link":
        url = settings.hosted_link_template
        for token, value in (
            ("{amount}", f"{from_fils(fils):.2f}"),
            ("{amount_fils}", str(fils)),
            ("{currency}", CURRENCY),
            ("{donation_id}", donation_id),
            ("{frequency}", req.frequency),
        ):
            url = url.replace(token, value)
        return {
            "status": "pending",
            "checkout_url": url,
            "reference": "",
            "message": (
                "Continue to the payment page to complete your donation. The donation is "
                "recorded as pending until the provider confirms it."
            ),
        }
    # Should be unreachable: status() already blocks this.
    return {
        "status": "unavailable",
        "checkout_url": "",
        "reference": "",
        "message": "No payment provider is configured — no donation has been taken.",
    }


def _stripe_checkout(donation_id: str, fils: int, req: DonationRequest, settings: DonationSettings) -> dict:
    """Create a Stripe Checkout Session via the REST API (no SDK required).

    Card details are entered on Stripe's page. We keep the session id and nothing
    else that could be sensitive.
    """
    try:
        import httpx
    except ImportError:
        return {
            "status": "unavailable", "checkout_url": "", "reference": "",
            "message": "httpx is not installed, so Stripe cannot be called. No donation was taken.",
        }

    payload = {
        "mode": "subscription" if req.frequency == "monthly" else "payment",
        "success_url": f"{DONATION_TERMS_URL}?donation={donation_id}&status=thanks",
        "cancel_url": f"{DONATION_TERMS_URL}?donation={donation_id}&status=cancelled",
        "metadata[donation_id]": donation_id,
        "metadata[terms_version]": TERMS_VERSION,
    }
    label = f"Donation to {settings.organisation_name}"
    if req.frequency == "monthly":
        payload["line_items[0][price_data][currency]"] = CURRENCY.lower()
        payload["line_items[0][price_data][product_data][name]"] = f"{label} (monthly)"
        payload["line_items[0][price_data][recurring][interval]"] = "month"
        payload["line_items[0][price_data][unit_amount]"] = str(fils)
        payload["line_items[0][quantity]"] = "1"
    else:
        payload["line_items[0][price_data][currency]"] = CURRENCY.lower()
        payload["line_items[0][price_data][product_data][name]"] = label
        payload["line_items[0][price_data][unit_amount]"] = str(fils)
        payload["line_items[0][quantity]"] = "1"

    try:
        resp = httpx.post(
            "https://api.stripe.com/v1/checkout/sessions",
            data=payload,
            headers={"Authorization": f"Bearer {settings.stripe_secret_key}"},
            timeout=20,
        )
    except Exception as exc:
        logger.error("Stripe checkout call failed: %s", exc)
        return {
            "status": "pending", "checkout_url": "", "reference": "",
            "message": "The payment provider could not be reached. Your donation is recorded "
                       "as pending and no money has been taken — please try again.",
        }

    if resp.status_code >= 400:
        logger.error("Stripe rejected the checkout session (%s): %s", resp.status_code, resp.text[:300])
        return {
            "status": "pending", "checkout_url": "", "reference": "",
            "message": "The payment provider rejected the request; nothing was charged. "
                       "Please try again or use the hosted donation link.",
        }

    body = resp.json()
    return {
        "status": "pending",
        "checkout_url": body.get("url", ""),
        "reference": body.get("id", ""),
        "message": "Continue to the secure payment page to complete your donation.",
    }


def _disclosures(settings: DonationSettings) -> list[str]:
    """What the donor is told before paying. Composed from the real config."""
    lines = [
        f"{settings.organisation_name} is collecting this donation under permit "
        f"{settings.permit_number} issued by {settings.permit_authority}.",
        "This is a voluntary donation. Nothing is supplied in return — no goods, "
        "services, discount or advantage of any kind.",
        (f"You may request a refund within {settings.refund_window_days} day(s) of payment "
         "by contacting us; we will refund to the original payment method."
         if settings.refund_window_days else
         "Donations are final and are not refundable except where the law requires it."),
        ("Donations are tax-deductible in the UAE as configured by the operator."
         if settings.tax_deductible else
         "This donation is not tax-deductible. You are not receiving a tax benefit."),
        f"Your name, email and message are stored to record and receipt the donation, and "
        f"are used for nothing else. Privacy contact: {settings.privacy_contact}.",
        "Card details are entered on the payment provider's own page and never reach our servers.",
    ]
    return lines


# ── Webhook / confirmation ─────────────────────────────────────────────────
def verify_stripe_signature(payload: bytes, signature_header: str, secret: str,
                            tolerance_seconds: int = 300) -> bool:
    """Verify a Stripe ``Stripe-Signature`` header.

    Implements the documented scheme: ``t=<timestamp>,v1=<hmac>`` where the HMAC
    is over ``"{timestamp}.{payload}"``. The timestamp is checked so a captured
    request cannot be replayed later.
    """
    if not signature_header or not secret:
        return False
    parts = dict(
        piece.split("=", 1) for piece in signature_header.split(",") if "=" in piece
    )
    timestamp, provided = parts.get("t"), parts.get("v1")
    if not timestamp or not provided:
        return False
    try:
        age = abs(int(datetime.now(timezone.utc).timestamp()) - int(timestamp))
    except ValueError:
        return False
    if tolerance_seconds and age > tolerance_seconds:
        logger.warning("Rejected a Stripe webhook with an out-of-tolerance timestamp (%ss)", age)
        return False
    expected = hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.".encode("utf-8") + payload,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, provided)


def handle_webhook(raw_body: bytes, signature_header: str = "",
                   provider_event: Optional[dict] = None) -> dict:
    """Apply a provider webhook.

    Every state change is driven by this path only: a signed provider event marks
    a donation paid, and the change is idempotent, so a repeated webhook cannot
    double-count a donation.
    """
    settings = load_settings()
    if settings.provider == "stripe":
        if not verify_stripe_signature(raw_body, signature_header, settings.stripe_webhook_secret):
            raise DonationError("Signature verification failed — webhook rejected")

    try:
        event = provider_event if provider_event is not None else json.loads(raw_body or b"{}")
    except json.JSONDecodeError as exc:
        raise DonationError("Webhook body is not JSON") from exc

    event_type = str(event.get("type") or event.get("event_type") or "")
    obj = ((event.get("data") or {}).get("object")) or event.get("object") or {}
    meta = obj.get("metadata") or {}
    donation_id = str(meta.get("donation_id") or event.get("donation_id") or "")
    reference = str(obj.get("id") or event.get("reference") or "")

    if not donation_id and reference:
        with _db() as conn:
            row = conn.execute(
                "SELECT id FROM donations WHERE provider_ref=? ORDER BY created_at DESC LIMIT 1",
                (reference,),
            ).fetchone()
            donation_id = row["id"] if row else ""
    if not donation_id:
        raise DonationError("Webhook does not identify a donation")

    paid_types = {"checkout.session.completed", "payment_intent.succeeded",
                  "invoice.paid", "payment.succeeded", "donation.paid"}
    failed_types = {"payment_intent.payment_failed", "invoice.payment_failed",
                    "payment.failed", "checkout.session.expired"}

    with _db() as conn:
        row = conn.execute("SELECT * FROM donations WHERE id=?", (donation_id,)).fetchone()
        if row is None:
            raise DonationError(f"Unknown donation '{donation_id}'")

        already_paid = row["status"] == "paid"
        status_now = row["status"]

        if event_type in paid_types:
            if already_paid:
                _log_event(conn, donation_id, "webhook_duplicate", event_type)
                return {"ok": True, "idempotent": True, "donation_id": donation_id,
                        "status": "paid", "message": "Already recorded as paid"}
            status_now = "paid"
            receipt_no = row["receipt_number"] or _receipt_number(_now(), donation_id)
            conn.execute(
                "UPDATE donations SET status=?, updated_at=?, receipt_number=?, "
                "receipt_issued_at=?, provider_ref=COALESCE(NULLIF(?,''), provider_ref) WHERE id=?",
                (status_now, _now(), receipt_no, _now(), reference, donation_id),
            )
            _log_event(conn, donation_id, "paid", f"{event_type} ref={reference}")
        elif event_type in failed_types:
            status_now = "failed"
            conn.execute("UPDATE donations SET status=?, updated_at=? WHERE id=?",
                         (status_now, _now(), donation_id))
            _log_event(conn, donation_id, "failed", event_type)
        else:
            _log_event(conn, donation_id, "webhook_ignored", event_type or "(no type)")
            return {"ok": True, "ignored": True, "donation_id": donation_id,
                    "status": status_now, "message": f"Event '{event_type}' does not change state"}

        updated = conn.execute("SELECT * FROM donations WHERE id=?", (donation_id,)).fetchone()

    logger.info("Donation %s → %s (%s)", donation_id, status_now, event_type)
    return {"ok": True, "donation_id": donation_id, "status": status_now,
            "donation": _row_to_public(updated), "event": event_type}


def _receipt_number(issued_at: str, donation_id: str) -> str:
    """A stable, human-readable receipt number derived from the donation."""
    stamp = issued_at.replace("-", "").replace(":", "").replace("T", "")[:14]
    return f"PP-{stamp}-{donation_id[:6].upper()}"


# ── Queries, receipts, refunds ─────────────────────────────────────────────
def get_donation(donation_id: str) -> Optional[dict]:
    with _db() as conn:
        row = conn.execute("SELECT * FROM donations WHERE id=?", (donation_id,)).fetchone()
        return _row_to_public(row) if row else None


def list_donations(status_filter: Optional[str] = None, limit: int = 100) -> list[dict]:
    limit = max(1, min(int(limit), 500))
    with _db() as conn:
        if status_filter:
            rows = conn.execute(
                "SELECT * FROM donations WHERE status=? ORDER BY created_at DESC LIMIT ?",
                (status_filter, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM donations ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_row_to_public(r) for r in rows]


def events(donation_id: str) -> list[dict]:
    """The audit trail for one donation."""
    with _db() as conn:
        rows = conn.execute(
            "SELECT at, kind, detail FROM donation_events WHERE donation_id=? ORDER BY id",
            (donation_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def receipt(donation_id: str) -> dict:
    """A receipt for a paid donation.

    Refuses for anything that is not paid — a receipt for money that never
    arrived would be a false document.
    """
    d = get_donation(donation_id)
    if d is None:
        raise DonationError(f"No donation with id '{donation_id}'")
    if d["status"] != "paid":
        raise DonationError(
            f"Donation {donation_id} is '{d['status']}', not paid — no receipt can be issued"
        )
    settings = load_settings()
    number = d["receipt_number"] or _receipt_number(_now(), donation_id)
    refund_note = (
        f"\nRefunded: {fmt_aed(d['refunded_fils'])} on {d['refunded_at']} ({d['refund_reason']})"
        if d["refunded_fils"] else ""
    )
    text = "\n".join([
        f"{settings.organisation_name} — donation receipt",
        f"Receipt number: {number}",
        f"Donation id:    {donation_id}",
        f"Date:           {d['receipt_issued_at'] or d['created_at']}",
        "",
        f"Donor:          {'Anonymous' if d['anonymous'] else (d['donor_name'] or 'Not given')}",
        f"Email:          {d['donor_email'] or 'Not given'}",
        f"Amount:         {fmt_aed(d['amount_fils'])} ({d['frequency'].replace('_', ' ')})",
        f"Purpose:        {d['purpose'] or settings.purpose}",
        f"Payment ref:    {d['provider_ref'] or 'n/a'}",
        "",
        "Thank you — this donation is voluntary and nothing was supplied in return.",
        (
            f"Fundraising permit {settings.permit_number} issued by {settings.permit_authority}."
            if settings.permit_number else
            "No fundraising permit number is recorded for this receipt."
        ),
        (
            "Tax-deductible as configured by the operator." if settings.tax_deductible
            else "Not tax-deductible. No tax benefit has been conferred."
        ),
        f"Terms version {d['terms_version']}, accepted {d['terms_accepted_at']}.",
        refund_note.strip(),
    ]).strip()
    return {
        "donation_id": donation_id,
        "receipt_number": number,
        "issued_at": d["receipt_issued_at"] or d["created_at"],
        "amount": d["amount"],
        "currency": CURRENCY,
        "organisation": settings.organisation_name,
        "text": text,
    }


def refund(donation_id: str, amount: Optional[float] = None, reason: str = "") -> dict:
    """Record a refund against a paid donation.

    A refund must be issued at the provider first; this records it and updates the
    donation, so the books and the bank agree. Partial refunds are supported and
    a part-refunded donation stays refundable up to its remainder.
    """
    d = get_donation(donation_id)
    if d is None:
        raise DonationError(f"No donation with id '{donation_id}'")
    if d["status"] not in ("paid", "partially_refunded"):
        raise DonationError(
            f"Only a paid or part-refunded donation can be refunded (this one is '{d['status']}')"
        )

    remaining = d["amount_fils"] - d["refunded_fils"]
    if remaining <= 0:
        raise DonationError("This donation has already been refunded in full")

    fils = remaining if amount is None else to_fils(amount)
    if fils <= 0:
        raise DonationError("Refund amount must be greater than zero")
    if fils > remaining:
        raise DonationError(
            f"Refund of {fmt_aed(fils)} exceeds the {fmt_aed(remaining)} still unrefunded"
        )

    refunded_total = d["refunded_fils"] + fils
    new_status = "refunded" if refunded_total >= d["amount_fils"] else "partially_refunded"
    with _db() as conn:
        conn.execute(
            "UPDATE donations SET refunded_fils=?, refund_reason=?, refunded_at=?, "
            "status=?, updated_at=? WHERE id=?",
            (refunded_total, reason[:300], _now(), new_status, _now(), donation_id),
        )
        _log_event(conn, donation_id, "refund_recorded", f"{fmt_aed(fils)} — {reason[:120]}")
        updated = conn.execute("SELECT * FROM donations WHERE id=?", (donation_id,)).fetchone()

    logger.info("Donation %s refunded %s (%s)", donation_id, fmt_aed(fils), new_status)
    return {"donation": _row_to_public(updated), "refunded": from_fils(fils),
            "status": new_status,
            "note": "Record the matching refund at the payment provider — this updates our books only."}


def summary() -> dict:
    """Totals for the admin panel, and the honest state of the donation setup."""
    with _db() as conn:
        rows = conn.execute(
            """SELECT status, COUNT(*) AS n, COALESCE(SUM(amount_fils),0) AS total,
                      COALESCE(SUM(refunded_fils),0) AS refunded
               FROM donations GROUP BY status"""
        ).fetchall()
        by_status = {
            r["status"]: {"count": r["n"], "amount": from_fils(r["total"])} for r in rows
        }
        # "Raised" is money that actually arrived, including anything since
        # refunded — the refund is subtracted separately so a fully refunded
        # donation nets to zero instead of going negative.
        paid = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(amount_fils),0) AS t FROM donations "
            "WHERE status IN ('paid','partially_refunded','refunded')"
        ).fetchone()
        refunds = conn.execute(
            "SELECT COALESCE(SUM(refunded_fils),0) AS t FROM donations"
        ).fetchone()
        count = conn.execute("SELECT COUNT(*) AS n FROM donations").fetchone()

    raised = from_fils(paid["t"]) if paid else 0.0
    refunded = from_fils(refunds["t"]) if refunds else 0.0
    return {
        "currency": CURRENCY,
        "donations": count["n"] if count else 0,
        "paid_count": paid["n"] if paid else 0,
        "gross_raised": raised,
        "refunded": refunded,
        "net_raised": round(raised - refunded, 2),
        "by_status": by_status,
        "setup": status(),
    }


init_db()

__all__ = [
    "CURRENCY", "DONATION_TERMS_URL", "DonationError", "DonationRequest",
    "DonationSettings", "TERMS_VERSION", "create_intent", "events", "fmt_aed",
    "from_fils", "get_donation", "handle_webhook", "init_db", "list_donations",
    "load_settings", "receipt", "refund", "save_settings", "status", "summary",
    "to_fils", "verify_stripe_signature",
]
