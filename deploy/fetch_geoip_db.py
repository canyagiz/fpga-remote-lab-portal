#!/usr/bin/env python3
"""Install (or refresh) the offline IP-to-country database.

The dashboard map needs to turn a session's origin IP into a country. It
does that against a local table so that no student's address is ever sent
to a third-party geolocation service - see backend/app/services/geoip.py.

Source: db-ip.com "IP to Country Lite", published monthly under
CC-BY-4.0. The licence requires attribution, which the dashboard carries
under the map; if you swap in a different database, move that credit
with it.

The file is deliberately not in version control: it is several megabytes
of third-party data with its own monthly cadence, and it is optional -
without it the map simply says so.

Usage (needs network access - run it inside CT210):
    backend/.venv/bin/python deploy/fetch_geoip_db.py

Re-run it every month or two; ranges are reassigned often enough that a
year-old table starts misplacing new networks.
"""

import sys
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_TARGET = _REPO_ROOT / "backend" / "data" / "dbip-country-lite.csv.gz"
_URL_TEMPLATE = "https://download.db-ip.com/free/dbip-country-lite-{year}-{month:02d}.csv.gz"

# A plain CSV of "start,end,country" lines - never executed, only parsed.
# Anything that is not gzip is treated as a failed download rather than
# written to disk.
_GZIP_MAGIC = b"\x1f\x8b"

# db-ip answers urllib's default "Python-urllib/3.x" with a 403 while
# serving the same URL to curl, so the request has to identify itself.
# This says who we actually are rather than impersonating a browser.
_USER_AGENT = "fpga-remote-lab/1.0 (+https://github.com/canyagiz/fpga-remote-lab-portal)"


def _candidate_months() -> list[tuple[int, int]]:
    """This month first, then the previous two.

    The current month's file does not exist until db-ip publishes it, and
    "the newest one that exists" is what we actually want.
    """
    today = date.today()
    months = []
    year, month = today.year, today.month
    for _ in range(3):
        months.append((year, month))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return months


def main() -> int:
    _TARGET.parent.mkdir(parents=True, exist_ok=True)

    for year, month in _candidate_months():
        url = _URL_TEMPLATE.format(year=year, month=month)
        print(f"trying {url}")
        request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                payload = response.read()
        except urllib.error.HTTPError as err:
            print(f"  not available ({err.code})")
            continue
        except urllib.error.URLError as err:
            print(f"  could not reach db-ip: {err.reason}", file=sys.stderr)
            return 1

        if not payload.startswith(_GZIP_MAGIC):
            print("  refused: that response is not a gzip file", file=sys.stderr)
            return 1

        # Written via a temporary file and renamed, so a half-finished
        # download can never be picked up as a working database by a
        # dashboard request landing mid-write.
        temporary = _TARGET.with_suffix(".partial")
        temporary.write_bytes(payload)
        temporary.replace(_TARGET)
        print(f"wrote {_TARGET} ({len(payload) / 1024 / 1024:.1f} MB, {year}-{month:02d})")
        print("Restart the backend to pick it up: systemctl restart fpga-remote-lab")
        return 0

    print("No published database found in the last three months.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
