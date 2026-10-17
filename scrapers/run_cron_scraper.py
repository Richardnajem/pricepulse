"""
Background cron scraper script.
Fetches all tracked queries from the database and runs the scrapers to refresh prices.
"""
import sys
import os
import asyncio
import logging
import argparse
from typing import Optional

# Setup path so it finds backend and scrapers
sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))

from backend.database import get_all_tracked_queries
from scrapers.engine import GroceryScraperEngine

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger("scrapers.cron")


async def run_cron(limit: Optional[int] = None):
    logger.info("Starting scheduled background scraping...")
    
    # 1. Fetch queries from Supabase Postgres
    try:
        queries = get_all_tracked_queries()
    except Exception as e:
        logger.error(f"Failed to fetch tracked queries from database: {e}")
        queries = []

    # Fallback to default lists if database is brand new or empty
    if not queries:
        logger.info("No tracked queries in database. Falling back to default list.")
        queries = ["milk", "rice", "bread", "chicken", "eggs", "oil"]
    
    if limit:
        logger.info(f"Limiting execution to top {limit} queries: {queries[:limit]}")
        queries = queries[:limit]
    else:
        logger.info(f"Found {len(queries)} queries to scrape: {queries}")

    # 2. Iterate and trigger scrapers
    # We scrape sequentially to avoid overwhelming browser resource demands on the GHA runner
    for query in queries:
        logger.info(f"Scraping query: '{query}'")
        try:
            # We initialize the engine containing all available platforms
            engine = GroceryScraperEngine()
            result = await engine.search_single(query)
            logger.info(f"Scraped '{query}': {result.total_results} items, errors: {len(result.errors)}")
        except Exception as e:
            logger.error(f"Error scraping query '{query}': {e}", exc_info=True)

    logger.info("Background scraping worker finished.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PricePulse background database cron scraper")
    parser.add_argument("--limit", type=int, help="Limit number of queries to run")
    args = parser.parse_args()
    
    asyncio.run(run_cron(limit=args.limit))
