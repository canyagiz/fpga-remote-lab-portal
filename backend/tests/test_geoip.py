"""Offline IP-to-country lookup, and the map data it feeds.

Uses a three-line fixture database rather than the real 700k-range table:
the logic under test is the range search and the special cases, and a
fixture makes the expected answers something a reader can verify by eye.
"""

import gzip
from datetime import datetime, timedelta

import pytest

from tests.test_groups_invitations import as_admin, make_user
from tests.test_usage_and_bitstreams import first_lab_id, make_reservation

# Note the deliberate absence of the usual documentation ranges
# (192.0.2.0/24, 203.0.113.0/24, 2001:db8::/32): Python classifies those
# as private, so the LOCAL check would swallow them before any country
# lookup happened and every assertion here would test the wrong branch.
FIXTURE = """\
1.0.0.0,1.0.0.255,AU
193.0.0.0,193.255.255.255,DE
194.95.0.0,194.95.255.255,DE
210.128.0.0,210.128.255.255,JP
2a01::,2a01:ffff:ffff:ffff:ffff:ffff:ffff:ffff,FR
"""


@pytest.fixture()
def geo_db(tmp_path, monkeypatch):
    from app.config import settings

    path = tmp_path / "countries.csv.gz"
    with gzip.open(path, "wt") as handle:
        handle.write(FIXTURE)
    # geoip reloads whenever this setting names a different file, so the
    # fixture replaces whatever a previous test left cached.
    monkeypatch.setattr(settings, "geoip_country_db", str(path))
    return path


def test_lookup_resolves_ranges(geo_db):
    from app.services import geoip

    assert geoip.lookup_country("194.95.69.49") == "DE"
    assert geoip.lookup_country("1.0.0.7") == "AU"
    assert geoip.lookup_country("210.128.0.200") == "JP"
    assert geoip.lookup_country("2a01::1") == "FR"


def test_lookup_reports_gaps_and_junk_as_unknown(geo_db):
    from app.services import geoip

    # Between the AU and DE ranges - present in the file's coverage gap.
    assert geoip.lookup_country("8.8.8.8") is None
    assert geoip.lookup_country("not-an-ip") is None
    assert geoip.lookup_country(None) is None
    assert geoip.lookup_country("") is None


def test_private_addresses_are_local_not_a_country(geo_db):
    """The lab's own networks are real sessions with no country - placing
    them on the map would be an invention."""
    from app.services import geoip

    for address in ("10.30.70.20", "192.168.1.5", "172.16.0.1", "127.0.0.1"):
        assert geoip.lookup_country(address) == geoip.LOCAL


def test_missing_database_degrades_instead_of_failing(tmp_path, monkeypatch):
    from app.config import settings
    from app.services import geoip

    monkeypatch.setattr(settings, "geoip_country_db", str(tmp_path / "absent.csv.gz"))
    assert geoip.is_available() is False
    assert geoip.lookup_country("194.95.69.49") is None
    # Private addresses still resolve - that check never touches the table.
    assert geoip.lookup_country("10.0.0.1") == geoip.LOCAL


def test_overview_groups_sessions_by_country(client, geo_db):
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    lab_id = first_lab_id()
    start = datetime.utcnow() - timedelta(hours=1)

    make_reservation(alice, lab_id, started=start, origin_ip="194.95.69.49")
    make_reservation(alice, lab_id, started=start, origin_ip="193.1.2.3")
    make_reservation(alice, lab_id, started=start, origin_ip="210.128.0.9")
    make_reservation(alice, lab_id, started=start, origin_ip="10.30.70.20")
    # No origin at all: booked but never accessed, or made before origins
    # were recorded. Must be counted apart from any country.
    make_reservation(alice, lab_id, started=start, origin_ip=None)

    overview = client.get("/api/admin/overview", params={"days": 3650}).json()
    counts = {entry["country_code"]: entry["count"] for entry in overview["geo"]}

    assert counts == {"DE": 2, "JP": 1, "LOCAL": 1}
    assert overview["geo_unlocated"] == 1
    assert overview["geo_available"] is True
    # Ordered biggest-first, so the client can slice a top-N off the front.
    assert overview["geo"][0]["country_code"] == "DE"


def test_map_data_follows_the_selected_period(client, geo_db):
    """The map is driven by the same window as the charts - a session
    outside the selected range must not appear on it."""
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    lab_id = first_lab_id()
    old = datetime.utcnow() - timedelta(days=200)

    make_reservation(alice, lab_id, started=old, origin_ip="210.128.0.9")

    recent = client.get("/api/admin/overview", params={"days": 30}).json()
    assert recent["geo"] == []

    everything = client.get("/api/admin/overview", params={"days": 3650}).json()
    assert everything["geo"] == [{"country_code": "JP", "count": 1}]


def test_instructor_map_is_limited_to_their_own_groups(client, geo_db):
    as_admin(client)
    group = client.post("/api/admin/groups", json={"name": "Mine"}).json()
    teacher_id = make_user("teacher", "teacher@example.com")
    student = make_user("student", "student@example.com")
    stranger = make_user("stranger", "stranger@example.com")
    client.post(f"/api/admin/groups/{group['id']}/instructors", json={"user_ids": [teacher_id]})
    client.post(f"/api/admin/groups/{group['id']}/members", json={"user_ids": [student]})

    lab_id = first_lab_id()
    make_reservation(student, lab_id, origin_ip="194.95.69.49")
    make_reservation(stranger, lab_id, origin_ip="210.128.0.9")

    from tests.helpers import login

    login(client, "teacher")
    overview = client.get("/api/instructor/overview", params={"days": 3650}).json()
    counts = {entry["country_code"]: entry["count"] for entry in overview["geo"]}
    assert counts == {"DE": 1}


def test_usage_log_can_be_filtered_by_country(client, geo_db):
    """The map's click-through: country is not a column, so this proves
    the derived filter still paginates and counts in SQL rather than
    quietly returning a whole unfiltered page."""
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    lab_id = first_lab_id()

    make_reservation(alice, lab_id, origin_ip="194.95.69.49")
    make_reservation(alice, lab_id, origin_ip="193.1.2.3")
    make_reservation(alice, lab_id, origin_ip="210.128.0.9")
    make_reservation(alice, lab_id, origin_ip="10.30.70.20")
    make_reservation(alice, lab_id, origin_ip=None)

    germany = client.get("/api/admin/usage", params={"country": "DE"}).json()
    assert germany["total"] == 2
    assert {row["origin_ip"] for row in germany["rows"]} == {"194.95.69.49", "193.1.2.3"}

    assert client.get("/api/admin/usage", params={"country": "JP"}).json()["total"] == 1
    # The lab's own networks are selectable too - they are real sessions.
    assert client.get("/api/admin/usage", params={"country": "LOCAL"}).json()["total"] == 1
    # A country nobody has connected from is empty, not everything.
    assert client.get("/api/admin/usage", params={"country": "AU"}).json()["total"] == 0
    # And the filter composes with the others rather than replacing them.
    combined = client.get("/api/admin/usage", params={"country": "DE", "search": "194.95"}).json()
    assert combined["total"] == 1
