#!/usr/bin/env python3
"""Live test: search for 'chicken' and analyze scraper results + relevance filtering."""

import sys
import asyncio
import json
import logging

# Configure logging to stdout
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)

async def main():
    from scrapers.engine import GroceryScraperEngine

    # Test with a subset of scrapers for faster results
    engine = GroceryScraperEngine(
        scraper_keys=["noon", "carrefour", "lulu", "choithrams", "spinneys"]
    )

    print("\n" + "=" * 70)
    print("LIVE SEARCH TEST: 'chicken'")
    print("=" * 70)
    print(f"Platforms: {[s.platform_name for s in engine.scrapers]}")
    print()

    result = await engine.search_single("chicken")

    print("\n" + "=" * 70)
    print("RESULTS SUMMARY")
    print("=" * 70)
    print(f"Total products found: {result.total_results}")
    print(f"Platforms searched: {result.platforms_searched}")
    print(f"Platforms succeeded: {result.platforms_succeeded}")
    if result.errors:
        print(f"Errors: {len(result.errors)}")
        for e in result.errors:
            print(f"  - {e[:120]}")

    # Analyze relevance filtering
    print("\n" + "=" * 70)
    print("RELEVANCE ANALYSIS")
    print("=" * 70)

    relevant = [p for p in result.products if p.relevance_score >= 0.15]
    irrelevant = [p for p in result.products if p.relevance_score < 0.15]

    print(f"Relevant products (score >= 0.15): {len(relevant)}")
    print(f"Filtered out (score < 0.15): {len(irrelevant)}")

    if irrelevant:
        print("\n--- Filtered IRRELEVANT products (should NOT appear for 'chicken') ---")
        for p in irrelevant[:10]:
            print(f"  [FILTERED] score={p.relevance_score:.2f} | {p.title[:60]}")

    # Show top relevant products
    print("\n--- Top 15 RELEVANT products (sorted by relevance + price) ---")
    for i, p in enumerate(relevant[:15], 1):
        rel_bar = "█" * int(p.relevance_score * 10)
        print(
            f"  {i:2d}. [{p.platform:15s}] AED {p.price_aed:7.2f} "
            f"rel={p.relevance_score:.2f} {rel_bar:10s} | {p.title[:50]}"
        )

    # Check for specific unwanted items
    unwanted_keywords = ["cucumber", "yogurt", "milk", "rice", "bread", "egg", "fish"]
    print("\n--- Checking for unwanted items ---")
    found_unwanted = []
    for p in result.products:
        title_lower = p.title.lower()
        for kw in unwanted_keywords:
            if kw in title_lower and "chicken" not in title_lower:
                found_unwanted.append((kw, p.title, p.relevance_score))

    if found_unwanted:
        print(f"WARNING: Found {len(found_unwanted)} potentially unwanted products:")
        for kw, title, score in found_unwanted[:5]:
            print(f"  '{kw}' found in: {title[:50]} (score={score:.2f})")
    else:
        print("✓ No unwanted products found - relevance filtering is working!")

    # Platform breakdown
    print("\n--- Products per platform ---")
    platforms = {}
    for p in result.products:
        platforms.setdefault(p.platform, []).append(p)
    for plat, prods in sorted(platforms.items()):
        rel_count = sum(1 for p in prods if p.relevance_score >= 0.15)
        print(f"  {plat:15s}: {len(prods):3d} total, {rel_count:3d} relevant")


if __name__ == "__main__":
    asyncio.run(main())
