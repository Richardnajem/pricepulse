"""Build the PricePulse public-launch + monetisation plan as a .docx.

Run: venv/Scripts/python.exe tools/build_launch_plan_docx.py
Writes: PricePulse_Public_Launch_and_Monetisation_Plan.docx (project root)
"""

from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, Cm, RGBColor

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "PricePulse_Public_Launch_and_Monetisation_Plan.docx"

GREEN = RGBColor(0x0F, 0x5F, 0x46)
AMBER = RGBColor(0xB0, 0x6A, 0x0B)
GREY = RGBColor(0x44, 0x4A, 0x52)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)


# ── helpers ────────────────────────────────────────────────────────────────
def shade(cell, hex_fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    tc_pr.append(shd)


def h(doc, text, level=1):
    p = doc.add_heading(text, level=level)
    for run in p.runs:
        run.font.color.rgb = GREEN if level == 1 else GREY
        run.font.name = "Calibri"
    return p


def para(doc, text, size=10.5, bold=False, italic=False, color=None, space_after=6):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.bold = bold
    run.italic = italic
    run.font.size = Pt(size)
    if color is not None:
        run.font.color.rgb = color
    p.paragraph_format.space_after = Pt(space_after)
    return p


def bullets(doc, items, style="List Bullet"):
    for it in items:
        p = doc.add_paragraph(it, style=style)
        p.paragraph_format.space_after = Pt(2)


def table(doc, headers, rows, widths=None, font_size=9, header_fill="0F5F46"):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    hdr = t.rows[0].cells
    for i, text in enumerate(headers):
        hdr[i].text = ""
        p = hdr[i].paragraphs[0]
        run = p.add_run(text)
        run.bold = True
        run.font.size = Pt(font_size)
        run.font.color.rgb = WHITE
        shade(hdr[i], header_fill)
    for row in rows:
        cells = t.add_row().cells
        for i, text in enumerate(row):
            cells[i].text = ""
            p = cells[i].paragraphs[0]
            run = p.add_run(str(text))
            run.font.size = Pt(font_size)
            p.paragraph_format.space_after = Pt(0)
    if widths:
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Cm(w)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return t


def callout(doc, title, text, fill="FFF4E0"):
    t = doc.add_table(rows=1, cols=1)
    t.style = "Table Grid"
    cell = t.rows[0].cells[0]
    shade(cell, fill)
    cell.text = ""
    p = cell.paragraphs[0]
    r = p.add_run(title)
    r.bold = True
    r.font.size = Pt(10)
    r.font.color.rgb = AMBER
    p2 = cell.add_paragraph()
    r2 = p2.add_run(text)
    r2.font.size = Pt(9.5)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def add_page_number_footer(section, label):
    p = section.footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(label + "   |   page ")
    run.font.size = Pt(8)
    run.font.color.rgb = GREY
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    p._p.append(fld)


# ── document ───────────────────────────────────────────────────────────────
doc = Document()
style = doc.styles["Normal"]
style.font.name = "Calibri"
style.font.size = Pt(10.5)

sec = doc.sections[0]
sec.top_margin = Cm(2.0)
sec.bottom_margin = Cm(1.8)
sec.left_margin = Cm(2.0)
sec.right_margin = Cm(2.0)
add_page_number_footer(sec, "PricePulse — public launch and monetisation plan (UAE)")

# Cover
p = doc.add_paragraph()
p.paragraph_format.space_before = Pt(90)
r = p.add_run("PricePulse")
r.font.size = Pt(34)
r.bold = True
r.font.color.rgb = GREEN

p = doc.add_paragraph()
r = p.add_run("Taking the UAE grocery price comparison app public —\nand making money from it with near-zero spend, lawfully")
r.font.size = Pt(17)
r.font.color.rgb = GREY

doc.add_paragraph()
table(
    doc,
    ["Field", "Value"],
    [
        ["Product", "PricePulse — 12 UAE grocery storefronts compared in real time"],
        ["App location", r"Groccery app\  (repo: github.com/Richardnajem/pricepulse, private)"],
        ["Plan date", "15 November 2026"],
        ["Market", "United Arab Emirates (mainland / Dubai first)"],
        ["Budget assumption", "AED 0–1,500 before the first dirham of revenue"],
        ["Legal basis", "UAE federal law as at November 2026 — indicative, not legal advice"],
    ],
    widths=[3.4, 12.6],
    font_size=9.5,
)

callout(
    doc,
    "Read this first",
    "This is a business, licensing and engineering plan — not legal advice. Fees, permit "
    "requirements and thresholds change; every figure below names its source in Appendix A. "
    "Before the site takes money from anyone, have the licence, the policy pages and the "
    "advertising arrangement checked by a UAE lawyer (budget AED 2,000–3,000, one-off).",
)

doc.add_page_break()

# Contents
h(doc, "Contents", 1)
for line in [
    "1.  The one-page answer",
    "2.  What you already own (and can sell)",
    "3.  What \u201cmaking it public\u201d actually means",
    "4.  The UAE legal path — cheapest lawful route",
    "5.  Seven ways to make money, ranked",
    "6.  The near-zero-cost stack",
    "7.  Pricing and packaging in AED",
    "8.  The 90-day launch plan",
    "9.  Growth with no ad budget",
    "10. The numbers: three scenarios",
    "11. Compliance checklist (law → obligation → where it lives)",
    "12. Pre-launch engineering checklist",
    "13. Risks and mitigations",
    "14. Decisions needed from you",
    "Appendix A — Sources",
    "Appendix B — Exact settings and commands",
]:
    p = doc.add_paragraph(line)
    p.paragraph_format.space_after = Pt(3)

doc.add_page_break()

# 1
h(doc, "1. The one-page answer", 1)
para(
    doc,
    "PricePulse is a working product with an unusual asset: it already contains the "
    "commercial machinery most price-comparison sites build later — an ad placement engine "
    "with sponsorship labelling, a consent and policy layer, price history, and a donation "
    "flow that refuses to take money without a permit. What it does not have is a licence, a "
    "real contact identity, a production host, or a single paying customer. The plan is "
    "therefore not \u201cbuild more app\u201d — it is \u201cspend the minimum, get lawful, then sell "
    "sponsorship to stores and insight to brands.\u201d",
)

table(
    doc,
    ["Question", "Answer"],
    [
        ["Cheapest lawful way to be public in the UAE",
         "Sole-owner e-Trader licence (Dubai DET) at about AED 1,370/year — AED 1,070 licence + "
         "AED 300 Dubai Chamber — if your activity is accepted as a service. Fallback: a Sharjah "
         "SPC / Ajman free-zone e-commerce licence from about AED 5,555–5,750/year."],
        ["Extra approvals", "TDRA no-objection certificate for digital activity — free, about 2 working days."],
        ["Money needed before launch",
         "≈ AED 1,450 total: licence AED 1,370 + domain AED 40–60. Hosting AED 0 (Oracle Cloud "
         "Always Free), HTTPS/DNS/CDN AED 0 (Cloudflare Free), email AED 0 (free tier)."],
        ["What you must NOT do",
         "Take donations (a natural person may not collect donations in the UAE at all), or run "
         "unlabelled paid ads. The code already blocks both — keep it that way."],
        ["First realistic revenue", "A sponsored \u201cfeatured store\u201d slot sold directly to one retailer: "
         "AED 500–2,500 per month. Break-even at one AED 500 slot."],
        ["Best long-term revenue", "A weekly price-and-promotion report sold to FMCG brands and "
         "retailers: AED 1,500–5,000/month each, near-100% margin, no licence change, no consumer "
         "payment handling."],
        ["Taxes", "VAT 5% once taxable supplies pass AED 375,000 in 12 months (voluntary from "
         "AED 187,500). Corporate tax 0% up to AED 375,000 of taxable income, 9% above; Small "
         "Business Relief applies while revenue ≤ AED 3m (extended to tax periods ending on or "
         "before 31 Dec 2029)."],
        ["Biggest legal risk", "Scraping retailer sites against their terms, and publishing a price "
         "that is wrong or stale. Mitigation: public pages only, rate limits, robots.txt respect, "
         "a visible \u201cchecked at HH:MM\u201d stamp, source link on every row, and a takedown route."],
    ],
    widths=[5.0, 11.0],
)

callout(
    doc,
    "The sequencing rule",
    "Licence → identity → hosting → soft launch → traffic → sell sponsorship → only then add "
    "paid consumer features or programmatic ads. Every step before \u201csell sponsorship\u201d costs "
    "almost nothing; the only unavoidable spend is the licence.",
)

# 2
h(doc, "2. What you already own (and can sell)", 1)
para(
    doc,
    "This matters because it decides what you can monetise on day one without writing new "
    "product. Everything below already exists in the codebase.",
)
table(
    doc,
    ["Asset", "Where it is", "Why a buyer cares"],
    [
        ["Ad placement engine — slots, targeting, caps, rotation, impressions, clicks, CTR",
         "backend/ads.py",
         "You can sell a slot to a retailer today and show them a delivery report tomorrow. "
         "No third-party ad network needed, no revenue share."],
        ["Sponsorship labelling enforced in code — an unlabelled creative cannot be served",
         "backend/ads.py, frontend/index.html (PPAds)",
         "That label is the thing UAE media and consumer rules require. It is a selling point, "
         "not a limitation."],
        ["Contextual-only targeting, consent-gated paid ads",
         "backend/ads.py (ConsentState)",
         "Keeps you outside behavioural advertising and inside PDPL consent — cheaper to defend, "
         "and a clean story for a grocery brand."],
        ["Policy pages generated from live configuration (privacy, terms, cookies, ads, donations)",
         "backend/legal.py, /legal/*",
         "A privacy notice that cannot drift from what the site does. Most competitors have a "
         "copied template; you can show a regulator the matching code path."],
        ["Append-only consent log with policy version",
         "backend/legal.py (record_consent)",
         "PDPL expects you to prove consent, not assume it."],
        ["Donation gate that refuses money without a permit number and authority",
         "backend/donations.py",
         "Prevents the single most common UAE compliance failure for a small site."],
        ["Price history in SQLite + honest \u201cplatform failed\u201d reporting",
         "backend/database.py, scrapers/engine.py",
         "Price history is the raw material of the brand report — the highest-margin product "
         "in this plan. Honest failure reporting is what makes the report credible."],
        ["ads.txt generated from the inventory",
         "GET /ads.txt",
         "Ready for programmatic later without a rebuild."],
        ["Visible error log surface (pricepulse.log, /api/logs, log panel)",
         "backend/app.py, frontend/index.html",
         "You can prove uptime and diagnose a bad price before a customer tweets about it."],
    ],
    widths=[5.6, 4.2, 6.2],
)

# 3
h(doc, "3. What \u201cmaking it public\u201d actually means", 1)
para(
    doc,
    "Three separable decisions. Do not let them get tangled.",
)
table(
    doc,
    ["Decision", "Recommendation", "Why"],
    [
        ["Make the service public (anyone can visit)",
         "Yes — this is the plan. A public HTTPS site on your own domain.",
         "This is what needs a licence and the policy pages."],
        ["Make the source code public (open source)",
         "Not required. Keep github.com/Richardnajem/pricepulse private for now.",
         "The scrapers are the moat; publishing them invites both copying and a terms-of-use "
         "argument you have to answer."],
        ["Make the data public (open dataset)",
         "No — sell it instead, or publish a thin weekly index as marketing.",
         "The history is the product brands will pay for. A free dump destroys the price."],
    ],
    widths=[4.6, 6.0, 5.4],
)
para(
    doc,
    "Launch level: publish a single-hosted instance with 5–6 reliable storefronts "
    "(noon, Carrefour, Lulu, Spinneys, Choithrams, Union Coop), 3 delivery areas, and a "
    "clear \u201cbeta\u201d label. Disabled or flaky platforms (Talabat, Instashop, El Grocer, Smiles, "
    "Viva) stay listed as \u201cnot covered, and here is why\u201d — the honesty rule you already "
    "enforce is also good marketing against competitors who invent prices.",
)

doc.add_page_break()

# 4
h(doc, "4. The UAE legal path — cheapest lawful route", 1)
h(doc, "4.1 Which licence", 2)
para(
    doc,
    "Selling online in the UAE needs a licence that carries the e-commerce / digital activity, "
    "and the licence needs a TDRA no-objection certificate for the online activity. There is no "
    "single national price; the route depends on who you are and who you sell to.",
)
table(
    doc,
    ["Route", "Indicative year-1 cost", "Fits PricePulse?", "Notes"],
    [
        ["Dubai e-Trader (DET), home-based sole owner", "≈ AED 1,370/yr (AED 1,070 licence + " +
         "AED 300 Dubai Chamber; trade name ≈ AED 620 if needed)", "Best fit if accepted",
         "Cheapest lawful start. Expats are reported to be limited to service/professional "
         "activities — a comparison + advertising service should qualify, but confirm the exact "
         "activity before paying. No visa, personal liability."],
        ["Free-zone e-commerce licence (SPC Sharjah ≈ AED 5,750; Ajman ≈ AED 4,888–5,555; "
         "Meydan ≈ AED 12,500; IFZA ≈ AED 12,900+)", "AED 5,555–17,500/yr",
         "Fallback / if you need a visa or 100% foreign ownership",
         "Company (limited liability), not a sole proprietorship. Check the activity list includes "
         "advertising/marketing services and online comparison. Selling to mainland customers from "
         "a free zone can require a local distributor for goods — not an issue for a service that "
         "sells no goods."],
        ["Dubai mainland commercial/e-commerce licence", "≈ AED 10,000–25,000+/yr",
         "Too expensive now", "Needs premises + Ejari. Revisit only when you have staff or stock."],
    ],
    widths=[4.4, 4.2, 3.4, 4.2],
)
callout(
    doc,
    "Zero-cost first step",
    "Before paying anything: call Dubai DET (or use the Invest in Dubai portal) and ask one "
    "question — \u201cwhich activity code covers a website that compares supermarket prices and "
    "sells advertising space on it?\u201d The answer decides e-Trader vs free zone. Then get the "
    "TDRA no-objection certificate (free, ~2 working days).",
)

h(doc, "4.2 After the licence, in order", 2)
table(
    doc,
    ["Step", "Cost", "When"],
    [
        ["Trade licence with the e-commerce/advertising activity", "AED 1,370 (e-Trader) or from AED 5,555 (free zone)", "Week 1"],
        ["TDRA no-objection certificate for digital activity", "Free", "Week 1–2"],
        ["Domain (.ae or .com) + Cloudflare account", "AED 40–200/yr", "Week 1"],
        ["Business bank account (needed to receive ad money)", "AED 0–1,700/yr depending on bank and balance", "Week 2–4"],
        ["Set LEGAL_ENTITY and LEGAL_CONTACT_EMAIL — until then the app warns at startup, flags it in /api/legal/overview and banners every policy page", "AED 0 (env vars)", "Week 1"],
        ["VAT registration — only when taxable supplies pass AED 375,000 in 12 months", "Free to register; 5% on supplies after", "Trigger-based"],
        ["Corporate tax registration — natural person only above AED 1m turnover; a licensed company registers regardless", "Free; 0% to AED 375,000 profit, 9% above", "On formation + 3 months"],
        ["Accounting / bookkeeping (a spreadsheet is acceptable at this size, records are not optional)", "AED 0–300/mo", "From month 1"],
    ],
    widths=[7.4, 5.2, 3.4],
)

h(doc, "4.3 Data protection (PDPL — Federal Decree-Law 45/2021)", 2)
para(
    doc,
    "You process search terms, a delivery area, a random visitor id and consent choices. That is "
    "personal data in scope. There is no initial registration with the UAE Data Office, but you "
    "must be able to show a lawful basis, a privacy notice, a consent record, a retention rule, "
    "and a breach route.",
)
table(
    doc,
    ["Requirement", "Status in PricePulse"],
    [
        ["Specific, provable consent; no pre-ticked boxes", "Built — cookie banner + append-only consent log with policy version (backend/legal.py)"],
        ["Privacy notice that matches real behaviour", "Built and generated from config — must be filled with your real entity and email"],
        ["Data minimisation (no card data, no cross-site tracking)", "Built — contextual targeting only; card data never reaches the server"],
        ["Access / correction / erasure channel", "Needs a real, monitored contact address — unconfigured, the app publishes privacy@pricepulse.invalid and says so"],
        ["Record of processing activities", "Not built — a one-page markdown table is enough at this size; add it"],
        ["Breach notification route", "Not built — write a one-paragraph procedure naming who is told and within what time"],
    ],
    widths=[6.6, 9.4],
)

h(doc, "4.4 Advertising rules", 2)
para(
    doc,
    "The UAE now regulates advertising content under Federal Decree-Law 55/2023 on Media "
    "Regulation, Cabinet Resolution 68/2024 (advertising rules) and the Advertiser Permit "
    "(Decision 3/2025, fines set by Cabinet Resolution 42/2025). Two things matter for you:",
)
bullets(
    doc,
    [
        "The Advertiser Permit is issued to individuals, not companies, and covers a person "
        "publishing promotional content on social media or other digital platforms, paid or not. "
        "If you personally post PricePulse promotions from your own accounts, check whether the "
        "permit applies to you (the exemption covers promoting your own business from your own "
        "account — confirm it with the National Media Authority before relying on it).",
        "The company side is the licence: the activity list must cover advertising services, and "
        "you should confirm with the National Media Authority whether a site that publishes paid "
        "third-party advertising needs an additional media licence. Ask the question in writing and "
        "keep the reply — that reply is your defence.",
        "Every paid creative in PricePulse already carries a \u201cSponsored\u201d label and the engine "
        "refuses to serve one without it. Keep that invariant; never let a paid slot render as "
        "editorial \u201ccheapest\u201d ranking without a label.",
    ],
)

h(doc, "4.5 Consumer protection and price honesty", 2)
para(
    doc,
    "You do not sell groceries, so the seller-side obligations (invoice in Arabic, warranty, "
    "returns) are the retailer's. What does apply to you: never mislead about a price, never "
    "present a stale price as current, and be transparent about what you are. The relevant "
    "instruments are Federal Law 15/2020 on Consumer Protection with its 2023 Executive "
    "Regulations (Cabinet Decision 66/2023), Federal Decree-Law 46/2021 on Electronic "
    "Transactions and Trust Services, and Federal Decree-Law 14/2023 on trade through modern "
    "technological means. Administrative penalties for misleading price advertising reach "
    "AED 100,000 per listed breach.",
)
table(
    doc,
    ["Obligation", "What to do in the app"],
    [
        ["Prices must not be misleading", "Stamp every result set with \u201cPrices checked at HH:MM, DD MMM\u201d and the delivery area; show the source link per row."],
        ["Disclose that you are a comparison service, not the seller", "A one-line banner: \u201cWe compare published prices. The retailer's price at checkout governs.\u201d"],
        ["Arabic accessibility", "UAE consumer rules require Arabic for data, ads and contracts. Add an Arabic summary of the terms, privacy and advertising disclosure — a short, human translation is enough; it does not have to be a full site localisation."],
        ["Promotions and discounts", "Do not create your own discounts. Display the retailer's offer as the retailer published it, with their terms."],
        ["Ranking transparency", "State the ranking rule (cheapest first, best-value per item) and that paid placements are labelled and never reorder organic results."],
    ],
    widths=[5.4, 10.6],
)

h(doc, "4.6 Donations — do not switch them on", 2)
para(
    doc,
    "Federal Law 3/2021 prohibits a natural person from collecting donations anywhere in the UAE, "
    "free zones included, and requires a permit for anyone else; fundraising must run through a "
    "licensed charity. Penalties run to imprisonment and AED 150,000–300,000, and an online appeal "
    "can also engage the cybercrime law. PricePulse's donation module already refuses to accept "
    "money without a permit number and issuing authority — that default is correct. Turn the "
    "\u201csupport us\u201d card off, or keep it as a link to a licensed charity rather than a payment "
    "page. Do not monetise through donations.",
)

h(doc, "4.7 Scraping — the real exposure, stated plainly", 2)
para(
    doc,
    "The legal risk in this business is not the licence; it is the scraper. Retailer terms of use "
    "commonly prohibit automated collection, and the UAE has copyright (Federal Decree-Law 38/2021) "
    "and cybercrime (Federal Decree-Law 34/2021) provisions that a hostile retailer could reach "
    "for. Realistically, the first event is a technical block, then a letter. Reduce both:",
)
bullets(
    doc,
    [
        "Fetch only public product pages and public APIs that an anonymous browser can reach. "
        "Never log in, never touch an account, never scrape behind a paywall or a bot wall.",
        "Honour robots.txt, identify yourself with a real User-Agent and a contact URL, keep "
        "concurrency low, and cache aggressively. One scrape every 30–60 minutes per platform is "
        "plenty for grocery prices.",
        "Show only what is needed to compare: product name, size, price, offer, and a small "
        "attribution with a link to the retailer's page. Do not mirror images at scale or "
        "republish catalogue descriptions.",
        "Publish a takedown route (an email that a retailer can use) and honour it within days. "
        "A retailer that is asked politely and gets a link back often becomes the first sponsor.",
        "Consider the commercial fix: once one retailer sponsors you, ask for a data or affiliate "
        "agreement. A contract converts a legal risk into a revenue line.",
    ],
)

doc.add_page_break()

# 5
h(doc, "5. Seven ways to make money, ranked", 1)
table(
    doc,
    ["#", "Model", "Setup cost", "Time to first AED", "Realistic ceiling", "Risk"],
    [
        ["1", "Sponsored store slot sold directly (retailer pays for a labelled placement)", "AED 0 — engine exists", "4–8 weeks", "AED 5,000–8,000/mo with 4 slots", "Low. Needs labelling + a media kit."],
        ["2", "Weekly price & promotion report for FMCG brands / retailers (PDF + CSV)", "AED 0 — history exists", "6–12 weeks", "AED 10,000/mo with 2–3 clients", "Low. Requires clean, credible data."],
        ["3", "Affiliate / referral links to retailer product pages", "AED 0", "Only when a programme exists", "AED 300–1,500/mo at 20k visits", "Low revenue; UAE grocery affiliate programmes are scarce."],
        ["4", "Premium consumer tier — price alerts, basket optimiser, history", "AED 0 + payment integration", "3–6 months", "AED 2,000–5,000/mo at scale", "Medium. Requires payments, VAT, churn management."],
        ["5", "Programmatic display (AdSense / Ezoic)", "AED 0", "After approval", "AED 200–600/mo at 20k visits", "Low revenue; adds third-party tags that conflict with your no-tracking story."],
        ["6", "API / white-label licensing to a retailer or media site", "Some dev work", "6–12 months", "AED 500–2,000/mo per client", "Medium. Support burden."],
        ["7", "Donations", "—", "Never, lawfully", "AED 0", "Prohibited without a permit. Do not."],
    ],
    widths=[0.8, 5.2, 2.6, 2.4, 2.6, 2.4],
)

h(doc, "Model 1 — sponsored slot (start here)", 2)
para(
    doc,
    "You are not selling \u201cads\u201d; you are selling a labelled presence in front of shoppers who "
    "are actively choosing a store. Grocery retailers in the UAE spend heavily on acquisition and "
    "have no cheap way to reach a comparison shopper. The pitch is one page: monthly impressions, "
    "clicks, average order intent, the delivery areas covered, and one price.",
)
table(
    doc,
    ["Slot", "Placement", "Indicative price / month", "What the retailer gets"],
    [
        ["Featured store (category)", "Top of results for a category, clearly labelled Sponsored", "AED 1,500–2,500", "Impressions, clicks, CTR, share of category views"],
        ["Home header banner", "Header slot, one creative, capped", "AED 750–1,500", "Impressions + clicks"],
        ["In-results native card", "One labelled card per 10 organic results", "AED 500–1,000", "Impressions, clicks, position data"],
        ["Deals partner", "A named \u201cDeals partner\u201d block fed by the retailer's own offers", "AED 500–750", "Clicks + offer impressions"],
    ],
    widths=[3.4, 5.6, 3.2, 3.8],
)
para(
    doc,
    "Delivery is already implemented: create the creative in the ad book, bind it to the slot, "
    "set a daily cap and a schedule, and the admin endpoint (GET /api/ads/admin) gives you the "
    "impressions, clicks and CTR to put in the monthly email. That report is the renewal argument.",
)

h(doc, "Model 2 — the insight report (the real business)", 2)
para(
    doc,
    "A sponsored slot depends on a retailer's marketing budget. A report on what competitors "
    "charge depends on a brand manager's need to know, every week, whether Carrefour undercut them "
    "on the basket they care about. PricePulse already stores price history; the product is a "
    "one-page PDF plus the underlying CSV:",
)
bullets(
    doc,
    [
        "Basket index: the same 25–40 SKUs tracked weekly across the covered stores, indexed so a "
        "brand sees its relative position move.",
        "Promotion log: who discounted what, when, by how much, in which delivery area.",
        "Gap alerts: SKUs where one store is more than X% cheaper than the median.",
        "Coverage disclosure: exactly which stores and areas were measured, and which failed — the "
        "honesty rule you already enforce is what makes this sellable to a brand's insights team.",
    ],
)
para(
    doc,
    "Pricing: AED 1,500/month for the weekly index on one category, AED 3,000–5,000/month for "
    "multi-category plus the promotion log. Two clients at AED 1,500 already beat every other "
    "revenue line in year one, and there is no licence change, no consumer payment, and no extra "
    "hosting.",
)

h(doc, "Model 3 — affiliate, sized honestly", 2)
para(
    doc,
    "At 15,000 sessions a month, an optimistic 15% outbound click rate gives 2,250 clicks; 4% "
    "converting on an AED 110 basket at a 3% commission is about AED 3.30 per order — roughly "
    "AED 300/month. Do it because it costs nothing and deep links improve the user experience; do "
    "not build a plan on it. Check which UAE programmes actually exist before promising numbers, "
    "and never let a referral link change the ranking without the sponsored label.",
)

# 6
h(doc, "6. The near-zero-cost stack", 1)
table(
    doc,
    ["Line", "Choice", "Cost / year", "Why this one"],
    [
        ["Licence", "Dubai e-Trader (or free-zone e-commerce if not eligible)", "AED 1,370 (or 5,555+)", "The only unavoidable spend"],
        ["Domain", ".ae or .com via Cloudflare Registrar / a local registrar", "AED 40–200", "Local .ae signals a UAE business"],
        ["DNS, TLS, CDN, WAF, bot rules", "Cloudflare Free", "AED 0", "Free TLS, caching, and a rate-limit layer in front of the scrapers"],
        ["Compute", "Oracle Cloud Always Free — Ampere A1, 2 OCPU / 12 GB RAM, 200 GB block, 10 TB egress", "AED 0", "Enough for FastAPI + one Chromium at a time. Note: the allowance was halved in June 2026 and idle instances can be reclaimed; keep it busy and in your home region"],
        ["Fallback compute", "Any €4–6/month VPS (Hetzner/OVH class)", "AED 200–300", "Only if Oracle capacity is unavailable in your region"],
        ["Database", "SQLite on the same box + nightly file copy off-box", "AED 0", "Already the app's store; no managed DB bill"],
        ["Email", "Cloudflare Email Routing (receive) + a free transactional tier", "AED 0", "You need one monitored address for PDPL and takedowns"],
        ["Payments", "None until a paid tier exists; then a UAE-friendly provider at roughly 2.9% + AED 1", "0 fixed", "Never store card data — the app already redirects"],
        ["Monitoring", "A free uptime pinger + the app's own /api/logs", "AED 0", "The log panel is already built"],
        ["Legal review", "One-off lawyer check of licence + policy pages", "AED 2,000–3,000 (optional but advised)", "Cheapest insurance in the plan"],
    ],
    widths=[3.0, 6.2, 3.0, 3.8],
)
callout(
    doc,
    "Honest engineering caveat",
    "Playwright + Chromium is the expensive part: roughly 300–600 MB RAM per browser. With 2 "
    "OCPUs / 12 GB you can run one or two concurrent scrapes, not twelve. That is why the plan "
    "scrapes on a schedule into SQLite and serves pages from history, instead of scraping live per "
    "visitor. Add a hard concurrency limit and a queue before launch, or the free box will fall "
    "over on the first busy afternoon.",
)

doc.add_page_break()

# 7
h(doc, "7. Pricing and packaging in AED", 1)
table(
    doc,
    ["Offer", "Price", "Who pays", "Notes"],
    [
        ["Sponsored store slot (category)", "AED 1,500–2,500/mo", "Retailer marketing", "3-month minimum, monthly report, 30-day exit"],
        ["Header / in-results slots", "AED 500–1,500/mo", "Retailer / delivery app", "Bundle two slots at a discount"],
        ["Weekly category price index", "AED 1,500/mo", "FMCG brand insights", "One category, weekly PDF + CSV"],
        ["Full report (multi-category + promo log)", "AED 3,000–5,000/mo", "Brand / retailer", "Adds gap alerts and area splits"],
        ["One-off category deep-dive", "AED 2,500", "Agency / brand", "Good first sale: low commitment"],
        ["Premium consumer (annual)", "AED 99/yr (≈ AED 8.25/mo)", "Shopper", "Price alerts, basket optimiser, history — only after 5k monthly actives"],
    ],
    widths=[5.4, 3.2, 3.4, 4.0],
)
para(
    doc,
    "Rule of thumb: price the report against the cost of one brand manager's afternoon, and the "
    "slot against one week of a paid-social campaign. Never price against your hosting bill — it "
    "is zero, and zero is not a reason to be cheap.",
)

# 8
h(doc, "8. The 90-day launch plan", 1)
table(
    doc,
    ["Weeks", "Work", "Gate (do not pass without it)"],
    [
        ["1", "Call DET about the activity code; apply for the licence; buy the domain; ask NMA in "
              "writing about paid advertising on the site; ask TDRA for the no-objection certificate.",
         "Licence application submitted; two written questions sent."],
        ["1–2", "Set the real identity: LEGAL_ENTITY, LEGAL_CONTACT_EMAIL (or PUBLIC_SITE_URL), PRODUCT_NAME; "
                "write the one-line comparison disclaimer and the Arabic summary; turn donations off for good.",
         "Startup log no longer warns about legal identity; /api/version reports legal_identity_configured=true."],
        ["2–3", "Production hardening: schedule scraping into SQLite, serve from history, concurrency "
                "cap and queue, Cloudflare in front, nightly DB backup, uptime pinger, ADS_ADMIN_TOKEN set.",
         "A 10-request burst from one IP is blocked; the box survives two scrapes at once."],
        ["3–4", "Deploy to Oracle Always Free (or the fallback VPS) on HTTPS; put the real ads.txt live; "
                "test the consent flow, the legal pages, and the ad slot label end to end.",
         "One full pass: cookie choice → search → sponsored slot shown with label → impression counted."],
        ["4–5", "Soft launch to 30–50 people (r/dubai, Dubai WhatsApp groups, your own network). "
                "Watch the log panel daily; fix the top three broken platforms or drop them from the list.",
         "A stranger completes a search without asking you how."],
        ["5–8", "Traffic + credibility: publish a weekly \u201ccheapest basket\u201d post built from your own "
                "data; add an about page with the licence number; get the first 500 sessions/week.",
         "500 sessions/week and at least one organic share."],
        ["6–8", "Sell: build a 2-page media kit from real numbers; approach 5 retailers and 3 delivery "
                "apps; offer the first slot at 50% for a 3-month case study.",
         "One paid or clearly-committed slot."],
        ["8–12", "Deliver the first month's report, then sell the insight product: one-off category "
                 "deep-dive (AED 2,500) to two brands; publish the weekly index as a free teaser.",
         "One report sold, one slot renewing."],
    ],
    widths=[1.6, 9.0, 5.4],
)
para(
    doc,
    "Do not add features during these 90 days unless a paying customer asks. The app is already "
    "past the point where more features help; distribution and one signed slot are the blockers.",
)

# 9
h(doc, "9. Growth with no ad budget", 1)
table(
    doc,
    ["Channel", "What you actually do", "Effort", "Expected"],
    [
        ["Search intent", "One page per high-intent query (\u201ccheapest milk Dubai\u201d, \u201cCarrefour vs Lulu "
         "basket\u201d, \u201cnoon vs Instashop delivery fee\u201d) rendered from your own data, updated weekly.", "Medium", "Slow first 2 months, then compounding — the only channel that keeps paying"],
        ["Reddit / forums", "Answer real price questions in r/dubai and expat groups with a link to the comparison, not an ad.", "Low", "First 100 users"],
        ["WhatsApp / building groups", "A weekly \u201cthis week's cheapest basket\u201d image people forward.", "Low", "High local virality, zero cost"],
        ["Retailer partnerships", "Offer a free branded slot for two weeks in exchange for a social post and a logo.", "Medium", "Credibility + first sponsor conversation"],
        ["Media / blogs", "Pitch a UAE personal-finance or food writer a \u201cgrocery inflation\u201d story using your index.", "Low", "Backlinks + authority"],
        ["Influencer (compliant)", "If a creator posts about you, confirm their Advertiser Permit status first — the permit is personal and the fines escalate.", "Low", "Reach, but check the permit"],
    ],
    widths=[3.0, 8.0, 2.0, 4.0],
)

doc.add_page_break()

# 10
h(doc, "10. The numbers: three scenarios", 1)
para(
    doc,
    "Monthly, after the licence. Costs exclude your time and exclude advertising spend (there is "
    "none). VAT and corporate tax are ignored here because both are zero at these levels except "
    "for the upside case, where VAT registration would be triggered on the 12-month rolling total.",
)
table(
    doc,
    ["Line", "Conservative (month 6)", "Base (month 9–12)", "Upside (month 18+)"],
    [
        ["Monthly sessions", "3,000", "15,000", "60,000"],
        ["Sponsored slots sold", "1 × AED 500", "2 × AED 1,500", "4 × AED 1,500"],
        ["Insight reports", "—", "1 × AED 1,500", "2 × AED 3,000"],
        ["Affiliate", "—", "AED 300", "AED 800"],
        ["Programmatic / premium tier", "—", "—", "AED 2,000"],
        ["Revenue", "AED 500", "AED 4,800", "AED 14,800"],
        ["Cash costs (licence, domain, backups)", "AED 130", "AED 150", "AED 350"],
        ["Net before tax and your time", "AED 370", "AED 4,650", "AED 14,450"],
        ["Break-even", "Reached at one AED 500 slot", "3× the licence cost", "VAT-registration watch zone"],
    ],
    widths=[5.6, 3.6, 3.4, 3.4],
)
para(
    doc,
    "Read the middle column as the target: it needs one retailer and one brand, not a million "
    "users. That is the whole argument for selling to businesses rather than to shoppers.",
)

# 11
h(doc, "11. Compliance checklist", 1)
table(
    doc,
    ["Law / rule", "Obligation for PricePulse", "Where it is handled", "Status"],
    [
        ["Trade licence + TDRA NOC", "Licensed activity covering e-commerce / advertising; NOC for digital activity", "Business setup", "To do"],
        ["PDPL (45/2021)", "Lawful basis, notice, provable consent, retention, rights channel, breach route", "backend/legal.py + env identity", "Mostly built; contact + ROPA + breach note to do"],
        ["Media Regulation (55/2023) + Cabinet Res. 68/2024 + Advertiser Permit", "Advertising rules; personal permit if you post promos; company licence covers advertising activity", "backend/ads.py labels; licence activity list", "Labels built; written answer from NMA to obtain"],
        ["Consumer Protection (15/2020 + Cabinet Dec. 66/2023)", "No misleading prices; clear disclosure; Arabic for data/ads/contracts", "Freshness stamp, disclaimer, Arabic summary", "To do"],
        ["E-commerce (46/2021; 14/2023)", "Transparency, accurate information, data protection, no deceptive practice", "Frontend copy + policies", "Mostly built"],
        ["Fundraising (3/2021)", "No donation collection without permit; natural persons prohibited", "backend/donations.py refuses by default; card off", "Built — keep disabled"],
        ["Copyright (38/2021) / Cybercrime (34/2021)", "Scrape only public data; no circumvention; honour takedowns", "Scrapers + robots handling", "Partly built; publish a takedown route"],
        ["VAT", "Register above AED 375,000 taxable supplies (voluntary from 187,500); 5%", "Accounting", "Trigger-based"],
        ["Corporate tax", "0% to AED 375,000 income, 9% above; Small Business Relief ≤ AED 3m revenue to 31 Dec 2029", "Accounting", "Register on formation"],
    ],
    widths=[4.0, 5.6, 4.0, 3.4],
)

# 12
h(doc, "12. Pre-launch engineering checklist", 1)
table(
    doc,
    ["Item", "Why", "Where"],
    [
        ["Set LEGAL_ENTITY, LEGAL_CONTACT_EMAIL (or PUBLIC_SITE_URL), PRODUCT_NAME", "Until set, the startup log warns, /api/version says configured=false and each policy page shows a placeholder banner", "Environment variables read by backend/legal.py"],
        ["Set ADS_ADMIN_TOKEN", "Otherwise anyone can edit the ad book on the public site", "backend/ads.py, deployed env"],
        ["Donations off", "DonationSettings.enabled=false; no permit, no money", "backend/donations.py"],
        ["Visible freshness stamp + source link per row", "Consumer-protection defensibility and user trust", "frontend/index.html"],
        ["Arabic summary of terms, privacy, advertising disclosure", "UAE language requirement", "frontend/ + legal.py templates"],
        ["Scheduled scraping into SQLite; pages served from history", "Two cores cannot scrape per visitor", "scrapers/run_cron_scraper.py + cache path"],
        ["Hard concurrency cap + queue for Chromium", "One browser is ~300–600 MB; the box must not die at 3 users", "scrapers/base.py"],
        ["Cloudflare in front, rate limits on /api/search", "Blocks scrapers of your scraper and bot floods", "Cloudflare rules"],
        ["Nightly DB backup off-box", "SQLite on one free VM has no redundancy", "cron + object storage"],
        ["Uptime pinger on /api/version", "You learn before a user does", "external free monitor"],
        ["Takedown mailbox + robots.txt with contact", "The polite path that avoids a letter", "site root + email"],
        ["Re-run the offline suite", "Prove nothing broke while wiring production", "venv/Scripts/python.exe test_engine_fixes.py; test_ads_media_donations_legal.py"],
    ],
    widths=[5.6, 5.8, 5.6],
)

# 13
h(doc, "13. Risks and mitigations", 1)
table(
    doc,
    ["Risk", "Likelihood", "Impact", "Mitigation"],
    [
        ["A retailer blocks the scraper", "High", "Medium", "Rotate politely, cache, degrade gracefully and say which store is unavailable (already the house rule)"],
        ["A retailer sends a cease-and-desist", "Medium", "High", "Public data only, attribution and links, honour takedowns within days, open a partnership conversation"],
        ["Published price is stale and a user complains", "High", "Medium", "Freshness stamp, disclaimer that the retailer's price governs, one-click report-a-price button"],
        ["e-Trader licence rejected for an expat", "Medium", "Medium", "Fall back to SPC/Ajman free zone (AED 5,555–5,750); budget for it"],
        ["Advertising permit question answered against you", "Low–Medium", "Medium", "Keep ads labelled, keep written correspondence, keep the option of house-only ad mode"],
        ["Free VM reclaimed or capacity unavailable", "Medium", "Medium", "Keep the instance busy, stay in the home region, keep a €5 VPS plan ready"],
        ["A legal claim over donations", "Low if disabled", "Very high", "Never enable donations without a permit"],
        ["Someone copies the site", "Medium", "Low", "The moat is data history and retailer relationships, not the code"],
    ],
    widths=[5.0, 2.2, 2.0, 7.8],
)

# 14
h(doc, "14. Decisions needed from you", 1)
bullets(
    doc,
    [
        "e-Trader or free zone? (Depends on your nationality and the activity code DET gives you.)",
        "Which domain — a .ae for trust, or a .com for later expansion?",
        "Do you want the first sponsor to be a retailer, or a delivery app (talabat / Deliveroo / "
        "Instashop) whose margins make a slot easier to justify?",
        "Are you willing to be the named legal entity, or do you want a company from day one?",
        "How many hours a week can you give to selling in weeks 6–12? That, not the code, decides "
        "whether this earns anything.",
    ],
)

doc.add_page_break()

# Appendix A
h(doc, "Appendix A — Sources", 1)
para(doc, "All figures were taken from these sources in November 2026. Fees and rules change; re-check before paying.", italic=True)
table(
    doc,
    ["Topic", "Source"],
    [
        ["UAE e-commerce licensing overview", "https://u.ae/en/information-and-services/business/Managing-and-growing-your-business/ecommerce"],
        ["Dubai licence types (DET)", "https://www.dubaidet.gov.ae/en/licences-and-permits/business-licensing"],
        ["e-Trader / free zone costs (2026 guides)", "https://www.nkm.ae/blog/ecommerce-license-dubai · https://blooprint.in/blog/uae-ecommerce-license-cost"],
        ["VAT thresholds", "https://tax.gov.ae/en/taxes/vat/vat.topics/registration.for.vat.aspx"],
        ["Corporate tax rates, natural persons, Small Business Relief", "https://tax.gov.ae/Datafolder/Files/Pdf/2026/CT_TaxB_ulletin_EN_V5.pdf"],
        ["Small Business Relief extended to 2029", "https://mof.gov.ae/en/news/ministry-of-finance-announces-extension-of-small-business-relief-for-corporate-tax-purposes-until-31-december-2029"],
        ["PDPL (45/2021) obligations", "https://u.ae/en/about-the-uae/digital-uae/data/data-protection-laws · https://www.bdolegal.ae/en-gb/insights/the-uae-federal-personal-data-protection-law-key-obligations-and-compliance-priorities"],
        ["Advertising rules and Advertiser Permit", "https://uaemc.gov.ae/wp-content/uploads/2025/08/Advertiser-Guide.pdf · https://www.nmo.gov.ae/en/services/permit-for-an-individual-to-provide-advertising-or-media-content-on-social-media-and-other-digital-platforms"],
        ["Consumer protection and price advertising", "https://uaelegislation.gov.ae/en/legislations/2157/download · https://uaelegislation.gov.ae/en/legislations/1455"],
        ["E-commerce and electronic transactions", "https://u.ae/en/information-and-services/business/Managing-and-growing-your-business/ecommerce"],
        ["Fundraising restriction (3/2021)", "https://uaelegislation.gov.ae/en/legislations/1500 · https://addcd.gov.ae/en/Licensing-Services/Fundraising-Permits/FAQs"],
        ["Oracle Cloud Always Free allowances (2026)", "https://www.oracle.com/cloud/free/ · https://trackvps.com/oracle-cloud-free-tier"],
    ],
    widths=[5.4, 10.6],
)

# Appendix B
h(doc, "Appendix B — Exact settings and commands", 1)
para(doc, "Production environment variables to set before the site is public:", bold=True)
table(
    doc,
    ["Variable", "Value", "Effect"],
    [
        ["LEGAL_ENTITY", "Your licensed trade name", "Policy pages name the real controller"],
        ["LEGAL_CONTACT_EMAIL", "A monitored mailbox", "PDPL rights channel and takedown address"],
        ["PUBLIC_SITE_URL", "https://your-domain", "Lets the contact default to privacy@your-domain instead of the .invalid placeholder"],
        ["PRODUCT_NAME", "PricePulse", "Already the default"],
        ["ADS_ADMIN_TOKEN", "A long random string", "Locks the ad inventory API"],
        ["ADS_INVENTORY_PATH / ADS_METRICS_PATH", "A persistent path, not the repo", "Keeps the ad book across deploys"],
        ["DONATION_SETTINGS_PATH", "Leave donations disabled", "No payment page is offered"],
    ],
    widths=[5.0, 5.4, 5.6],
)
para(doc, "Verify before and after deploy:", bold=True)
for cmd in [
    "venv/Scripts/python.exe cli.py --list-platforms",
    "venv/Scripts/python.exe test_engine_fixes.py",
    "venv/Scripts/python.exe test_ads_media_donations_legal.py",
    "venv/Scripts/python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8000",
]:
    p = doc.add_paragraph()
    r = p.add_run(cmd)
    r.font.name = "Consolas"
    r.font.size = Pt(9)
    p.paragraph_format.space_after = Pt(2)

para(
    doc,
    "Release rule for this project is unchanged: bump __version__ in backend/__init__.py, run the "
    "verify command, then push to master. This plan adds no new dependency to the app — the docx "
    "generator (tools/build_launch_plan_docx.py) uses python-docx, installed in the venv only for "
    "building this document.",
    italic=True,
)

doc.save(OUT)
print("wrote", OUT, OUT.stat().st_size, "bytes")
