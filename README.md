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
| Talabat (tMart) | `talabat` | talabat.com |
| Grandiose | `grandiose` | grandiose.ae |
| Union Coop | `unioncoop` | unioncoop.ae |
| Deliveroo HOP | `deliveroo` | deliveroo.ae |
| El Grocer | `elgrocer` | elgrocer.com *(disabled — search API returns empty)* |
| Smiles Grocery | `smiles` | smiles.ae *(defunct — redirects to 404)* |
| Viva Grocery | `viva` | viva.ae *(offline — TLS rejected)* |

## Features

- 🔍 **Real scraping** — Playwright-based, intercepts both DOM and API responses
- 🚫 **Honest platform coverage** — defunct/broken storefronts (El Grocer, Smiles, Viva) are excluded by default instead of silently returning 0 results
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
- 📢 **Ad-ready** — Placeholder ad slots in header, results, and footer for future monetization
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
python app.py
# Open http://localhost:8000 in your browser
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
- **Quick actions** — One-click links to Swagger `/docs`, `/api/platforms`, `/api/version`, `/api/dev/info`, health check

### Dev API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/dev/info` | GET | Environment/build info |
| `/api/dev/feedback` | POST | Submit feedback `{message, category}` |
| `/api/ads/config` | GET | Ad slot configuration (for future ad network) |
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

- Scraping takes 30-60 seconds per item (12 browsers run concurrently)
- Some platforms may block headless browsers — results vary by platform
- Offer detection works by comparing current vs original prices and reading badge elements
- All data is real scraped data — no mock/fake data is used
- The app defaults to dark mode for all new visitors
- Ad slots are present but disabled by default; enable them in `/api/ads/config` when ready
