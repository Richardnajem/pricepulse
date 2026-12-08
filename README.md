# 🛒 UAE Grocery Price Scanner

Compare grocery prices across **12 UAE grocery platforms** in real time. Find the cheapest options and active deals — all real data, no fakes.

## Platforms Covered

| Platform | Key | URL |
|----------|-----|-----|
| Noon Groceries | `noon` | noon.com/uae-en |
| noon Minutes | `noonminutes` | minutes.noon.com |
| Lulu Hypermarket | `lulu` | luluhypermarket.com |
| Carrefour UAE | `carrefour` | carrefouruae.com |
| Choithrams | `choithrams` | choithrams.com |
| Spinneys | `spinneys` | spinneys.com |
| Kibsons | `kibsons` | kibsons.com |
| Amazon Fresh | `amazon` | amazon.ae |
| Talabat (tMart) | `talabat` | talabat.com *(implemented, off — address prompt not yet solvable; returns 0)* |
| Grandiose | `grandiose` | grandiose.ae |
| Union Coop | `unioncoop` | unioncoop.ae |
| Deliveroo HOP | `deliveroo` | deliveroo.ae |
| Instashop | `instashop` | instashop.com/en-ae *(implemented, off — Cloudflare blocks the automated browser outright)* |
| El Grocer | `elgrocer` | elgrocer.com *(disabled — search API returns empty)* |
| Smiles Grocery | `smiles` | smiles.ae *(defunct — redirects to 404)* |
| Viva Grocery | `viva` | viva.ae *(offline — TLS rejected)* |

## Features

- 🔍 **Real scraping** — Playwright-based, intercepts both DOM and API responses
- 🚫 **Honest platform coverage** — defunct/broken storefronts (El Grocer, Smiles, Viva) are excluded by default instead of silently returning 0 results
- 🍽️ **Food Delivery tab (coming soon)** — the tab is a labelled placeholder until restaurant prices can be scraped honestly; it never shows invented meals or prices. The `/api/food/*` endpoints remain for re-enabling it
- 💰 **Price comparison** — See all prices sorted cheapest-first
- 🏷 **Offer detection** — Discounts, price drops, promo codes, sale badges
- 📊 **Best value ranking** — Automatically finds the cheapest option per item
- 🔀 **Multi-item search** — Search for multiple groceries at once
- 🌐 **Web UI** — Modern dark-first interface with streaming results, responsive on phones/tablets/PCs
- 📍 **Location-aware** — Delivery area selector (defaults to M44, Mussafah) that emulates the shopper's zone for pricing
- 💰 **UAE Dirham** — All prices parsed and displayed in AED (د.إ); foreign currencies are rejected by the scrapers
- 💻 **CLI** — Rich terminal interface for quick searches
- 🌙 **Dark mode default** — Eye-friendly dark theme, toggleable to light
- 📱 **Mobile-optimized** — Responsive from 320px phones to 1440px desktops
- 🛠 **Developer mode** — Add `?dev=true` for debug panel, env info, feedback/complaint submission
- 📢 **Real ad placement engine** — header, in-results, inline, desktop-rail, phone-anchor and footer slots served by a rotating, targeted, consent-aware inventory (`backend/ads.py`) that always labels what it shows
- 📦 **Two versions** — Public deployment version and developer version with full tooling

## Setup

```bash
# Install dependencies
pip install -r requirements.txt

# Install Playwright browsers
python -m playwright install chromium
```

## Usage

### Live Launcher (Windows)

Double-click **`live.bat`** for a one-click setup + menu. It auto-creates a virtual
environment, installs dependencies (first run only), and installs the Playwright
Chromium browser if missing.

```bat
live.bat                  REM Launch the web app in your browser (default, no prompt)
live.bat menu             REM Show the interactive launcher menu
live.bat web              REM Launch web app + open browser
live.bat cli              REM Interactive CLI
live.bat search milk rice REM CLI search for items
live.bat setup            REM Force-reinstall dependencies
```

### Web App

```bash
python backend/app.py
# Open http://localhost:8000 in your browser (or just double-click live.bat)
```

Features:
- Type items and press Enter/comma to add tags
- Toggle platforms on/off
- Click Search — results stream in as they're scraped
- Best Value picks shown automatically for multi-item searches

### CLI

```bash
# Single item
python cli.py milk

# Multiple items
python cli.py "milk" "rice" "chicken"

# Specific platforms
python cli.py --platforms noon,lulu potato

# List platforms
python cli.py --list-platforms

# Interactive mode (no args)
python cli.py
```

## How It Works

1. Each scraper launches a headless Chromium browser via Playwright
2. Navigates to the platform's search page for your query
3. Intercepts API responses (JSON) AND parses DOM elements for maximum coverage
4. Detects offers by comparing current vs original prices and reading badge elements
5. Results are sorted by price (cheapest first) with offer badges highlighted
6. For multi-item searches, the engine ranks best value per item

## Support / Donate links (set your own)

The public support card ships with **no payment link** — it says "support links coming later"
rather than sending visitors somewhere unverified. To set yours:

1. Run the app and open `http://localhost:8000/?dev=true`
2. Open the 🛠 dev panel → **☕ Support / Donate Links**
3. Paste your Buy Me a Coffee / Ko-fi / PayPal URL(s) and hit **Save Support Links**

The links are stored server-side in `support_links.json` (git-ignored) via `GET/POST /api/support`
and appear on the card immediately for every visitor. Non-`http(s)` values are rejected.

## Ads — the placement engine

`backend/ads.py` owns the whole ad book: **slots** (a page position bound to a
gallery preset), **creatives** (image, video or sandboxed HTML, with a schedule,
rotation weight, priority tier, impression caps and contextual targeting) and
**serving** (deterministic smooth-weighted rotation, one decision per page view).
The page asks `POST /api/ads/placements` for a decision and renders exactly that.

House rules the code enforces:

- **Every creative carries a disclosure** (`Sponsored` / `House ad`); an
  unlabelled creative cannot be added to the book and is never served.
- **Contextual targeting only** — search term, platform, delivery area, device.
  No cross-site identifier, no interest profile, no third-party tag.
- **Consent-gated** — without `pp-cookie-consent: accepted` only house messages
  are eligible, never a paid placement (enforced server-side *and* in the UI).
- **Honest empty slots** — if nothing is eligible the slot is hidden and the
  reason (`out of schedule`, `daily frequency cap reached`, `targeting
  mismatch`, `no eligible creative`, …) is returned instead of a fake ad.
- **Impressions are counted on view** — the browser records one only after the
  creative has been ≥50% visible for a second; clicks are counted on click.
- **Fail closed** — if the placement API is unreachable the UI hides every slot
  rather than leaving an empty box or inventing a creative.

| Endpoint | What it does |
|---|---|
| `POST /api/ads/placements` | Resolve every slot for a page view (`{device, query, location, consent, visitor}`) |
| `POST /api/ads/impression` / `POST /api/ads/click` | Count a delivered impression / a click (unknown creatives are refused) |
| `GET /api/ads/admin` | The ad book + per-creative delivery, clicks and CTR |
| `GET /api/ads/inventory`, `POST /api/ads/slots`, `POST /api/ads/creatives` | Edit slots and creatives (assets are validated against slot geometry) |
| `POST /api/ads/creatives/{id}/fit` | Resize an uploaded creative to its slot exactly (Pillow / FFmpeg) |
| `GET /ads.txt` | IAB authorisation file generated from the inventory |
| `GET /api/contact` | The public contact card + advertising-enquiry record |
| `POST /api/contact` | Save the advertising email, pitch, email template, phone, location, website and media-kit link (dev panel; `DELETE` restores the shipped defaults) |

Set `ADS_ADMIN_TOKEN` in production to require the same value in an
`X-Ads-Token` header on every inventory-changing call (`POST`/`DELETE` under
`/api/ads`, including the dev-panel preview) and on `POST`/`DELETE
/api/contact`. Leave it unset for local use; the dev panel stores the token once
and sends it on both.

## Contact & advertising enquiries

The public **Contact Us** card carries an **📢 Advertise on PricePulse** block: the
pitch, an *Advertise with us* button that opens the advertiser's email app with a
pre-filled subject and body, and an optional media-kit link. It is rendered from
one server-side record (`contact_links.json`, git-ignored) served by `/api/contact`,
so the same address appears in production and on every device.

Set it without touching code:

1. Run the app and open `http://localhost:8000/?dev=true`
2. 🛠 dev panel → **📬 Contact & advertising**
3. Fill the advertising email (and optionally support email, phone, location,
   website, media-kit link, pitch, and the advertiser email template under
   *Advanced*) — the card preview updates as you type
4. **💾 Save to server** — the public card and `/ads.txt` use it immediately

Empty fields are hidden rather than filled with a made-up value, and while the
shipped `support@pricepulse.ae` default is still in place the panel says so
(**Reset** returns to it). Validation happens server-side: a malformed address is
refused with the reason instead of being published.

## Scraping speed

Three deliberate, honest optimisations (nothing is faked or skipped silently):

| Knob | Default | What it does |
|---|---|---|
| shared browser session | on | one Chromium launch per request instead of one per item |
| `SEARCH_CACHE_TTL_SECONDS` | `120` | identical searches (same items, platforms and delivery area) reuse a result for that long, labelled `cached` with its age in the UI |
| `SCRAPER_FAILURE_THRESHOLD` / `SCRAPER_COOLDOWN_SECONDS` | `2` / `180` | a platform that fails twice in a row is paused for the cooldown, reported as `skipped` in `errors`, and retried afterwards — a recovered site returns without a restart |

`SCRAPER_TIMEOUT_SECONDS` (default `60`) and `BROWSER_CHANNEL` (`chrome` or
`chromium`) are also configurable. Cached results are never written to the price
history twice.

## Cheapest way to put it online

| Option | Cost | What you get |
|---|---|---|
| **Cloudflare quick tunnel** (this PC) | **$0** | `https://*.trycloudflare.com` URL from your machine; full scraping works while the PC is on. Download `cloudflared.exe` into `tools/` and run `tools\cloudflared.exe tunnel --url http://127.0.0.1:8000` |
| **Oracle Cloud Always Free** | **$0** | 2 OCPU / 12 GB ARM VM — plenty for Chromium, but DIY setup (Docker + Caddy/TLS) and free capacity can be reclaimed if idle |
| **Contabo Cloud VPS 4** | ~$4.40/mo (24-mo term) | 4 vCPU / 8 GB — cheapest clearly-priced DIY host with real headroom |
| **Koyeb Eco-medium** | ~$10.71/mo | 2 GB managed, private GitHub + Dockerfile, public HTTPS URL |
| **Fly.io 2 GB** | ~$13.39/mo | Managed machines, Docker deploy, no free tier any more |
| **Render Standard** | $25/mo | 2 GB — Render's **Free/Starter tiers are 512 MB, too small** for 12 Chromium scrapers |

Don't use free web-service tiers (512 MB, sleep after inactivity) for the scraper: Playwright needs
~1 GB per browser process. Concurrency is the real limit — cap simultaneous scrapers before scaling RAM.

## Deploy as Website

### Option 1: Docker (Recommended)

```bash
# Build and run with Docker Compose
docker compose up -d

# Or build and run manually
docker build -t pricepulse .
docker run -p 8000:8000 --shm-size=2gb pricepulse
```

Open http://localhost:8000

### Option 2: Railway (One-Click Deploy)

1. Push to GitHub
2. Go to [railway.app](https://railway.app)
3. Click "New Project" → "Deploy from GitHub"
4. Select your repo — Railway auto-detects the `Dockerfile`
5. Set environment variables if needed (PORT is auto-set by Railway)
6. Your app is live at `https://your-app.up.railway.app`

### Option 3: Render (Free Tier)

1. Push to GitHub
2. Go to [render.com](https://render.com)
3. "New Web Service" → connect your repo
4. Settings:
   - **Build Command:** `pip install -r requirements.txt && python -m playwright install chromium && python -m playwright install-deps chromium`
   - **Start Command:** `python -m uvicorn app:app --host 0.0.0.0 --port $PORT`
   - **Health Check Path:** `/health`
5. Deploy!

### Option 4: Fly.io

```bash
fly auth login
fly launch    # auto-detects Dockerfile
fly deploy
```

### Option 5: Vercel (Serverless)

Create `vercel.json`:
```json
{
  "builds": [{ "src": "app.py", "use": "@vercel/python" }],
  "routes": [{ "src": "/(.*)", "dest": "app.py" }]
}
```
Then `vercel deploy --prod`.

### Option 6: Local + Ngrok (Demo URL)

```bash
python app.py &
nrok http 8000
# Share the https://xxxx.ngrok.io URL
```

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `HOST` | `0.0.0.0` | Server bind address |
| `PORT` | `8000` | Server port |
| `ALLOWED_ORIGINS` | `*` | CORS origins (comma-separated) |

### Production Tips

- Use `--workers 2` for uvicorn if you have 2+ CPU cores
- Set `ALLOWED_ORIGINS` to your domain in production
- The SQLite database persists between restarts if you mount a volume
- Playwright Chromium needs ~1GB RAM; allocate 2-4GB total
- The `/health` endpoint is designed for load balancers

## Project Structure

```
├── backend/
│   ├── app.py          # FastAPI web server (API + serves frontend)
│   ├── ads.py          # Ad placement engine (slots, creatives, caps, serving)
│   ├── media.py        # Image/video fitting + validation for ad creatives
│   ├── donations.py    # Donation ledger (permit-gated, webhook-verified)
│   ├── legal.py        # Policies, cookie registry, consent records
│   ├── database.py     # PostgreSQL/Supabase price history storage
│   └── __init__.py
├── frontend/
│   ├── index.html      # Web UI (production + dev mode)
│   ├── vercel.json     # Vercel rewrite rules (optional)
│   └── public/         # Static assets (ads.txt etc.)
├── scrapers/
│   ├── __init__.py
│   ├── models.py       # Data models (GroceryProduct, OfferInfo, etc.)
│   ├── base.py         # Base scraper class
│   ├── engine.py       # Scraper orchestrator + browser launch
│   ├── noon.py         # Noon Groceries
│   ├── noonminutes.py  # noon Minutes
│   ├── lulu.py         # Lulu Hypermarket
│   ├── carrefour.py    # Carrefour UAE
│   ├── choithrams.py   # Choithrams
│   ├── spinneys.py     # Spinneys
│   ├── kibsons.py      # Kibsons
│   ├── amazon.py       # Amazon Fresh
│   ├── talabat.py      # Talababt (tMart)
│   ├── grandiose.py    # Grandiose
│   ├── unioncoop.py    # Union Coop
│   ├── deliveroo.py    # Deliveroo HOP
│   ├── elgrocer.py     # El Grocer (disabled)
│   ├── smiles.py       # Smiles Grocery (disabled)
│   └── viva.py         # Viva Grocery (disabled)
├── cli.py              # CLI interface
├── requirements.txt    # Python dependencies
├── live.bat            # Windows one-click launcher
├── Procfile            # Heroku/Render process definition
├── feedback.log        # Dev-mode feedback storage (created on use)
└── .env.example        # Environment variable template
```

## Developer Mode

Access the developer panel by adding `?dev=true` to any URL:

```
http://localhost:8000?dev=true
http://localhost:8000/?dev=true
```

### Dev Panel Features

- **🛠 Dev FAB** — Floating button in bottom-right opens the dev panel
- **Environment info** — Python version, Playwright version, OS, port, host, origins
- **Feedback / Complaints** — Submit bugs, scraper issues, wrong prices, feature requests, or complaints directly from the UI (saved to `feedback.log`)
- **📢 Ads — inventory & delivery** — a dashboard over the live ad book: four headline tiles (impressions in the window, clicks + CTR, paid vs house creatives, slots live), then a searchable, filterable creative list (All / Paid / House, sorted by impressions, clicks or A–Z). Each creative shows its slot, priority, weight, disclosure label, schedule, CTR and a delivery meter against its cap, with **Validate** (does the asset fit its slot?), **Fit** (resize it to the slot) and copy-id actions, and the slot list carries geometry and notes. Backed by `/api/ads/admin`. If `ADS_ADMIN_TOKEN` is set, paste it in the panel once — it is stored per device and sent as `X-Ads-Token` on changes. An unfilled slot or unmatched creative is shown as such, never as a placeholder number
- **Quick actions** — One-click links to Swagger `/docs`, `/api/platforms`, `/api/version`, `/api/dev/info`, health check

### Dev API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/dev/info` | GET | Environment/build info |
| `/api/dev/feedback` | POST | Submit feedback `{message, category}` |
| `/api/ads/config` | GET | Legacy single-ad config (the page now uses `/api/ads/placements`) |
| `/api/ads/admin` | GET | Ad inventory + per-creative delivery, clicks, CTR, cap state |
| `/api/ads/creatives/{id}/validate` | POST | Check a creative against its slot's geometry |
| `/api/ads/creatives/{id}/fit` | POST | Resize a creative's asset to its slot and repoint it |
| `/api/health/scrapers` | GET | Full scraper health check (slow) |
| `/api/health/scrapers/stream` | GET | Stream scraper health results via SSE |

## Updating & Pushing to GitHub

### Quick Update Workflow

```bash
# 1. Make your changes

# 2. Test locally
python backend/app.py
# Open http://localhost:8000
# Open http://localhost:8000?dev=true  (dev mode)

# 3. Stage and commit
git add -A
git commit -m "feat: describe your change"

# 4. Push to GitHub
git push origin master
```

### If deployed on Render/Railway/Fly.io

Pushing to `master` (or your deploy branch) auto-triggers a redeploy on most platforms.
- **Render:** Auto-deploys on push (check build logs at render.com dashboard)
- **Railway:** Auto-deploys on push
- **Fly.io:** Run `fly deploy` after push
- **Docker:** Rebuild with `docker compose up -d --build`

### If using Vercel (frontend) + Render (API)

```bash
git push origin master  # Vercel redeploys frontend automatically
                        # Render redeploys API automatically
```

Make sure `frontend/vercel.json` has the correct Render API URL.

### Environment Variables for Production

| Variable | Required | Description |
|----------|----------|-------------|
| `DATABASE_URL` | Yes | PostgreSQL connection string (Supabase) |
| `PORT` | Auto | Set by hosting platform |
| `HOST` | No | Default `0.0.0.0` |
| `ALLOWED_ORIGINS` | No | Comma-separated CORS origins, default `*` |

## Notes

- Scraping takes 30-60 seconds per request (12 pages share one browser; a repeat identical search inside the cache window is instant and labelled as cached)
- Some platforms may block headless browsers — results vary by platform
- Offer detection works by comparing current vs original prices and reading badge elements
- All data is real scraped data — no mock/fake data is used
- The app defaults to dark mode for all new visitors
- Ad slots are present but disabled by default; enable them in `/api/ads/config` when ready
