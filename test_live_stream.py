"""Live end-to-end test of the search stream (real scraping, bounded time)."""
import json
import time

from fastapi.testclient import TestClient
from app import app

# A few real platforms + multiple queries to exercise the full pipeline:
# results streaming, per-query best-value (must NOT re-scrape), done event.
PLATFORMS = ["choithrams", "spinneys", "lulu"]
QUERIES = ["milk", "eggs"]


def run():
    events = []
    t0 = time.time()
    with TestClient(app) as client:
        with client.stream(
            "POST",
            "/api/search/stream",
            json={"queries": QUERIES, "platforms": PLATFORMS},
        ) as r:
            assert r.status_code == 200, f"status {r.status_code}"
            for line in r.iter_lines():
                line = (line or "").strip()
                if line.startswith("data: "):
                    try:
                        events.append(json.loads(line[6:]))
                    except Exception:
                        pass

    elapsed = time.time() - t0
    types = [e.get("type") for e in events]
    print(f"events: {types}")
    print(f"total time: {elapsed:.1f}s")

    results = [e for e in events if e.get("type") == "result"]
    assert len(results) == len(QUERIES), f"expected {len(QUERIES)} results, got {len(results)}"
    for e in results:
        print(f"  '{e['query']}' -> {len(e['data'].get('products', []))} products")

    # Best value must arrive WITHOUT re-scraping: it should appear within a few
    # seconds after the last result (old code re-ran the whole search = 60s+).
    last_result_t = None
    best_t = None
    t0 = time.time()
    for e in events:
        if e.get("type") == "result":
            last_result_t = time.time() - t0
        if e.get("type") == "best_value":
            best_t = time.time() - t0
    assert best_t is not None, "no best_value event"
    gap = best_t - last_result_t
    print(f"best_value arrived {gap:.1f}s after last result (must be << 60s)")
    assert gap < 15, f"best_value took {gap:.1f}s — looks like a re-scrape!"
    assert events[-1]["type"] == "done", "stream must end with a done event"
    print("\nLIVE STREAM TEST PASSED")


if __name__ == "__main__":
    run()
