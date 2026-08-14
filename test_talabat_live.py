"""Live test: Talabat (the previous hang culprit) must complete within bounds."""
import time

from fastapi.testclient import TestClient
from app import app

PLATFORMS = ["talabat"]
QUERY = "milk"


def run():
    t0 = time.time()
    types = []
    products = 0
    with TestClient(app) as client:
        with client.stream(
            "POST",
            "/api/search/stream",
            json={"queries": [QUERY], "platforms": PLATFORMS},
        ) as r:
            assert r.status_code == 200
            for line in r.iter_lines():
                line = (line or "").strip()
                if line.startswith("data: "):
                    import json
                    ev = json.loads(line[6:])
                    types.append(ev.get("type"))
                    if ev.get("type") == "result":
                        products = len(ev.get("data", {}).get("products", []))
    elapsed = time.time() - t0
    print(f"events: {types}")
    print(f"talabat products: {products}, total time: {elapsed:.1f}s")
    assert types[-1] == "done", "stream must end with done (search completed!)"
    assert elapsed < 150, f"talabat still too slow: {elapsed:.1f}s"
    print("TALABAT LIVE TEST PASSED")


if __name__ == "__main__":
    run()
