"""Offline IP-to-country lookup for the dashboard map.

Deliberately offline. The obvious implementation - call a geolocation API
per address - would mean sending every student's IP to a third party on
every dashboard load, which is a privacy decision nobody asked for and a
network round trip we do not need. Instead a country-range table lives on
disk and never leaves it.

The table is db-ip's "IP to Country Lite" CSV (CC-BY-4.0, refreshed
monthly; see deploy/fetch_geoip_db.py). It is not in version control -
it is 4 MB of third-party data with its own update cadence - so this
module degrades to "no country known" when the file is absent rather than
failing, and the dashboard says so.

Resolution is country-level on purpose. City-level geolocation of a
student's home connection is both far less accurate than it looks and far
more personal than a usage dashboard needs.
"""

import bisect
import gzip
import ipaddress
import logging
import threading
from pathlib import Path

from app.config import settings

logger = logging.getLogger("fpga_remote_lab")

# Returned for addresses inside the lab's own networks (RFC1918, loopback,
# link-local). These are real sessions - someone on campus, or the portal
# reaching itself - but they have no country, and mapping them to the
# host's own country would be an invention.
LOCAL = "LOCAL"

# db-ip's own code for "no country known", which is also what we report
# for an address the table does not cover.
UNKNOWN = "ZZ"


class _Table:
    """Sorted range starts + ends + codes, searched with bisect."""

    __slots__ = ("starts", "ends", "codes")

    def __init__(self) -> None:
        self.starts: list[int] = []
        self.ends: list[int] = []
        self.codes: list[str] = []

    def lookup(self, value: int) -> str | None:
        # Rightmost range whose start is <= value; then confirm the value
        # is actually inside it, because the table can have gaps.
        index = bisect.bisect_right(self.starts, value) - 1
        if index < 0 or value > self.ends[index]:
            return None
        return self.codes[index]


_lock = threading.Lock()
# The path the in-memory tables were built from, or None if nothing has
# been loaded yet. Keyed on the path rather than a plain "loaded" flag so
# that pointing the setting at a different file - a freshly downloaded
# monthly table, or a fixture in the test suite - takes effect instead of
# being ignored for the life of the process.
_loaded_path: str | None = None
_v4 = _Table()
_v6 = _Table()


def database_path() -> Path:
    return Path(settings.geoip_country_db).expanduser()


def _parse_v4(text: str) -> int:
    # Hand-rolled rather than ipaddress.IPv4Address: this runs ~1.4M times
    # while loading the table, and the constructor's validation is pure
    # overhead on a file we generated ourselves.
    a, b, c, d = text.split(".")
    return (int(a) << 24) | (int(b) << 16) | (int(c) << 8) | int(d)


def _load() -> None:
    global _loaded_path, _v4, _v6
    path = database_path()
    with _lock:
        if _loaded_path == str(path):
            return
        # Recorded before parsing: a corrupt or missing file must not make
        # every later call retry the load and re-log the failure.
        _loaded_path = str(path)
        _v4 = _Table()
        _v6 = _Table()

        if not path.is_file():
            logger.info(
                "No IP-to-country database at %s - the dashboard map will stay empty. "
                "Run deploy/fetch_geoip_db.py to install one.",
                path,
            )
            return

        opener = gzip.open if path.suffix == ".gz" else open
        count = 0
        try:
            with opener(path, "rt", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    parts = line.rstrip("\n").split(",")
                    if len(parts) != 3:
                        continue
                    start_text, end_text, code = parts
                    try:
                        if ":" in start_text:
                            table = _v6
                            start = int(ipaddress.IPv6Address(start_text))
                            end = int(ipaddress.IPv6Address(end_text))
                        else:
                            table = _v4
                            start = _parse_v4(start_text)
                            end = _parse_v4(end_text)
                    except ValueError:
                        continue
                    table.starts.append(start)
                    table.ends.append(end)
                    table.codes.append(code)
                    count += 1
        except OSError:
            logger.exception("Could not read the IP-to-country database at %s", path)
            return

        # The file ships sorted, but a re-sort is cheap insurance: a table
        # that is even slightly out of order would make bisect return
        # confidently wrong countries rather than fail.
        for table in (_v4, _v6):
            if any(
                table.starts[i] > table.starts[i + 1] for i in range(len(table.starts) - 1)
            ):
                order = sorted(range(len(table.starts)), key=table.starts.__getitem__)
                table.starts = [table.starts[i] for i in order]
                table.ends = [table.ends[i] for i in order]
                table.codes = [table.codes[i] for i in order]

        logger.info("Loaded %d IP-to-country ranges from %s", count, path)


def is_available() -> bool:
    """Whether a database was actually loaded - drives the map's empty state."""
    _load()
    return bool(_v4.starts or _v6.starts)


def lookup_country(ip: str | None) -> str | None:
    """ISO alpha-2 for an address, LOCAL for a private one, None if unknown."""
    if not ip:
        return None

    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return None

    if address.is_private or address.is_loopback or address.is_link_local:
        return LOCAL

    _load()
    table = _v6 if address.version == 6 else _v4
    code = table.lookup(int(address))
    if code is None or code == UNKNOWN:
        return None
    return code
