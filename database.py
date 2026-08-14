"""
SQLite database for tracking grocery price history and trends.
"""
import sqlite3
import json
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from pathlib import Path

DB_PATH = Path(__file__).parent / "grocery_prices.db"


def get_connection() -> sqlite3.Connection:
    """Get a database connection."""
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    """Initialize the database schema."""
    conn = get_connection()
    cursor = conn.cursor()

    # Price history table - stores every scraped price
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS price_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            search_query TEXT NOT NULL,
            platform TEXT NOT NULL,
            product_title TEXT NOT NULL,
            price_aed REAL NOT NULL,
            original_price_aed REAL,
            offer_type TEXT,
            offer_badge TEXT,
            product_url TEXT,
            scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Products table - deduplicated product catalog
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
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
    conn.close()


def save_search_results(query: str, products: list):
    """
    Save search results to the database.
    
    Args:
        query: The search query
        products: List of GroceryProduct objects
    """
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now().isoformat()

    for product in products:
        # Save to price history
        cursor.execute("""
            INSERT INTO price_history 
            (search_query, platform, product_title, price_aed, original_price_aed, 
             offer_type, offer_badge, product_url, scraped_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(platform, product_title) 
            DO UPDATE SET last_seen = ?, product_url = COALESCE(?, product_url)
        """, (
            product.platform,
            product.title,
            product.url,
            now,
            now,
            now,
            product.url,
        ))

    conn.commit()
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
    conn = get_connection()
    cursor = conn.cursor()

    since = (datetime.now() - timedelta(days=days)).isoformat()

    sql = """
        SELECT * FROM price_history 
        WHERE scraped_at >= ?
    """
    params = [since]

    if platform:
        sql += " AND platform = ?"
        params.append(platform)

    if query:
        sql += " AND search_query LIKE ?"
        params.append(f"%{query}%")

    sql += " ORDER BY scraped_at DESC LIMIT ?"
    params.append(limit)

    cursor.execute(sql, params)
    rows = cursor.fetchall()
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
    conn = get_connection()
    cursor = conn.cursor()

    since = (datetime.now() - timedelta(days=days)).isoformat()

    sql = """
        SELECT DATE(scraped_at) as date, 
               MIN(price_aed) as min_price,
               MAX(price_aed) as max_price,
               AVG(price_aed) as avg_price,
               COUNT(*) as sample_count
        FROM price_history 
        WHERE product_title LIKE ? AND scraped_at >= ?
    """
    params = [f"%{product_title}%", since]

    if platform:
        sql += " AND platform = ?"
        params.append(platform)

    sql += " GROUP BY DATE(scraped_at) ORDER BY date"

    cursor.execute(sql, params)
    rows = cursor.fetchall()
    conn.close()

    return [dict(row) for row in rows]


def get_cheapest_over_time(
    query: str,
    days: int = 30,
) -> List[Dict]:
    """
    Get the cheapest option for a query over time.
    
    Returns:
        List of {date, platform, product_title, price} for the cheapest item each day
    """
    conn = get_connection()
    cursor = conn.cursor()

    since = (datetime.now() - timedelta(days=days)).isoformat()

    sql = """
        SELECT DATE(scraped_at) as date,
               platform,
               product_title,
               price_aed,
               original_price_aed,
               offer_badge
        FROM price_history 
        WHERE search_query LIKE ? AND scraped_at >= ? AND price_aed > 0
        GROUP BY DATE(scraped_at)
        HAVING price_aed = MIN(price_aed)
        ORDER BY date
    """

    cursor.execute(sql, [f"%{query}%", since])
    rows = cursor.fetchall()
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
    conn = get_connection()
    cursor = conn.cursor()

    since = (datetime.now() - timedelta(days=days)).isoformat()

    sql = """
        SELECT 
            MIN(price_aed) as lowest_price,
            MAX(price_aed) as highest_price,
            AVG(price_aed) as avg_price,
            COUNT(DISTINCT platform) as platform_count,
            COUNT(DISTINCT product_title) as product_count,
            COUNT(*) as total_records
        FROM price_history 
        WHERE search_query LIKE ? AND scraped_at >= ? AND price_aed > 0
    """

    cursor.execute(sql, [f"%{query}%", since])
    row = cursor.fetchone()
    conn.close()

    if row:
        return dict(row)
    return {}


def get_all_tracked_queries() -> List[str]:
    """Get all unique search queries that have been tracked."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT DISTINCT search_query FROM price_history ORDER BY search_query")
    rows = cursor.fetchall()
    conn.close()
    return [row["search_query"] for row in rows]


def get_platform_comparison(query: str, days: int = 30) -> List[Dict]:
    """
    Get average price per platform for a query.
    """
    conn = get_connection()
    cursor = conn.cursor()

    since = (datetime.now() - timedelta(days=days)).isoformat()

    sql = """
        SELECT platform,
               AVG(price_aed) as avg_price,
               MIN(price_aed) as min_price,
               MAX(price_aed) as max_price,
               COUNT(*) as product_count
        FROM price_history 
        WHERE search_query LIKE ? AND scraped_at >= ? AND price_aed > 0
        GROUP BY platform
        ORDER BY avg_price ASC
    """

    cursor.execute(sql, [f"%{query}%", since])
    rows = cursor.fetchall()
    conn.close()

    return [dict(row) for row in rows]


# Initialize database on import
init_db()
