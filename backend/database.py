"""
PostgreSQL database for tracking grocery price history and trends on Supabase.
"""
import os
from datetime import datetime, timedelta
from typing import List, Dict, Optional
try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
    _HAS_PSYCOPG2 = True
except ImportError:
    psycopg2 = None
    RealDictCursor = None
    _HAS_PSYCOPG2 = False
try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(): pass

# Load environment variables
load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

# Sane upper bound for a grocery item price in AED. Prices above this are
# parser garbage (e.g. a concatenated string like "52.7273" or an unrelated
# product's price — even the priciest groceries stay under AED 1,000).
# Records above this bound are skipped on save and excluded from
# history/stats/trends queries so the charts stay meaningful.
MAX_SANE_PRICE = 1000.0


def _is_db_available():
    """Check if the database is configured and reachable."""
    return bool(DATABASE_URL) and _HAS_PSYCOPG2


def get_connection():
    """Get a database connection."""
    if not DATABASE_URL:
        raise ValueError("DATABASE_URL environment variable is not set")
    if not _HAS_PSYCOPG2:
        raise ValueError("psycopg2 not installed — run: pip install psycopg2-binary")
    conn = psycopg2.connect(DATABASE_URL)
    return conn


def init_db():
    """Initialize the database schema."""
    if not _is_db_available():
        return
    conn = get_connection()
    cursor = conn.cursor()

    # Price history table - stores every scraped price
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS price_history (
            id SERIAL PRIMARY KEY,
            search_query TEXT NOT NULL,
            platform TEXT NOT NULL,
            product_title TEXT NOT NULL,
            price_aed DOUBLE PRECISION NOT NULL,
            original_price_aed DOUBLE PRECISION,
            offer_type TEXT,
            offer_badge TEXT,
            product_url TEXT,
            scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Products table - deduplicated product catalog
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id SERIAL PRIMARY KEY,
            platform TEXT NOT NULL,
            product_title TEXT NOT NULL,
            product_url TEXT,
            first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(platform, product_title)
        )
    """)

    # Indexes for fast queries
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_price_history_query 
        ON price_history(search_query)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_price_history_platform 
        ON price_history(platform)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_price_history_scraped_at 
        ON price_history(scraped_at)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_price_history_product 
        ON price_history(platform, product_title)
    """)

    conn.commit()
    cursor.close()
    conn.close()


def save_search_results(query: str, products: list):
    """
    Save search results to the database.
    
    Args:
        query: The search query
        products: List of GroceryProduct objects
    """
    if not _is_db_available():
        return
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now()

    for product in products:
        # Guard against parser garbage (absurd prices) so history stays sane.
        if product.price_aed <= 0 or product.price_aed > MAX_SANE_PRICE:
            continue
        # Save to price history
        cursor.execute("""
            INSERT INTO price_history 
            (search_query, platform, product_title, price_aed, original_price_aed, 
             offer_type, offer_badge, product_url, scraped_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            query,
            product.platform,
            product.title,
            product.price_aed,
            product.original_price_aed,
            product.offer.offer_type.value if product.offer else None,
            product.offer.badge_text if product.offer else None,
            product.url,
            now,
        ))

        # Upsert products catalog
        cursor.execute("""
            INSERT INTO products (platform, product_title, product_url, first_seen, last_seen)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT(platform, product_title) 
            DO UPDATE SET last_seen = EXCLUDED.last_seen, product_url = COALESCE(EXCLUDED.product_url, products.product_url)
        """, (
            product.platform,
            product.title,
            product.url,
            now,
            now,
        ))

    conn.commit()
    cursor.close()
    conn.close()


def get_price_history(
    platform: Optional[str] = None,
    query: Optional[str] = None,
    days: int = 30,
    limit: int = 100,
) -> List[Dict]:
    """
    Get price history for products.
    
    Args:
        platform: Filter by platform name
        query: Filter by search query
        days: Number of days to look back
        limit: Max results
    
    Returns:
        List of price history records
    """
    if not _is_db_available():
        return []
    conn = get_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    since = datetime.now() - timedelta(days=days)

    sql = """
        SELECT * FROM price_history 
        WHERE scraped_at >= %s AND price_aed <= %s
    """
    params = [since, MAX_SANE_PRICE]

    if platform:
        sql += " AND platform = %s"
        params.append(platform)

    if query:
        sql += " AND search_query LIKE %s"
        params.append(f"%{query}%")

    sql += " ORDER BY scraped_at DESC LIMIT %s"
    params.append(limit)

    cursor.execute(sql, params)
    rows = cursor.fetchall()
    cursor.close()
    conn.close()

    return [dict(row) for row in rows]


def get_price_trends(
    product_title: str,
    platform: Optional[str] = None,
    days: int = 30,
) -> List[Dict]:
    """
    Get price trend for a specific product over time.
    
    Args:
        product_title: Product title to track
        platform: Filter by platform
        days: Number of days to look back
    
    Returns:
        List of {date, price} records for charting
    """
    if not _is_db_available():
        return []
    conn = get_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    since = datetime.now() - timedelta(days=days)

    sql = """
        SELECT CAST(scraped_at AS DATE)::text as date, 
               MIN(price_aed) as min_price,
               MAX(price_aed) as max_price,
               AVG(price_aed) as avg_price,
               COUNT(*) as sample_count
        FROM price_history 
        WHERE product_title LIKE %s AND scraped_at >= %s AND price_aed <= %s
    """
    params = [f"%{product_title}%", since, MAX_SANE_PRICE]

    if platform:
        sql += " AND platform = %s"
        params.append(platform)

    sql += " GROUP BY CAST(scraped_at AS DATE) ORDER BY date"

    cursor.execute(sql, params)
    rows = cursor.fetchall()
    cursor.close()
    conn.close()

    result = []
    for row in rows:
        d = dict(row)
        if d.get("avg_price") is not None:
            d["avg_price"] = float(d["avg_price"])
        result.append(d)

    return result


def get_cheapest_over_time(
    query: str,
    days: int = 30,
) -> List[Dict]:
    """
    Get the cheapest option for a query over time.
    
    Returns:
        List of {date, platform, product_title, price} for the cheapest item each day
    """
    if not _is_db_available():
        return []
    conn = get_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    since = datetime.now() - timedelta(days=days)

    # Use DISTINCT ON in PostgreSQL to select the row with the minimum price per day.
    # Note that the order of columns in ORDER BY must begin with the DISTINCT ON columns.
    sql = """
        SELECT DISTINCT ON (CAST(scraped_at AS DATE))
               CAST(scraped_at AS DATE)::text as date,
               platform,
               product_title,
               price_aed,
               original_price_aed,
               offer_badge
        FROM price_history 
        WHERE search_query LIKE %s AND scraped_at >= %s AND price_aed > 0 AND price_aed <= %s
        ORDER BY CAST(scraped_at AS DATE), price_aed ASC
    """

    cursor.execute(sql, [f"%{query}%", since, MAX_SANE_PRICE])
    rows = cursor.fetchall()
    cursor.close()
    conn.close()

    return [dict(row) for row in rows]


def get_price_stats(
    query: str,
    days: int = 30,
) -> Dict:
    """
    Get price statistics for a query.
    
    Returns:
        Dict with min, max, avg, platforms count, etc.
    """
    if not _is_db_available():
        return {}
    conn = get_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    since = datetime.now() - timedelta(days=days)

    sql = """
        SELECT 
            MIN(price_aed) as lowest_price,
            MAX(price_aed) as highest_price,
            AVG(price_aed) as avg_price,
            COUNT(DISTINCT platform) as platform_count,
            COUNT(DISTINCT product_title) as product_count,
            COUNT(*) as total_records
        FROM price_history 
        WHERE search_query LIKE %s AND scraped_at >= %s AND price_aed > 0 AND price_aed <= %s
    """

    cursor.execute(sql, [f"%{query}%", since, MAX_SANE_PRICE])
    row = cursor.fetchone()
    cursor.close()
    conn.close()

    if row:
        d = dict(row)
        if d.get("avg_price") is not None:
            d["avg_price"] = float(d["avg_price"])
        return d
    return {}


def get_all_tracked_queries() -> List[str]:
    """Get all unique search queries that have been tracked."""
    if not _is_db_available():
        return []
    conn = get_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT DISTINCT search_query FROM price_history ORDER BY search_query")
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return [row["search_query"] for row in rows]


def get_platform_comparison(query: str, days: int = 30) -> List[Dict]:
    """
    Get average price per platform for a query.
    """
    if not _is_db_available():
        return []
    conn = get_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    since = datetime.now() - timedelta(days=days)

    sql = """
        SELECT platform,
               AVG(price_aed) as avg_price,
               MIN(price_aed) as min_price,
               MAX(price_aed) as max_price,
               COUNT(*) as product_count
        FROM price_history 
        WHERE search_query LIKE %s AND scraped_at >= %s AND price_aed > 0 AND price_aed <= %s
        GROUP BY platform
        ORDER BY avg_price ASC
    """

    cursor.execute(sql, [f"%{query}%", since, MAX_SANE_PRICE])
    rows = cursor.fetchall()
    cursor.close()
    conn.close()

    result = []
    for row in rows:
        d = dict(row)
        if d.get("avg_price") is not None:
            d["avg_price"] = float(d["avg_price"])
        result.append(d)
        
    return result


# Try to initialize the DB on import, but ignore errors if connection fails
# (e.g. during build/test phases when DATABASE_URL is not set or psycopg2 is missing).
try:
    if DATABASE_URL and _HAS_PSYCOPG2:
        init_db()
except Exception as e:
    import logging
    logging.getLogger("database").warning(f"Could not connect to initialize database: {e}")
