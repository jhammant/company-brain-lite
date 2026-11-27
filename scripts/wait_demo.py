"""Wait for the local demo's first successful Orbital query before printing its URL."""
import http.client
import json
import sys
import time
from urllib.error import HTTPError
from urllib.request import urlopen


def wait_for_orbital(base_url):
    print("Waiting for Orbital to answer a query...", flush=True)
    start = time.monotonic()
    deadline = start + 15 * 60
    while start < deadline:
        next_poll = min(start + 10, deadline)
        try:
            with urlopen(base_url + "/api/status", timeout=next_poll - start) as response:
                status = json.load(response)
            if isinstance(status, dict) and status.get("orbital") == "up":
                print(f"Company brain demo: {base_url}")
                return
        except HTTPError as exc:
            exc.close()
        except (OSError, http.client.HTTPException, ValueError):
            pass  # The service may still be starting.
        time.sleep(max(0, next_poll - time.monotonic()))
        start = time.monotonic()
    raise SystemExit("Timed out after 15 minutes waiting for Orbital to answer a query.")


if __name__ == "__main__":
    wait_for_orbital(sys.argv[1])
