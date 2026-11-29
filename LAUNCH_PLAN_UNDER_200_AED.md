# PricePulse — launch for under AED 200 (no trade licence)

> Companion to `PricePulse_Public_Launch_and_Monetisation_Plan.docx`. That plan is
> the licensed business. **This is the version you can run before you have one.**
> Indicative, not legal advice. Plan date: 17 November 2026.

## The one honest correction first

There is no lawful licence in the UAE for AED 200. The cheapest real one is the
Dubai e-Trader at **≈ AED 1,370/yr** (AED 1,070 DET + AED 300 Dubai Chamber), and
free-zone e-commerce starts around **AED 5,555/yr**. Anything claiming otherwise
is either not a licence or not lawful.

What *does* fit under AED 200 is a **website that earns nothing**. The licence
requirement attaches to *commercial activity* — selling goods or services, taking
advertising money, affiliate commission, subscriptions. A non-commercial
publication that takes no money is a different regulatory animal, and it is how
you get PricePulse in front of real users for the price of a domain.

So the plan below is not "start the business cheap". It is:

> **Publish for free, prove people use it, and only then buy the licence — with
> the licence funded by the evidence you gathered.**

## What under AED 200 actually buys

| Line | Choice | Cost |
|---|---|---|
| Domain | Free subdomain (`*.pages.dev`, `*.onrender.com`) | **AED 0** |
| Domain (nicer) | `.com` at Cloudflare Registrar, at-cost | **AED 40–60/yr** |
| Hosting | Cloudflare Pages / GitHub Pages, static, free tier | **AED 0** |
| Compute | **Your own PC** does the scraping (you already have the venv + Playwright) | **AED 0** |
| Database | The existing SQLite file, committed/generated at build | **AED 0** |
| TLS / CDN / DNS | Cloudflare Free | **AED 0** |
| Email | Cloudflare Email Routing to your existing inbox | **AED 0** |
| Legal review | None at this stage (nothing to review — no revenue, no ads) | **AED 0** |
| **Total** | | **AED 0–60** |

Two of the 12 storefronts' worth of infrastructure collapses to zero here,
because of one architectural simplification:

### The simplification: scrape on your machine, publish a snapshot

The expensive part of the original plan was Playwright + Chromium on a server
(300–600 MB per browser, needing a paid box the moment you have visitors). Don't
put it on a server yet.

1. A scheduled run on your PC (`scrapers/run_cron_scraper.py`) refreshes prices
   into `grocery_prices.db` — a few times a day is plenty for groceries.
2. A build step exports what the site needs (products, prices, history, the
   "checked at" timestamps, per-platform failure list) to JSON.
3. Cloudflare Pages serves the pre-built frontend + JSON. No Python in
   production, no Chromium in production, no cold starts.

This is also *better* than live scraping for a public site: prices are consistent
for every visitor, the retailer sees one polite fetch per interval instead of one
per page view, and the honesty rule ("this platform failed") is visible in the
snapshot rather than hidden behind a timeout.

Trade-off, stated plainly: the site shows prices as of the last local run, not
"right now". That is fine *if* the timestamp is prominent — which the plan
already requires. It is not fine if you present it as live.

## The single rule: zero dirhams in

Everything else follows from this. For as long as the site takes no money, it is
a non-commercial publication. The day it takes money, it is a business and needs
the licence **before** the money arrives, not after.

Keep switched off, deliberately:

- **The ad book stays empty.** Don't create a creative, don't bind a slot. The
  engine already hides an unfilled slot with a reason — so the machinery exists,
  unused, and nothing paid can ever render unlabelled.
- **Donations stay off.** Already the default (`DonationSettings.enabled=False`),
  and they cannot be lawfully collected by an individual in the UAE at all.
- **No affiliate or referral links.** Commission is revenue, even when it looks
  like a link.
- **No "premium" tier, no paid API, no white-label.**
- **No "support us" card, no sponsor enquiry form.**

Set the identity truthfully as a person, not a company:

```
LEGAL_ENTITY=Your full name (personal project)
LEGAL_CONTACT_EMAIL=an address you actually read
PUBLIC_SITE_URL=https://your-subdomain.pages.dev
PRODUCT_NAME=PricePulse
```

The app's startup warning exists to stop you shipping an unnamed operator.
For a personal project, *you* are the operator — say so on the site, in plain
words: "PricePulse is a free personal project by <name>. It sells nothing and
carries no advertising."

## Everything you must still do (these are free)

The licence is the only thing you're deferring. These are not optional:

- **Prices must not mislead.** "Prices checked at HH:MM, DD MMM" on every result
  set, plus the delivery area, plus a source link per row, plus "the retailer's
  price at checkout governs". Consumer-protection exposure does not wait for a
  licence.
- **Arabic summary** of the terms, the privacy note and the "we are a comparison
  site, not the seller" disclosure. A short human translation is enough.
- **Scrape politely.** Public pages only, real User-Agent with a contact URL,
  honour robots.txt, one fetch per 30–60 min per storefront, aggressive caching,
  no logins, no bot-wall circumvention.
- **Publish a takedown address** and honour it within days. This is the cheapest
  insurance against the letter you don't want.
- **PDPL basics** still apply to search terms, delivery area and the consent
  cookie: notice, provable consent, retention, a contact route.
- **Keep the honesty rule.** A platform that failed is reported as failed, never
  as "0 results".

## Seven days, ~AED 60

| Day | Do |
|---|---|
| 1 | Pick the 5–6 storefronts that actually work. Run the scraper locally, twice. Verify the failure list is honest. |
| 2 | Write the export step (SQLite → JSON). Add the freshness stamp and per-row source link to the frontend. |
| 3 | Static build + Cloudflare Pages project. Free subdomain live over HTTPS. |
| 4 | Arabic summary, disclaimer line, takedown address, set the env identity. Re-run: `cli.py --list-platforms`, `test_engine_fixes.py`, `test_ads_media_donations_legal.py`. |
| 5 | Launch it to 30–50 people (r/dubai, Dubai WhatsApp groups, your network). |
| 6–7 | Watch the log surface daily. Fix or drop the top three broken platforms. Post one "cheapest basket this week" image built from your own data. |

Cost so far: **AED 0**, or **AED 40–60** once you attach a real domain.

## The trigger list — the exact moment you buy the licence

Buy it before, not after, any of these:

1. The first retailer or delivery app agrees to pay for a slot.
2. The first brand agrees to pay for a price report.
3. You add affiliate links, a subscription, or a paid API.
4. You put a company name, "we", "our service", or a trade name on the site.
5. You invoice anyone, from any account, for anything related to PricePulse.

Note that (5) is the real boundary, not the website. **Being paid for this work
is itself the licensed/commercial act** — taking a sponsorship into a personal
bank account, or a friend's company, is not a loophole; it is the same offence
with worse paperwork and no defence. If someone wants to pay you before you have
the licence, the only clean shapes are: they hire you (employment, their visa and
payroll), or they wait until your licence is issued.

The e-Trader at ~AED 1,370 is then a *month one* cost funded by a customer who
has already said yes — which is a far better position than paying it up front on
a guess.

## Things that look like loopholes and are not

| Idea | Why it fails |
|---|---|
| "It's a hobby" while running ads or taking sponsor money | Revenue is the test, not the label. The moment money moves, the label is evidence against you. |
| Take sponsorships as a personal bank transfer / cash / crypto | Unlicensed commercial activity either way, now with undeclared income. |
| Affiliate links only — "it's not advertising" | Commission is revenue, and the link is promotion of a third party. |
| AdSense / programmatic on a personal account | Still advertising revenue, still commercial, still needs a licence — and adds tracking you told users you don't do. |
| Register a foreign company (US LLC, Estonian OÜ) and "operate from there" | You're in the UAE, providing to UAE customers; the activity is here. Doesn't cure the local requirement, and it makes banking and payments worse. |
| Free-zone "e-commerce is licence-free" | No — the zone licence *is* the licence, from AED ~5,555/yr. |
| Donations instead of ads | Prohibited for an individual in the UAE outright. The app refuses for a reason. |
| Ask a licensed friend to "put it on their licence" | Only lawful if it genuinely is their business — they take the revenue, the liability and the control. A paper arrangement is a false declaration. |
| Cheap emirate home-business scheme | Worth one phone call: some emirates publish home-business schemes with low base fees (figures as low as ~AED 100–1,200 appear in older guides), but most are **UAE nationals only** and the totals with approvals usually exceed AED 200. Ask, don't assume. |

## The two free phone calls worth making this week

Both cost nothing and both change the plan:

1. **Dubai DET / Invest in Dubai** — "which activity code covers a website that
   compares supermarket prices, and what does a non-commercial version need, if
   anything?" Get the answer in writing (email/ticket), keep it.
2. **National Media Authority** — "does a site that publishes no advertising and
   takes no payment need a media licence or an Advertiser Permit?" Keep the reply.

A written "nothing needed for a non-commercial site" is worth more than any
argument you could make later, and a written "you need X" costs you nothing to
have asked before launch.

## What this plan deliberately does not do

- It does not show a price as live when it is a snapshot.
- It does not adopt a trade name, "we", or a logo that implies a company.
- It does not take a single dirham, in any form.
- It does not claim a licence exemption — it stays outside the licensed activity
  by staying outside commercial activity, and says so on the page.
