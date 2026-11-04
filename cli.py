#!/usr/bin/env python3
"""
UAE Grocery Price Scanner - CLI
Compare grocery prices across 12 UAE platforms from the terminal.
"""
import argparse
import asyncio
import sys
import io
import os

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.text import Text
from rich.progress import Progress, BarColumn, SpinnerColumn, TextColumn

from backend import __version__
from scrapers.engine import GroceryScraperEngine
from backend.database import (
    get_price_history, get_price_trends, get_cheapest_over_time,
    get_price_stats, get_all_tracked_queries, get_platform_comparison
)


# Fix Windows encoding for Rich Unicode characters
os.environ["PYTHONIOENCODING"] = "utf-8"
if sys.platform == "win32":
    import codecs
    sys.stdout = codecs.getwriter("utf-8")(sys.stdout.buffer, "replace")
    sys.stderr = codecs.getwriter("utf-8")(sys.stderr.buffer, "replace")
console = Console()


def print_results(result):
    """Print search results in a rich table."""
    if not result.products:
        console.print(f"[yellow]No results found for '{result.query}'[/yellow]")
        console.print("[dim]Note: Some platforms may block headless browsers or have changed their page structure.[/dim]")
        if result.errors:
            for err in result.errors:
                console.print(f"  [red]! {err}[/red]")
        return

    # Summary
    console.print()
    console.print(
        Panel(
            f"[bold green]Found {result.total_results} products[/bold green] "
            f"from {result.platforms_succeeded}/{result.platforms_searched} platforms",
            title=f'>> "{result.query}"',
            border_style="blue",
        )
    )

    # Table
    table = Table(show_header=True, header_style="bold cyan", border_style="dim")
    table.add_column("#", style="dim", width=3)
    table.add_column("Product", max_width=40)
    table.add_column("Platform", style="bold")
    table.add_column("Price (AED)", justify="right", style="bold")
    table.add_column("Original", justify="right", style="dim strike")
    table.add_column("Offer", style="bold yellow")
    table.add_column("Link", style="blue")

    for i, p in enumerate(result.products, 1):
        is_best = i == 1 and p.price_aed > 0
        has_offer = p.offer and p.offer.offer_type != "none"

        price_style = "bold green" if is_best else "bold"
        price = f"[{price_style}]AED {p.price_aed:.2f}[/{price_style}]"

        original = ""
        if p.original_price_aed:
            original = f"[dim strike]AED {p.original_price_aed:.2f}[/dim strike]"

        offer = ""
        if is_best:
            offer += "[bold green]BEST[/bold green] "
        if has_offer:
            badge = p.offer.badge_text or p.offer.offer_type.upper()
            offer += f"[bold yellow]DEAL: {badge}[/bold yellow] "
        if p.offer.promo_code:
            offer += f"[magenta]PROMO: {p.offer.promo_code}[/magenta]"

        link = f"[link={p.url}]View ->[/link]" if p.url else "--"

        table.add_row(
            str(i),
            p.title,
            p.platform,
            price,
            original,
            offer.strip(),
            link,
        )

    console.print(table)

    # Errors
    if result.errors:
        console.print("\n[dim]Platform errors:[/dim]")
        for err in result.errors:
            console.print(f"  [red]! {err}[/red]")


def print_best_value(best_values):
    """Print best value comparison."""
    if not best_values:
        return

    console.print()
    console.print(
        Panel("[bold]BEST VALUE PICKS[/bold]", border_style="green")
    )

    for bv in best_values:
        best = bv.best_price
        console.print(
            f"\n[bold cyan]\"{bv.query}\"[/bold cyan]\n"
            f"  [bold green]Best: AED {best.price_aed:.2f}[/bold green] "
            f"on [bold]{best.platform}[/bold]\n"
            f"  {best.title}\n"
            f"  [dim]Price range: {bv.price_range} | "
            f"Average: AED {bv.average_price:.2f} | "
            f"Available at {len(bv.all_options)} platforms[/dim]"
        )

        if best.url:
            console.print(f"  [link={best.url}][blue]View product ->[/blue][/link]")


def show_tracked_queries():
    """List all tracked search queries."""
    queries = get_all_tracked_queries()
    if not queries:
        console.print("[yellow]No tracked queries yet. Search for items first![/yellow]")
        return

    console.print("\n[bold]Tracked Search Queries:[/bold]\n")
    table = Table(show_header=True, header_style="bold cyan")
    table.add_column("#", style="dim", width=4)
    table.add_column("Query", style="bold")
    
    for i, q in enumerate(queries, 1):
        table.add_row(str(i), q)
    
    console.print(table)
    console.print(f"\n[dim]Total: {len(queries)} queries tracked[/dim]")


def show_price_history(query: str, days: int):
    """Show price history for a query."""
    history = get_price_history(query=query, days=days, limit=50)
    
    if not history:
        console.print(f"[yellow]No price history found for '{query}' in the last {days} days[/yellow]")
        console.print("[dim]Search for items first to build price history![/dim]")
        return

    console.print()
    console.print(
        Panel(
            f"[bold green]{len(history)} records[/bold green] for '{query}' (last {days} days)",
            title="Price History",
            border_style="blue",
        )
    )

    table = Table(show_header=True, header_style="bold cyan", border_style="dim")
    table.add_column("Date", style="dim")
    table.add_column("Platform", style="bold")
    table.add_column("Product", max_width=35)
    table.add_column("Price (AED)", justify="right", style="bold")
    table.add_column("Original", justify="right", style="dim strike")
    table.add_column("Offer", style="bold yellow")

    for h in history:
        date = h.get("scraped_at", "?")[:10]
        platform = h.get("platform", "?")
        title = h.get("product_title", "?")[:35]
        price = h.get("price_aed", 0)
        original = h.get("original_price_aed")
        badge = h.get("offer_badge", "")

        price_str = f"[bold green]AED {price:.2f}[/bold green]"
        orig_str = f"AED {original:.2f}" if original else "--"
        offer_str = f"[yellow]{badge}[/yellow]" if badge else "--"

        table.add_row(date, platform, title, price_str, orig_str, offer_str)

    console.print(table)


def show_price_trends(product: str, days: int):
    """Show price trends for a product."""
    trends = get_price_trends(product, days=days)
    
    if not trends:
        console.print(f"[yellow]No trend data found for '{product}' in the last {days} days[/yellow]")
        console.print("[dim]Search for items multiple times to build trend data![/dim]")
        return

    console.print()
    console.print(
        Panel(
            f"[bold green]{len(trends)} data points[/bold green] for '{product}' (last {days} days)",
            title="Price Trends",
            border_style="blue",
        )
    )

    table = Table(show_header=True, header_style="bold cyan", border_style="dim")
    table.add_column("Date", style="dim")
    table.add_column("Min Price", justify="right", style="bold green")
    table.add_column("Avg Price", justify="right", style="bold")
    table.add_column("Max Price", justify="right", style="bold red")
    table.add_column("Samples", justify="right", style="dim")

    for t in trends:
        table.add_row(
            t.get("date", "?"),
            f"AED {t.get('min_price', 0):.2f}",
            f"AED {t.get('avg_price', 0):.2f}",
            f"AED {t.get('max_price', 0):.2f}",
            str(t.get("sample_count", 0)),
        )

    console.print(table)

    # Simple ASCII chart
    console.print("\n[dim]Price trend:[/dim]")
    prices = [t.get("avg_price", 0) for t in trends]
    if prices:
        min_p, max_p = min(prices), max(prices)
        width = 40
        for i, p in enumerate(prices):
            date = trends[i].get("date", "?")[-5:]
            bar_len = int(((p - min_p) / (max_p - min_p + 0.01)) * width) if max_p > min_p else width // 2
            bar = "#" * max(1, bar_len)
            console.print(f"  {date} | [green]{bar}[/green] AED {p:.2f}")


def show_price_stats(query: str, days: int):
    """Show price statistics for a query."""
    stats = get_price_stats(query, days=days)
    
    if not stats or not stats.get("lowest_price"):
        console.print(f"[yellow]No stats available for '{query}' in the last {days} days[/yellow]")
        console.print("[dim]Search for items first to build statistics![/dim]")
        return

    console.print()
    console.print(
        Panel(
            f"[bold]Price Statistics for '{query}'[/bold] (last {days} days)",
            border_style="green",
        )
    )

    # Stats grid
    console.print(f"\n  [bold green]Lowest Price:[/bold green]  AED {stats.get('lowest_price', 0):.2f}")
    console.print(f"  [bold red]Highest Price:[/bold red] AED {stats.get('highest_price', 0):.2f}")
    console.print(f"  [bold]Average Price:[/bold]   AED {stats.get('avg_price', 0):.2f}")
    console.print(f"  [bold cyan]Platforms:[/bold cyan]      {stats.get('platform_count', 0)}")
    console.print(f"  [bold]Products:[/bold]         {stats.get('product_count', 0)}")
    console.print(f"  [dim]Data Points:[/dim]       {stats.get('total_records', 0)}")

    # Platform comparison
    platforms = get_platform_comparison(query, days=days)
    if platforms:
        console.print("\n[bold]Platform Comparison:[/bold]\n")
        for p in platforms:
            avg = p.get("avg_price", 0)
            console.print(f"  [cyan]{p['platform']:20s}[/cyan] Avg: AED {avg:.2f} ({p.get('product_count', 0)} items)")


def main():
    parser = argparse.ArgumentParser(
        description="UAE Grocery Price Scanner - Compare prices across 12 platforms",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python cli.py milk
  python cli.py "milk" "rice" "chicken"
  python cli.py --platforms noon,lulu potato
  python cli.py --list-platforms
        """,
    )
    # The release rule reads this: one source, backend/__init__.py __version__.
    parser.add_argument(
        "--version", "-V",
        action="version",
        version=f"PricePulse {__version__}",
        help="Show the version and exit",
    )
    parser.add_argument("items", nargs="*", help="Item(s) to search for")
    parser.add_argument(
        "--platforms", "-p",
        help="Comma-separated platform keys (default: all)",
    )
    parser.add_argument(
        "--list-platforms", "-l",
        action="store_true",
        help="List available platforms and exit",
    )
    parser.add_argument(
        "--best-value", "-b",
        action="store_true",
        help="Show best value comparison for multiple items",
    )
    parser.add_argument(
        "--history",
        metavar="QUERY",
        help="Show price history for a query",
    )
    parser.add_argument(
        "--trends",
        metavar="PRODUCT",
        help="Show price trends for a product",
    )
    parser.add_argument(
        "--stats",
        metavar="QUERY",
        help="Show price statistics for a query",
    )
    parser.add_argument(
        "--list-queries",
        action="store_true",
        help="List all tracked search queries",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="Days to look back for history (default: 30)",
    )

    args = parser.parse_args()

    # Price history commands
    if args.list_queries:
        show_tracked_queries()
        return

    if args.history:
        show_price_history(args.history, args.days)
        return

    if args.trends:
        show_price_trends(args.trends, args.days)
        return

    if args.stats:
        show_price_stats(args.stats, args.days)
        return

    # List platforms
    if args.list_platforms:
        console.print("\n[bold]Available platforms:[/bold]\n")
        for p in GroceryScraperEngine.get_available_platforms():
            console.print(f"  [cyan]{p['key']:12s}[/cyan] {p['name']}")
        console.print()
        return

    if not args.items:
        # Interactive mode
        console.print("\n[bold cyan]UAE Grocery Price Scanner[/bold cyan]")
        console.print("[dim]Enter items to search (comma-separated for multiple, or 'quit' to exit)[/dim]\n")

        while True:
            try:
                user_input = console.input("[bold green]Search> [/bold green]").strip()
            except (EOFError, KeyboardInterrupt):
                console.print("\n[dim]Goodbye![/dim]")
                break

            if not user_input or user_input.lower() in ("quit", "exit", "q"):
                console.print("[dim]Goodbye![/dim]")
                break

            queries = [q.strip() for q in user_input.split(",") if q.strip()]
            run_search(queries, args.platforms, best_value=len(queries) > 1)
    else:
        run_search(args.items, args.platforms, best_value=args.best_value or len(args.items) > 1)


def run_search(queries, platforms_str, best_value=False):
    """Execute search with a live progress bar per platform."""
    platforms = None
    if platforms_str:
        platforms = [p.strip() for p in platforms_str.split(",")]

    engine = GroceryScraperEngine(scraper_keys=platforms)
    num_platforms = len(engine.scrapers)

    console.print(f"\n[cyan]>> Scraping {len(queries)} item(s) across {num_platforms} platforms...[/cyan]")
    console.print("[dim]   (This may take 30-60 seconds per item)[/dim]\n")

    try:
        if len(queries) == 1:
            cb = _make_progress(engine)
            try:
                result = asyncio.run(engine.search_single(queries[0], progress_cb=cb))
                print_results(result)
            finally:
                cb.stop()
        else:
            for i, q in enumerate(queries, 1):
                console.print(f"\n[bold cyan]Item {i}/{len(queries)}: {q}[/bold cyan]")
                cb = _make_progress(engine)
                try:
                    result = asyncio.run(engine.search_single(q, progress_cb=cb))
                    print_results(result)
                finally:
                    cb.stop()

            if best_value:
                best = asyncio.run(engine.search_best_value(queries))
                print_best_value(best)
    except Exception as e:
        console.print(f"[red]Error: {e}[/red]")


def _make_progress(engine):
    """Build an async progress callback wired to a rich Progress display.

    Returns a callable (platform, status, payload) the engine invokes as each
    platform starts, finishes, or errors - rendering a live bar per platform.
    """
    progress = Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(bar_width=26),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
    )

    tasks = {}
    for scraper in engine.scrapers:
        tasks[scraper.platform_name] = progress.add_task(
            scraper.platform_name, total=100
        )

    async def callback(platform, status, payload):
        task = tasks.get(platform)
        if task is None:
            return
        if status == "start":
            progress.update(task, description=f"[yellow]{platform}[/yellow]  scanning...", completed=4)
        elif status == "done":
            count = payload or 0
            progress.update(
                task,
                description=f"[green]{platform}[/green]  {count} found",
                completed=100,
            )
        elif status == "error":
            progress.update(task, description=f"[red]{platform}[/red]  error", completed=100)

    progress.start()

    async def wrapped(platform, status, payload):
        try:
            await callback(platform, status, payload)
        except Exception:
            pass

    # Stop the progress display after the search completes
    def stop():
        try:
            progress.stop()
        except Exception:
            pass

    wrapped.stop = stop  # type: ignore[attr-defined]
    return wrapped


if __name__ == "__main__":
    main()
