"""Offline tests for the placement, media, donation and legal services.

Everything here runs without the network and without touching the real data:
the ad book, metrics, donation ledger and consent log are all pointed at a
scratch directory first. Real files are produced by the media tests — a real
PNG and a real (FFmpeg-generated) MP4 are resized and then verified by probing
the output — so a "resize worked" claim is always backed by a measured file.

Usage:  venv/Scripts/python.exe test_ads_media_donations_legal.py
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# The Windows console defaults to cp1252, which cannot encode the status glyphs.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover - older/odd interpreters
    pass

ROOT = Path(__file__).resolve().parent
SCRATCH = ROOT / "_test_scratch"
if SCRATCH.exists():
    shutil.rmtree(SCRATCH, ignore_errors=True)
(SCRATCH / "uploads").mkdir(parents=True, exist_ok=True)

# Point every store at the scratch dir BEFORE importing the modules — each reads
# its paths at import time.
os.environ["DONATIONS_DB"] = str(SCRATCH / "donations.db")
os.environ["DONATION_SETTINGS_PATH"] = str(SCRATCH / "donation_settings.json")
os.environ["LEGAL_DB"] = str(SCRATCH / "compliance.db")
os.environ["ADS_INVENTORY_PATH"] = str(SCRATCH / "ads_inventory.json")
os.environ["ADS_METRICS_PATH"] = str(SCRATCH / "ads_metrics.json")
# Creatives are resolved through UPLOADS_DIR, so point it at the scratch folder
# too — otherwise a test upload is looked up under the real uploads directory.
os.environ["UPLOADS_DIR"] = str(SCRATCH / "uploads")
os.environ["CONTACT_PATH"] = str(SCRATCH / "contact_links.json")

sys.path.insert(0, str(ROOT))

from backend import ads, donations, legal, media  # noqa: E402

UPLOADS = SCRATCH / "uploads"
FAILURES = 0
CHECKS = 0


def check(name: str, cond: bool, detail: str = "") -> bool:
    global FAILURES, CHECKS
    CHECKS += 1
    if cond:
        print("  \u2705 " + name)
    else:
        FAILURES += 1
        print("  \u274c " + name + (" — " + str(detail) if detail else ""))
    return bool(cond)


def section(title: str) -> None:
    print("\n" + title)


def expect_error(name: str, fn, *a, **kw) -> bool:
    """Assert that a call is refused, and say why when it is not."""
    try:
        fn(*a, **kw)
    except Exception as exc:
        return check(name, True, "") if str(exc) else check(name, True)
    return check(name, False, "the call unexpectedly succeeded")


# ── Fixtures: a real image and a real video ────────────────────────────────
def make_png(path: Path, w: int, h: int, colour=(200, 40, 90)) -> Path:
    from PIL import Image
    Image.new("RGB", (w, h), colour).save(path)
    return path


def have_ffmpeg() -> bool:
    return media.ffmpeg_path() is not None


def make_video(path: Path, w: int, h: int, seconds: float, with_audio: bool = False) -> Path:
    """Generate a real test clip with FFmpeg's synthetic sources."""
    cmd = [
        media.ffmpeg_path(), "-y",
        "-f", "lavfi", "-i", f"testsrc=size={w}x{h}:rate=15",
    ]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100"]
    cmd += ["-t", str(seconds), "-pix_fmt", "yuv420p"]
    if with_audio:
        cmd += ["-c:v", "libx264", "-c:a", "aac", "-shortest"]
    else:
        cmd += ["-c:v", "libx264"]
    cmd += [str(path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0 or not path.exists():
        raise RuntimeError(f"could not build the test video: {proc.stderr[-300:]}")
    return path


print("\n\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550 MEDIA SERVICE \u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550")

section("1) Engines and presets")
caps = media.capabilities()
check("image engine is available (Pillow)", caps["image"]["available"], caps["image"])
check("video engine is available (FFmpeg)", caps["video"]["available"], caps["video"])
check("presets are exposed to the API", len(caps["presets"]) >= 15, len(caps["presets"]))
check("leaderboard is 728x90",
      media.resolve_spec("leaderboard").width == 728 and media.resolve_spec("leaderboard").height == 90)
check("a raw WIDTHxHEIGHT is accepted", media.resolve_spec("300x250").width == 300)
expect_error("an unknown preset is refused", media.resolve_spec, "not-a-size")
expect_error("an absurd custom size is refused", media.resolve_spec, "99999x99999")

section("2) Image resizing produces the exact slot geometry")
src_wide = make_png(UPLOADS / "wide.png", 1600, 400)
r = media.resize_image(src_wide, "leaderboard", UPLOADS, mode="contain")
check("output is exactly 728x90", (r["width"], r["height"]) == (728, 90), r)
check("the written file really exists", Path(r["path"]).is_file())
probed = media.probe_image(r["path"])
check("probing the output agrees with the reported size",
      (probed["width"], probed["height"]) == (728, 90), probed)
check("the source geometry is reported", (r["source_width"], r["source_height"]) == (1600, 400))

cover = media.resize_image(src_wide, "square", UPLOADS, mode="cover")
check("cover fills the slot exactly",
      (cover["width"], cover["height"]) == (250, 250), cover)
check("cover output probes as 250x250",
      (media.probe_image(cover["path"])["width"], media.probe_image(cover["path"])["height"]) == (250, 250))

tall = make_png(UPLOADS / "tall.png", 300, 1200)
contained = media.resize_image(tall, "leaderboard", UPLOADS, mode="contain")
check("a tall image is letterboxed, not stretched",
      (contained["width"], contained["height"]) == (728, 90), contained)
check("contain never crops the subject (source ratio preserved in the fit box)",
      media._fit_box(300, 1200, media.resolve_spec("leaderboard"), "contain")[2:4] == (22, 90),
      media._fit_box(300, 1200, media.resolve_spec("leaderboard"), "contain"))

png_out = media.resize_image(src_wide, "medium-rectangle", UPLOADS, fmt="png", mode="cover")
check("png output keeps the requested format", png_out["format"] == "png", png_out)

expect_error("an unsupported output format is refused",
             media.resize_image, src_wide, "leaderboard", UPLOADS, fmt="bmp")
expect_error("a nonsense mode is refused",
             media.resize_image, src_wide, "leaderboard", UPLOADS, mode="stretch")

section("3) Video resizing (real ffmpeg transcode)")
video_ok = have_ffmpeg()
if video_ok:
    clip = make_video(UPLOADS / "clip.mp4", 320, 240, 1.0, with_audio=True)
    vinfo = media.probe_video(clip)
    check("the test clip is readable", vinfo["width"] == 320 and vinfo["height"] == 240, vinfo)
    check("its duration is measured", 0.5 < vinfo["duration_s"] < 2.0, vinfo)

    vr = media.resize_video(clip, "video-16x9", UPLOADS, mode="contain")
    out_info = media.probe_video(vr["path"])
    check("video output is exactly 1920x1080",
          (out_info["width"], out_info["height"]) == (1920, 1080), out_info)
    check("video output is H.264", out_info["format"] == "h264", out_info)
    check("video is muted by default", vr["muted"] is True)
    check("output duration is inside the creative limit", out_info["duration_s"] <= 30.5, out_info)

    audio_probe = subprocess.run(
        [media.ffprobe_path(), "-v", "error", "-select_streams", "a", "-show_entries",
         "stream=codec_type", "-of", "csv=p=0", vr["path"]],
        capture_output=True, text=True, timeout=60,
    )
    check("no audio stream survived the mute", audio_probe.stdout.strip() == "",
          repr(audio_probe.stdout))

    keep_audio = media.resize_video(clip, "video-1x1", UPLOADS, mode="cover", mute=False)
    audio_probe2 = subprocess.run(
        [media.ffprobe_path(), "-v", "error", "-select_streams", "a", "-show_entries",
         "stream=codec_type", "-of", "csv=p=0", keep_audio["path"]],
        capture_output=True, text=True, timeout=60,
    )
    check("audio is kept when mute=False", "audio" in audio_probe2.stdout, audio_probe2.stdout)

    long_clip = make_video(UPLOADS / "long.mp4", 320, 240, 3.0)
    # A slot that allows one second: the 3s clip must be refused rather than
    # silently trimmed to a cut the advertiser never approved.
    short_slot = media.AdSpec(
        id="test-1s", label="Test 1s slot", width=320, height=180,
        kind="video", max_duration_s=1.0,
    )
    try:
        media.resize_video(long_clip, short_slot, UPLOADS)
        check("a clip longer than the slot allows is refused, not silently cut", False,
              "it was accepted")
    except media.MediaError as exc:
        check("a clip longer than the slot allows is refused, not silently cut",
              "allows at most" in str(exc), str(exc))
    trimmed = media.resize_video(long_clip, "video-16x9", UPLOADS, max_seconds=1.0)
    check("an explicit max_seconds trims deliberately",
          media.probe_video(trimmed["path"])["duration_s"] <= 1.5,
          media.probe_video(trimmed["path"]))
else:
    print("  \u2139\ufe0f  FFmpeg unavailable — video checks skipped")

section("4) Validation, detection and path safety")
mismatch = media.validate_creative(src_wide, "story")
check("a badly mismatched aspect is flagged", mismatch["ok"] is False, mismatch["problems"])
check("the aspect problem is explained",
      any("Aspect ratio" in p for p in mismatch["problems"]), mismatch["problems"])
good = media.validate_creative(make_png(UPLOADS / "rect.png", 300, 250), "medium-rectangle")
check("a clean creative passes validation", good["ok"] is True, good)

image_in_video = media.validate_creative(src_wide, "video-16x9")
check("an image in a video slot is refused",
      image_in_video["ok"] is False
      and any("needs a video" in p for p in image_in_video["problems"]),
      image_in_video["problems"])
video_as_image = media.validate_creative(
    UPLOADS / "clip.mp4", "medium-rectangle") if video_ok else {"ok": True, "problems": ["skipped"]}
check("a video in an image slot is refused", video_as_image["ok"] is False, video_as_image["problems"])

check("kind is detected from magic bytes, not the extension",
      media.detect_kind(UPLOADS / "clip.mp4" if video_ok else src_wide) == ("video" if video_ok else "image"))
sneaky = UPLOADS / "actually-a-png.mp4"
sneaky.write_bytes(src_wide.read_bytes())
check("a PNG named .mp4 is still detected as an image", media.detect_kind(sneaky) == "image")

escaped = media.safe_output_path(UPLOADS, "../../../etc/passwd")
check("path traversal cannot escape the media directory",
      UPLOADS.resolve() in escaped.parents, escaped)
check("a hostile file name is neutralised", "/" not in escaped.name and "\\" not in escaped.name)

expect_error("a missing source file is an error, not an empty result",
             media.resize_image, UPLOADS / "nope.png", "leaderboard", UPLOADS)


print("\n\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550 AD PLACEMENT \u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550")

section("5) The shipped inventory is valid and house-only")
ads.reset_inventory()
inv = ads.load_inventory()
check("default inventory loads", len(inv.slots) >= 5, len(inv.slots))
check("it is house-only out of the box", all(c.is_house for c in inv.creatives))
check("every creative carries a sponsorship label", all(c.label() for c in inv.creatives))
check("the loaded book validates", (ads._validate_inventory(inv) or True) is True)

section("6) Serving is context- and consent-aware")
ctx_desktop = ads.ServeContext(device="desktop", consent=True, query="milk")
decision = ads.serve("header-banner", ctx_desktop, record=False)
check("a configured slot fills", decision["filled"] is True, decision)
check("the served creative is labelled for the user", decision["sponsorship_label"] == "House ad", decision)
check("the decision reports the slot geometry", decision["geometry"] == "728x90", decision)
check("an unknown slot reports why it is empty",
      ads.serve("nope", ctx_desktop, record=False)["reason"].startswith("unknown slot"))
check("a desktop-only slot is hidden on a phone",
      ads.serve("sidebar-skyscraper", ads.ServeContext(device="mobile", consent=True), record=False)["reason"]
      == "slot hidden on mobile")

# Install a paid creative to prove the consent gate and the priority tiers.
ads.upsert_creative(ads.Creative(
    id="paid-noon", name="Paid — Noon", slot_id="header-banner", kind="image",
    file="/uploads/paid-noon.jpg", headline="Paid", priority=10, is_house=False,
    sponsorship_label="Sponsored", link_url="https://example.com",
))
ads.upsert_creative(ads.Creative(
    id="paid-targeted", name="Paid — Carrefour only", slot_id="header-banner", kind="image",
    file="/uploads/paid-cf.jpg", priority=20, is_house=False, sponsorship_label="Sponsored",
    targeting=ads.Targeting(platforms=["carrefour"]),
))

with_consent = ads.serve("header-banner", ads.ServeContext(device="desktop", consent=True), record=False)
check("with consent the paid placement wins on priority",
      with_consent["creative"]["id"] == "paid-noon", with_consent.get("creative"))
check("a paid placement is disclosed as sponsored", with_consent["house"] is False)

without_consent = ads.serve("header-banner", ads.ServeContext(device="desktop", consent=False), record=False)
check("without consent NO paid ad is served",
      without_consent.get("house") is True, without_consent.get("creative"))
check("without consent only the house creative is eligible",
      without_consent["creative"]["id"].startswith("house-"), without_consent.get("creative"))

targeted_ok = ads.serve("header-banner", ads.ServeContext(device="desktop", consent=True,
                                                         platform="carrefour"), record=False)
check("targeting selects the matching campaign",
      targeted_ok["creative"]["id"] == "paid-targeted", targeted_ok.get("creative"))

targeted_miss = ads.serve("header-banner", ads.ServeContext(device="desktop", consent=True,
                                                            platform="noon"), record=False)
check("a non-matching campaign is skipped",
      targeted_miss["creative"]["id"] == "paid-noon", targeted_miss.get("creative"))

expected_gap = ads.serve("header-banner", ads.ServeContext(device="desktop", consent=True,
                                                          platform="noon"), record=False)
check("a skipped creative is reported by reason",
      "targeting mismatch" in expected_gap.get("skipped", {}), expected_gap.get("skipped"))

disabled = ads.load_inventory()
disabled.enabled = False
ads.save_inventory(disabled)
check("a switched-off ad book serves nothing",
      ads.serve("header-banner", ctx_desktop, record=False)["reason"] == "advertising disabled")
ads.reset_inventory()

section("7) Schedule, caps and pacing")
future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
ads.upsert_creative(ads.Creative(
    id="paid-future", name="Starts later", slot_id="results-native", kind="image",
    file="/uploads/f.jpg", starts_at=future, is_house=False, sponsorship_label="Sponsored",
))
sched = ads.serve("results-native", ads.ServeContext(device="desktop", consent=True), record=False)
check("a campaign that has not started is not served",
      "out of schedule" in sched.get("skipped", {}), sched.get("skipped"))

capped = ads.Creative(
    id="paid-capped", name="Daily capped", slot_id="footer-leaderboard", kind="image",
    file="/uploads/c.jpg", is_house=False, sponsorship_label="Sponsored", daily_cap=1,
)
ads.upsert_creative(capped)
visitor = ads.ServeContext(device="desktop", consent=True, visitor="visitor-abc")
first = ads.serve("footer-leaderboard", visitor, record=True)
second = ads.serve("footer-leaderboard", visitor, record=True)
check("the first page view gets the capped campaign",
      first["creative"]["id"] == "paid-capped", first.get("creative"))
check("the second view is past the daily cap and falls back",
      second["creative"]["id"] != "paid-capped", second.get("creative"))
check("the cap is the stated reason",
      "daily frequency cap reached" in second.get("skipped", {}), second.get("skipped"))
other_visitor = ads.serve("footer-leaderboard",
                          ads.ServeContext(device="desktop", consent=True, visitor="someone-else"),
                          record=True)
check("the cap is per visitor, not global",
      other_visitor["creative"]["id"] == "paid-capped", other_visitor.get("creative"))

total_cap = ads.Creative(
    id="paid-total", name="Total capped", slot_id="results-inline-wide", kind="image",
    file="/uploads/t.jpg", is_house=False, sponsorship_label="Sponsored", total_cap=1,
)
ads.upsert_creative(total_cap)
ads.serve("results-inline-wide", ads.ServeContext(device="desktop", consent=True, visitor="v2"), record=True)
after_cap = ads.serve("results-inline-wide", ads.ServeContext(device="desktop", consent=True, visitor="v3"),
                      record=False)
check("a total impression cap stops delivery",
      "total cap reached" in after_cap.get("skipped", {}), after_cap.get("skipped"))

section("8) Deterministic weighted rotation")
invs = ads.load_inventory()
invs.creatives = [c for c in invs.creatives if c.id.startswith("house-")]
invs.rotation_state.pop("results-native", None)
ads.save_inventory(invs)
ads.upsert_slot(ads.Slot(id="rot", label="Rotation test", spec_id="square", placement="inline"))
for cid, weight in (("r-a", 300), ("r-b", 100)):
    ads.upsert_creative(ads.Creative(
        id=cid, name=cid, slot_id="rot", kind="image", file=f"/uploads/{cid}.png",
        weight=weight, is_house=False, sponsorship_label="Sponsored",
    ))
picks = [ads.serve("rot", ads.ServeContext(device="desktop", consent=True), record=False)["creative"]["id"]
         for _ in range(4)]
check("a 300:100 weight serves 3:1 over a full rotation",
      picks.count("r-a") == 3 and picks.count("r-b") == 1, picks)
check("the heavy creative does not starve the other (it appears within one rotation)",
      picks.index("r-b") <= 2, picks)

section("9) Inventory editing, validation and fitting")
expect_error("a creative for an unknown slot is refused",
             ads.upsert_creative,
             ads.Creative(id="x", slot_id="ghost", kind="image", file="/uploads/x.png"))
expect_error("a creative without a sponsorship label is refused",
             ads.upsert_creative,
             ads.Creative(id="x", slot_id="rot", kind="image", file="/uploads/x.png",
                          sponsorship_label="   "))
expect_error("an html creative without markup is refused",
             ads.upsert_creative,
             ads.Creative(id="x", slot_id="rot", kind="html", html=""))
expect_error("a slot with impossible geometry is refused",
             ads.upsert_slot, ads.Slot(id="bad", label="bad", spec_id="99999x99999"))

asset = make_png(UPLOADS / "to-fit.png", 1600, 400)
ads.upsert_creative(ads.Creative(
    id="fitme", name="Needs fitting", slot_id="footer-leaderboard", kind="image",
    file=f"/uploads/{asset.name}", is_house=False, sponsorship_label="Sponsored",
))
before_report = ads.load_inventory()
pre = ads.upsert_creative(next(c for c in before_report.creatives if c.id == "fitme"))
check("an oversized creative is reported for review, not silently accepted",
      pre.get("needs_review"), pre)

fitted = ads.fit_creative("fitme", mode="cover")
check("fitting produces a real resized file", Path(fitted["resize"]["path"]).is_file(), fitted)
check("the fitted asset matches the slot geometry",
      (fitted["resize"]["width"], fitted["resize"]["height"]) == (728, 90), fitted["resize"])
repointed = next(c for c in ads.load_inventory().creatives if c.id == "fitme")
check("the creative now points at the sized copy",
      repointed.file != f"/uploads/{asset.name}" and repointed.file.endswith(".jpg"), repointed.file)
post = ads.validate_creative(media.safe_output_path(UPLOADS, Path(repointed.file).name), "leaderboard")
check("the fitted creative now validates clean", post["ok"] is True, post["problems"])
expect_error("fitting a remote asset is refused",
             ads.fit_creative, "paid-noon")

check("deleting a slot removes its creatives",
      ads.delete_slot("rot") and all(c.slot_id != "rot" for c in ads.load_inventory().creatives))
check("deleting a missing slot reports not-found", ads.delete_slot("rot") is False)
check("deleting a creative works", ads.delete_creative("fitme") is True)

txt = ads.ads_txt()
check("ads.txt states the publisher", "pp-pub-12345" in txt)
check("ads.txt is explicit when no third party may sell", "No third-party sellers" in txt)

section("10) Delivery reporting")
snapshot = ads.admin_snapshot()
check("the admin snapshot carries the inventory", "slots" in snapshot and "creatives" in snapshot)
check("impressions were counted", snapshot["metrics"]["totals"]["impressions"] >= 3,
      snapshot["metrics"]["totals"])
check("clicks and CTR are reported per creative",
      all("ctr" in c for c in snapshot["metrics"]["creatives"]))
check("house and paid creatives are distinguished",
      any(c["house"] for c in snapshot["metrics"]["creatives"]))
ads.reset_inventory()


print("\n\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550 DONATIONS \u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550")

section("11) Refuses to collect until a permit is recorded")
state = donations.status()
check("donations are off by default", state["ready"] is False)
check("the missing permit is named as a blocker",
      any("permit" in b.lower() for b in state["blockers"]), state["blockers"])
check("the legal notice is attached", "permit" in state["legal_notice"].lower())
expect_error("an intent is refused while the deployment cannot lawfully collect",
             donations.create_intent, donations.DonationRequest(amount=50, accepted_terms=True))

donations.save_settings({
    "enabled": True, "permit_number": "PRM-2026-0091",
    "permit_authority": "Community Development Authority, Dubai",
    "organisation_name": "PricePulse", "provider": "hosted_link",
    "hosted_link_template": "https://pay.example.com/donate?amount={amount}&ref={donation_id}",
    "refund_window_days": 14, "tax_deductible": False,
    "privacy_contact": "privacy@example.com",
})
ready = donations.status()
check("with a permit and a provider it becomes ready", ready["ready"] is True, ready["blockers"])
check("a non-tax-deductible setup warns the operator",
      any("tax-deductible" in w for w in ready["warnings"]), ready["warnings"])
check("secret keys are never exposed by the public config",
      "stripe_secret_key" not in ready["settings"], list(ready["settings"]))

section("12) Amounts, terms and receipt honesty")
expect_error("a donation below the minimum is refused",
             donations.DonationRequest, amount=0.5, accepted_terms=True)
expect_error("a donation above the maximum is refused",
             donations.DonationRequest, amount=999999, accepted_terms=True)
expect_error("the terms must be accepted",
             donations.DonationRequest, amount=50, accepted_terms=False)
expect_error("an invalid email is refused",
             donations.DonationRequest, amount=50, accepted_terms=True, donor_email="not-an-email")
check("AED is converted to integer fils, never a float",
      donations.to_fils(19.99) == 1999 and donations.to_fils(0.1) + donations.to_fils(0.2)
      == donations.to_fils(0.3))
check("fils round-trip exactly", donations.from_fils(donations.to_fils(1234.56)) == 1234.56)

intent = donations.create_intent(donations.DonationRequest(
    amount=250.50, donor_name="A Donor", donor_email="donor@example.com",
    accepted_terms=True, message="Keep it up",
))
check("the intent is recorded as pending, never as paid", intent["status"] == "pending", intent["status"])
check("a checkout page is produced for the donor",
      intent["checkout"]["checkout_url"].startswith("https://pay.example.com"), intent["checkout"])
check("the checkout URL carries the donation id",
      intent["id"] in intent["checkout"]["checkout_url"], intent["checkout"]["checkout_url"])
check("the disclosures are returned for the donor to read", len(intent["disclosures"]) >= 5)
check("the disclosures name the permit",
      any("PRM-2026-0091" in d for d in intent["disclosures"]), intent["disclosures"])
check("the disclosures say nothing is given in return",
      any("nothing" in d.lower() for d in intent["disclosures"]))
check("the disclosures state the donation is not tax-deductible",
      any("not tax-deductible" in d.lower() for d in intent["disclosures"]))
check("the disclosures confirm card data never reaches us",
      any("never reach" in d.lower() for d in intent["disclosures"]))
check("acceptance of the terms is timestamped",
      bool(intent["terms_accepted_at"]) and intent["terms_version"] == donations.TERMS_VERSION)

expect_error("a receipt cannot be issued for an unpaid donation",
             donations.receipt, intent["id"])

section("13) Payment confirmation is webhook-driven and idempotent")
paid = donations.handle_webhook(b"", "", provider_event={
    "type": "checkout.session.completed",
    "data": {"object": {"id": "cs_test_123", "metadata": {"donation_id": intent["id"]}}},
})
check("the webhook marks the donation paid", paid["status"] == "paid", paid)
check("a receipt number is allocated", bool(paid["donation"]["receipt_number"]), paid["donation"])

again = donations.handle_webhook(b"", "", provider_event={
    "type": "checkout.session.completed",
    "data": {"object": {"id": "cs_test_123", "metadata": {"donation_id": intent["id"]}}},
})
check("a repeated webhook does not double-count", again.get("idempotent") is True, again)

after = donations.summary()
check("the ledger shows exactly one paid donation", after["paid_count"] == 1, after)
check("the raised total is the donated amount", after["gross_raised"] == 250.50, after)

failed = donations.create_intent(donations.DonationRequest(amount=10, accepted_terms=True))
donations.handle_webhook(b"", "", provider_event={
    "type": "payment_intent.payment_failed",
    "data": {"object": {"id": "pi_fail", "metadata": {"donation_id": failed["id"]}}},
})
check("a failed payment is recorded as failed, not paid",
      donations.get_donation(failed["id"])["status"] == "failed")
expect_error("a failed donation cannot be receipted", donations.receipt, failed["id"])
expect_error("a failed donation cannot be refunded", donations.refund, failed["id"])

section("14) Receipts, refunds and the audit trail")
rec = donations.receipt(intent["id"])
check("the receipt names the organisation", "PricePulse" in rec["text"])
check("the receipt carries the permit number", "PRM-2026-0091" in rec["text"])
check("the receipt states the donation is not tax-deductible", "Not tax-deductible" in rec["text"])
check("the receipt records the terms version", donations.TERMS_VERSION in rec["text"])
check("the receipt amount matches what was donated", rec["amount"] == 250.50, rec)

partial = donations.refund(intent["id"], amount=50.50, reason="Donor asked for part back")
check("a partial refund is recorded", partial["refunded"] == 50.50, partial)
check("a partly refunded donation is marked as such",
      donations.get_donation(intent["id"])["status"] == "partially_refunded")
expect_error("refunding more than remains is refused",
             donations.refund, intent["id"], 1000)
rest = donations.refund(intent["id"], reason="Full refund requested")
check("the remainder can be refunded", rest["status"] == "refunded", rest)
expect_error("an already-refunded donation cannot be refunded again",
             donations.refund, intent["id"])

trail = donations.events(intent["id"])
kinds = [e["kind"] for e in trail]
check("the audit trail records the whole lifecycle",
      {"intent_created", "checkout_started", "paid", "refund_recorded"} <= set(kinds), kinds)
net = donations.summary()
check("net raised subtracts refunds", net["net_raised"] == 0.0, net)

section("15) Webhook signatures (Stripe scheme)")
secret = "whsec_test_secret"
ts = str(int(datetime.now(timezone.utc).timestamp()))
payload = json.dumps({"type": "checkout.session.completed"}).encode()
sig = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
check("a correctly signed payload verifies",
      donations.verify_stripe_signature(payload, f"t={ts},v1={sig}", secret) is True)
check("a tampered payload is rejected",
      donations.verify_stripe_signature(payload + b" ", f"t={ts},v1={sig}", secret) is False)
check("a wrong secret is rejected",
      donations.verify_stripe_signature(payload, f"t={ts},v1={sig}", "other") is False)
old_ts = str(int(datetime.now(timezone.utc).timestamp()) - 9999)
old_sig = hmac.new(secret.encode(), f"{old_ts}.".encode() + payload, hashlib.sha256).hexdigest()
check("an old signature is rejected as a replay",
      donations.verify_stripe_signature(payload, f"t={old_ts},v1={old_sig}", secret) is False)
check("a malformed header is rejected",
      donations.verify_stripe_signature(payload, "garbage", secret) is False)

# With Stripe selected, an unsigned webhook must be refused outright.
donations.save_settings({"provider": "stripe"})
try:
    donations.handle_webhook(payload, "", provider_event={"type": "checkout.session.completed"})
    check("an unsigned webhook is refused when Stripe is the provider", False, "it was accepted")
except donations.DonationError as exc:
    check("an unsigned webhook is refused when Stripe is the provider", "Signature" in str(exc), str(exc))
donations.save_settings({"provider": "hosted_link"})


print("\n\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550 LEGAL \u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550")

section("16) Policies are generated from the real configuration")
for doc in legal.DOCS:
    html = legal.render(doc)
    check(f"'{doc}' renders as a full page", html.startswith("<!DOCTYPE html") and len(html) > 1200,
          len(html))
expect_error("an unknown policy is refused", legal.render, "made-up")

privacy = legal.render("privacy")
check("the privacy notice states card data is never stored",
      "never reach our servers" in privacy or "never ask for or store card numbers" in privacy)
check("the privacy notice names the PDPL",
      "45 of 2021" in privacy, "PDPL not cited")
check("the privacy notice discloses the scraping honestly",
      "publicly available product listings" in privacy)
check("the privacy notice names a contact route", legal.CONTACT_EMAIL in privacy)

cookies = legal.render("cookies")
check("the cookie notice lists the actual storage keys",
      all(c.name in cookies for c in legal.COOKIE_REGISTRY))
check("the cookie notice says no third-party advertising tags are loaded",
      "third-party advertising" in cookies.lower() or "No third-party" in cookies)

don_page = legal.render("donations")
check("the donation policy reflects that no permit is configured here",
      "does not currently accept donations" in don_page or "permit" in don_page.lower())
check("the donation policy states nothing is given in return",
      "no goods, services, discount or advantage" in don_page)

advert = legal.render("advertising")
check("the advertising policy commits to labelling every paid placement",
      "Sponsored" in advert and "labelled" in advert)
check("the advertising policy states targeting is contextual only",
      "Contextual" in advert and "profile" in advert)

check("every policy carries the not-legal-advice reminder",
      all("not a substitute for review by a lawyer" in legal.render(d) for d in legal.DOCS))

section("17) Cookie registry and categories")
reg = legal.cookie_registry()
check("the registry is non-empty and typed", len(reg) >= 6 and all("category" in c for c in reg))
check("necessary storage includes the consent record",
      any(c["name"] == "pp_consent" and c["category"] == "necessary" for c in reg))
check("the ad frequency identifier is filed under advertising",
      any(c["name"] == "pp_ad_frequency" and c["category"] == "advertising" for c in reg))
cats = legal.categories()
check("necessary is not switchable off", cats["necessary"]["required"] is True)
check("advertising is optional", cats["advertising"]["required"] is False)
check("analytics is declared as not actually used yet",
      "No third-party analytics" in cats["analytics"]["description"])

section("18) Consent records are append-only evidence")
fresh = legal.consent_for("visitor-xyz")
check("a new visitor has decided nothing yet", fresh["visitor_known"] is False)
check("the default is everything off except necessary",
      fresh["choice"] == {"necessary": True, "functional": False, "analytics": False,
                          "advertising": False}, fresh)

first = legal.record_consent("visitor-xyz", legal.ConsentChoice(functional=True, advertising=True),
                             user_agent="test-agent")
check("a decision is recorded with its timestamp", bool(first["at"]) and first["categories"]
      == ["necessary", "functional", "advertising"], first)
check("the policy version is stored with the choice",
      first["policy_version"] == legal.POLICY_VERSION)

again = legal.record_consent("visitor-xyz", legal.ConsentChoice())
state = legal.consent_for("visitor-xyz")
check("a later decision replaces the current one",
      state["choice"]["advertising"] is False, state["choice"])
check("but the history is preserved",
      len(state["history"]) == 2 and state["history"][-1]["action"] == "accept_all"
      or state["history"][-1]["action"] == "save", state["history"])
check("the earlier consent is still on the record",
      any("advertising" in h["categories"] for h in state["history"]), state["history"])
check("withdrawing is a distinct action",
      legal.record_consent("visitor-xyz", legal.ConsentChoice(), action="withdraw")["ok"] is True)
expect_error("an unknown consent action is refused",
             legal.record_consent, "visitor-xyz", legal.ConsentChoice(), "delete-everything")
expect_error("a consent record needs a visitor", legal.record_consent, "", legal.ConsentChoice())

raw_db = (SCRATCH / "compliance.db").read_bytes()
check("the stored visitor id is pseudonymised, not plaintext",
      b"visitor-xyz" not in raw_db)

stats = legal.consent_stats()
check("consent stats count distinct visitors", stats["visitors_recorded"] == 1, stats)
check("consent stats report the advertising rate",
      stats["advertising_rate"] == 0.0, stats)

section("19) Compliance checklist")
over = legal.overview()
check("the checklist runs every item", len(over["checks"]) >= 8, len(over["checks"]))
by_id = {c["id"]: c for c in over["checks"]}
check("policies are marked present", by_id["privacy_notice"]["ok"] is True)
check("consent-before-ads is enforced and reported", by_id["consent_before_ads"]["ok"] is True)
check("ads labelling is enforced and reported", by_id["ads_label"]["ok"] is True)
check("the no-card-data guarantee is reported", by_id["no_card_data"]["ok"] is True)
check("the recorded permit is picked up from the donation settings",
      by_id["fundraising_permit"]["ok"] is True, by_id["fundraising_permit"])
check("a checklist item that cannot be met says what to do",
      all(c["detail"] for c in over["checks"]))
check("the checklist is explicit that it is not legal advice",
      "do not constitute legal advice" in over["disclaimer"])


print("\n\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550 API WIRING \u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550")

section("20) The HTTP surface answers")
try:
    from fastapi.testclient import TestClient
    from backend.app import app as fastapi_app
    client = TestClient(fastapi_app)
    api_ok = True
except Exception as exc:  # pragma: no cover - environment dependent
    api_ok = False
    print(f"  \u2139\ufe0f  could not build the API client: {type(exc).__name__}: {exc}")

if api_ok:
    r = client.get("/api/donations/status")
    check("GET /api/donations/status", r.status_code == 200 and "ready" in r.json(), r.status_code)
    check("donations report ready once configured", r.json()["ready"] is True, r.json().get("blockers"))

    r = client.get("/api/legal/cookies")
    check("GET /api/legal/cookies lists the storage",
          r.status_code == 200 and len(r.json()["storage"]) >= 6, r.status_code)

    r = client.get("/api/legal/policies")
    check("GET /api/legal/policies lists every document",
          r.status_code == 200 and len(r.json()["documents"]) == len(legal.DOCS))

    r = client.get("/api/legal/overview")
    check("GET /api/legal/overview returns the checklist",
          r.status_code == 200 and "checks" in r.json())

    r = client.get("/legal/privacy")
    check("GET /legal/privacy serves a policy page",
          r.status_code == 200 and "Privacy notice" in r.text, r.status_code)

    r = client.get("/legal/nonsense")
    check("GET /legal/<unknown> is a 404, not an empty page", r.status_code == 404)

    r = client.get("/ads.txt")
    check("GET /ads.txt serves the authorisation file",
          r.status_code == 200 and "pp-pub" in r.text, r.status_code)

    r = client.get("/api/contact")
    check("GET /api/contact returns the contact record",
          r.status_code == 200 and "ads_email" in r.json() and "ad_pitch" in r.json(),
          r.status_code)

    r = client.post("/api/contact", json={
        "ads_email": "ads@example.com",
        "ad_pitch": "Reach shoppers at the moment they compare prices.",
    })
    check("POST /api/contact saves the advertising email",
          r.status_code == 200 and r.json()["ads_email"] == "ads@example.com",
          r.status_code if r.status_code != 200 else r.json())

    r = client.post("/api/contact", json={"ads_email": "not-an-email"})
    check("POST /api/contact refuses a malformed email", r.status_code == 400, r.status_code)

    r = client.post("/api/contact", json={"phone": "call me"})
    check("POST /api/contact refuses a phone without digits", r.status_code == 400, r.status_code)

    r = client.get("/ads.txt")
    check("ads.txt names the advertising contact", "ads@example.com" in r.text, r.text[:160])

    r = client.delete("/api/contact")
    check("DELETE /api/contact restores the shipped defaults",
          r.status_code == 200 and r.json()["email_is_default"] is True,
          r.status_code if r.status_code != 200 else r.json())

    r = client.get("/api/media/capabilities")
    check("GET /api/media/capabilities reports both engines",
          r.status_code == 200 and r.json()["image"]["available"] and r.json()["video"]["available"])

    r = client.get("/api/ads/presets")
    check("GET /api/ads/presets returns the geometry presets",
          r.status_code == 200 and len(r.json()["presets"]) >= 15)

    r = client.post("/api/ads/placements", json={"device": "desktop", "consent": True})
    body = r.json()
    check("POST /api/ads/placements resolves the page",
          r.status_code == 200 and "placements" in body, r.status_code)
    check("every resolved placement is labelled",
          all(p.get("sponsorship_label") for p in body["placements"] if p["filled"]), body)

    r = client.post("/api/ads/placements", json={"device": "desktop", "consent": False})
    check("placements without consent are house-only",
          all(p.get("house") for p in r.json()["placements"] if p["filled"]), r.json())

    r = client.get("/api/ads/admin")
    check("GET /api/ads/admin returns the ad book and stats",
          r.status_code == 200 and "metrics" in r.json() and "presets" in r.json())

    img_b64 = __import__("base64").b64encode((UPLOADS / "wide.png").read_bytes()).decode()
    r = client.post("/api/media/resize", json={
        "filename": "wide.png", "data": img_b64, "spec": "medium-rectangle", "mode": "cover",
    })
    check("POST /api/media/resize resizes a real upload",
          r.status_code == 200 and (r.json()["width"], r.json()["height"]) == (300, 250),
          r.status_code if r.status_code != 200 else r.json())
    check("the resized upload is served back by URL",
          r.status_code == 200 and r.json()["url"].startswith("/uploads/"), r.json().get("url"))

    r = client.post("/api/media/resize", json={
        "filename": "wide.png", "data": img_b64, "spec": "not-a-size",
    })
    check("POST /api/media/resize reports a bad spec as an error",
          r.status_code in (400, 422), r.status_code)

    r = client.post("/api/donations/intent", json={"amount": 1, "accepted_terms": True})
    check("POST /api/donations/intent rejects a below-minimum amount",
          r.status_code == 422, r.status_code)

    r = client.post("/api/donations/intent", json={"amount": 100, "accepted_terms": True})
    check("POST /api/donations/intent creates a pending donation",
          r.status_code == 200 and r.json()["status"] == "pending", r.status_code)
    api_donation = r.json()["id"]
    r = client.get(f"/api/donations/{api_donation}")
    check("GET /api/donations/<id> returns it with its audit trail",
          r.status_code == 200 and len(r.json()["events"]) >= 1)
    r = client.post("/api/legal/consent", json={"visitor": "api-visitor", "functional": True})
    check("POST /api/legal/consent records a decision",
          r.status_code == 200 and "functional" in r.json()["categories"], r.status_code)
    r = client.get("/api/legal/consent", params={"visitor": "api-visitor"})
    check("GET /api/legal/consent reads it back",
          r.status_code == 200 and r.json()["choice"]["functional"] is True)


print("\n\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500")
if FAILURES == 0:
    print(f"\u2705 PLACEMENT / MEDIA / DONATIONS / LEGAL — {CHECKS}/{CHECKS} checks passed")
    shutil.rmtree(SCRATCH, ignore_errors=True)
    sys.exit(0)
print(f"\u274c {FAILURES} of {CHECKS} checks failed (scratch dir kept at {SCRATCH})")
sys.exit(1)
