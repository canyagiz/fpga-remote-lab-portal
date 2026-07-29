"""Usage log, dashboard aggregates, quotas, and the bitstream archive."""

from datetime import datetime, timedelta

import pytest

from tests.helpers import login, register
from tests.test_groups_invitations import as_admin, make_user


@pytest.fixture()
def archive_dir(tmp_path, monkeypatch):
    """Point the archive at a throwaway directory for the whole test.

    services/bitstreams.py reads this setting on every call rather than
    caching it, so patching the settings object is enough - no import
    ordering games needed.
    """
    from app.config import settings

    monkeypatch.setattr(settings, "bitstream_archive_dir", str(tmp_path / "archive"))
    return tmp_path / "archive"


def first_lab_id():
    from app.database import SessionLocal
    from app.models import Lab

    db = SessionLocal()
    try:
        return db.query(Lab).order_by(Lab.id).first().id
    finally:
        db.close()


def make_reservation(
    user_id,
    lab_id,
    *,
    status="completed",
    started=None,
    ended=None,
    origin_ip="10.0.0.5",
    user_agent="Mozilla/5.0 (TestClient)",
):
    from app.database import SessionLocal
    from app.models import Reservation, ReservationStatus

    db = SessionLocal()
    try:
        reservation = Reservation(
            user_id=user_id,
            lab_id=lab_id,
            status=ReservationStatus(status),
            usage_start_time=started,
            usage_end_time=ended,
            hardware_started_at=started,
            origin_ip=origin_ip,
            user_agent=user_agent,
        )
        db.add(reservation)
        db.commit()
        return reservation.id
    finally:
        db.close()


# ---- Usage log --------------------------------------------------------


def test_usage_log_lists_sessions_with_origin_and_duration(client):
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    lab_id = first_lab_id()
    start = datetime.utcnow() - timedelta(hours=2)
    make_reservation(alice, lab_id, started=start, ended=start + timedelta(minutes=4))

    page = client.get("/api/admin/usage").json()
    assert page["total"] == 1
    row = page["rows"][0]
    assert row["username"] == "alice"
    assert row["origin_ip"] == "10.0.0.5"
    assert row["duration_seconds"] == 240
    assert row["bitstream_count"] == 0


def test_usage_log_filters_and_paginates(client):
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    bob = make_user("bob", "bob@example.com")
    lab_id = first_lab_id()
    for _ in range(3):
        make_reservation(alice, lab_id)
    make_reservation(bob, lab_id, origin_ip="192.168.1.9")

    assert client.get("/api/admin/usage", params={"user_id": alice}).json()["total"] == 3
    assert client.get("/api/admin/usage", params={"search": "192.168"}).json()["total"] == 1
    assert client.get("/api/admin/usage", params={"search": "bob"}).json()["total"] == 1
    assert client.get("/api/admin/usage", params={"status": "cancelled"}).json()["total"] == 0

    page = client.get("/api/admin/usage", params={"limit": 2}).json()
    # `total` is the size of the whole result, not of the page - getting
    # this wrong is what makes a paginated table say "2 of 2" forever.
    assert page["total"] == 4
    assert len(page["rows"]) == 2


def test_usage_detail_includes_agent_and_groups(client):
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    group = client.post("/api/admin/groups", json={"name": "Course"}).json()
    client.post(f"/api/admin/groups/{group['id']}/members", json={"user_ids": [alice]})
    reservation_id = make_reservation(alice, first_lab_id())

    detail = client.get(f"/api/admin/usage/{reservation_id}").json()
    assert detail["user_agent"] == "Mozilla/5.0 (TestClient)"
    assert detail["groups"] == ["Course"]
    assert detail["bitstreams"] == []


def test_instructor_cannot_open_a_session_outside_their_groups(client):
    as_admin(client)
    group = client.post("/api/admin/groups", json={"name": "Mine"}).json()
    teacher_id = make_user("teacher", "teacher@example.com")
    student = make_user("student", "student@example.com")
    stranger = make_user("stranger", "stranger@example.com")
    client.post(f"/api/admin/groups/{group['id']}/instructors", json={"user_ids": [teacher_id]})
    client.post(f"/api/admin/groups/{group['id']}/members", json={"user_ids": [student]})

    lab_id = first_lab_id()
    mine = make_reservation(student, lab_id)
    theirs = make_reservation(stranger, lab_id)

    login(client, "teacher")
    assert client.get("/api/instructor/usage").json()["total"] == 1
    assert client.get(f"/api/instructor/usage/{mine}").status_code == 200
    # 404 rather than 403: a different status would confirm that a session
    # they may not see exists.
    assert client.get(f"/api/instructor/usage/{theirs}").status_code == 404


def test_instructor_with_no_groups_sees_nothing(client):
    as_admin(client)
    teacher_id = make_user("teacher", "teacher@example.com")
    group = client.post("/api/admin/groups", json={"name": "Course"}).json()
    client.post(f"/api/admin/groups/{group['id']}/instructors", json={"user_ids": [teacher_id]})
    client.delete(f"/api/admin/groups/{group['id']}")

    other = make_user("student", "student@example.com")
    make_reservation(other, first_lab_id())

    from app.database import SessionLocal
    from app.models import User, UserRole

    db = SessionLocal()
    try:
        # Deleting the group cascaded the assignment away but left the
        # role; that account must still see nothing rather than everything.
        db.query(User).filter(User.username == "teacher").first().role = UserRole.instructor
        db.commit()
    finally:
        db.close()

    login(client, "teacher")
    assert client.get("/api/instructor/usage").json()["total"] == 0


# ---- Dashboard --------------------------------------------------------


def test_overview_aggregates(client):
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    lab_id = first_lab_id()
    start = datetime(2026, 7, 20, 14, 0, 0)
    make_reservation(alice, lab_id, started=start, ended=start + timedelta(minutes=5))
    make_reservation(alice, lab_id, started=start + timedelta(days=1), ended=start + timedelta(days=1, minutes=3))

    overview = client.get("/api/admin/overview", params={"days": 3650}).json()
    assert overview["total_sessions"] == 2
    assert overview["total_seconds_used"] == 480
    assert overview["per_lab"][0]["count"] == 2
    assert len(overview["daily_total"]) == 2
    # Monday 14:00 - date(2026, 7, 20) is a Monday, so weekday 0.
    assert {"weekday": 0, "hour": 14, "count": 1} in overview["heatmap"]
    assert sum(bucket["count"] for bucket in overview["duration_histogram"]) == 2
    assert overview["top_users"][0]["username"] == "alice"
    assert overview["latest_uses"][0]["username"] == "alice"


def test_overview_excludes_sessions_outside_the_window(client):
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    old = datetime.utcnow() - timedelta(days=400)
    make_reservation(alice, first_lab_id(), started=old, ended=old + timedelta(minutes=1))

    assert client.get("/api/admin/overview", params={"days": 30}).json()["total_sessions"] == 0
    assert client.get("/api/admin/overview", params={"days": 3650}).json()["total_sessions"] == 1


# ---- Quotas -----------------------------------------------------------


def resolve_quota(username, lab_id, access_type=None):
    from app.database import SessionLocal
    from app.models import Lab, ReservationAccessType, User
    from app.services import quota

    if access_type is None:
        access_type = ReservationAccessType.demo

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        return quota.resolve(db, user, db.get(Lab, lab_id), access_type)
    finally:
        db.close()


def test_quota_defaults_to_the_global_session_length(client):
    from app.config import settings

    as_admin(client)
    make_user("alice", "alice@example.com")
    resolved = resolve_quota("alice", first_lab_id())
    assert resolved.time_allowed_seconds == settings.demo_session_duration_seconds
    assert resolved.source_group_id is None


def test_group_quota_applies_and_the_most_generous_wins(client):
    as_admin(client)
    lab_id = first_lab_id()
    alice = make_user("alice", "alice@example.com")

    short = client.post("/api/admin/groups", json={"name": "Short"}).json()
    long_group = client.post("/api/admin/groups", json={"name": "Long"}).json()
    client.post(f"/api/admin/groups/{short['id']}/quotas", json={"lab_id": lab_id, "time_allowed_seconds": 120})
    client.post(
        f"/api/admin/groups/{long_group['id']}/quotas",
        json={"lab_id": lab_id, "time_allowed_seconds": 900, "priority": 1},
    )

    client.post(f"/api/admin/groups/{short['id']}/members", json={"user_ids": [alice]})
    assert resolve_quota("alice", lab_id).time_allowed_seconds == 120

    # Being added to a second course must never shorten someone's sessions.
    client.post(f"/api/admin/groups/{long_group['id']}/members", json={"user_ids": [alice]})
    resolved = resolve_quota("alice", lab_id)
    assert resolved.time_allowed_seconds == 900
    assert resolved.priority == 1
    assert resolved.source_group_id == long_group["id"]


def test_quota_on_a_parent_group_reaches_its_children(client):
    as_admin(client)
    lab_id = first_lab_id()
    alice = make_user("alice", "alice@example.com")

    umbrella = client.post("/api/admin/groups", json={"name": "Umbrella"}).json()
    term = client.post("/api/admin/groups", json={"name": "Term", "parent_id": umbrella["id"]}).json()
    client.post(f"/api/admin/groups/{umbrella['id']}/quotas", json={"lab_id": lab_id, "time_allowed_seconds": 600})
    client.post(f"/api/admin/groups/{term['id']}/members", json={"user_ids": [alice]})

    assert resolve_quota("alice", lab_id).time_allowed_seconds == 600


def test_duplicate_quota_for_the_same_group_and_lab_is_rejected(client):
    as_admin(client)
    lab_id = first_lab_id()
    group = client.post("/api/admin/groups", json={"name": "Course"}).json()
    body = {"lab_id": lab_id, "time_allowed_seconds": 300}
    assert client.post(f"/api/admin/groups/{group['id']}/quotas", json=body).status_code == 201
    assert client.post(f"/api/admin/groups/{group['id']}/quotas", json=body).status_code == 409


def test_initialization_in_accounting_picks_which_clock_counts():
    from app.models import Reservation
    from app.services.quota import LabQuota, remaining_seconds

    claimed = datetime.utcnow() - timedelta(seconds=100)
    programmed = datetime.utcnow() - timedelta(seconds=40)
    reservation = Reservation(usage_start_time=claimed, hardware_started_at=programmed)

    off = LabQuota(300, 5, False, None)
    on = LabQuota(300, 5, True, None)

    # Off: only the 40s since the board actually became theirs is billed.
    assert 255 <= remaining_seconds(reservation, off) <= 262
    # On: the whole 100s the board was unavailable to anyone else is.
    assert 195 <= remaining_seconds(reservation, on) <= 202


def test_queue_order_follows_priority_then_arrival(client):
    from app.database import SessionLocal
    from app.models import Reservation, ReservationStatus
    from app.services.queue import renumber_queue

    as_admin(client)
    lab_id = first_lab_id()
    slow = make_user("slow", "slow@example.com")
    fast = make_user("fast", "fast@example.com")

    priority_group = client.post("/api/admin/groups", json={"name": "Priority"}).json()
    client.post(
        f"/api/admin/groups/{priority_group['id']}/quotas",
        json={"lab_id": lab_id, "time_allowed_seconds": 300, "priority": 1},
    )
    client.post(f"/api/admin/groups/{priority_group['id']}/members", json={"user_ids": [fast]})

    db = SessionLocal()
    try:
        earlier = Reservation(
            user_id=slow,
            lab_id=lab_id,
            status=ReservationStatus.pending,
            created_at=datetime.utcnow() - timedelta(minutes=5),
        )
        later = Reservation(
            user_id=fast,
            lab_id=lab_id,
            status=ReservationStatus.pending,
            created_at=datetime.utcnow(),
        )
        db.add_all([earlier, later])
        db.commit()

        renumber_queue(db, lab_id)
        db.commit()

        positions = {r.user_id: r.queue_position for r in db.query(Reservation).all()}
        # The prioritised user jumps the earlier arrival - and with no
        # quota granted at all, this is plain arrival order.
        assert positions[fast] == 0
        assert positions[slow] == 1
    finally:
        db.close()


# ---- Bitstream archive ------------------------------------------------


def store_bitstream(username, reservation_id, lab_id, content, filename="design.sof", programmed_ok=True):
    from app.database import SessionLocal
    from app.models import Lab, Reservation, User
    from app.services import bitstreams

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        return bitstreams.store(
            db,
            reservation=db.get(Reservation, reservation_id),
            user=user,
            lab=db.get(Lab, lab_id),
            filename=filename,
            content=content,
            programmed_ok=programmed_ok,
        ).id
    finally:
        db.close()


def test_archived_bitstream_is_listed_and_downloadable(client, archive_dir):
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    lab_id = first_lab_id()
    reservation_id = make_reservation(alice, lab_id)
    store_bitstream("alice", reservation_id, lab_id, b"BITSTREAM-A" * 100)

    page = client.get("/api/admin/bitstreams").json()
    assert page["total"] == 1
    row = page["rows"][0]
    assert row["username"] == "alice"
    assert row["has_file"] is True
    assert row["programmed_ok"] is True
    assert row["size_bytes"] == 1100

    download = client.get(f"/api/admin/bitstreams/{row['id']}/download")
    assert download.status_code == 200
    assert download.content == b"BITSTREAM-A" * 100

    # And it shows up on the session it belongs to.
    detail = client.get(f"/api/admin/usage/{reservation_id}").json()
    assert detail["bitstream_count"] == 1
    assert detail["bitstreams"][0]["sha256"] == row["sha256"]


def test_a_row_outliving_its_file_is_reported_not_crashed(client, archive_dir):
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    lab_id = first_lab_id()
    reservation_id = make_reservation(alice, lab_id)
    bitstream_id = store_bitstream("alice", reservation_id, lab_id, b"X" * 2048)

    for path in archive_dir.rglob("*"):
        if path.is_file():
            path.unlink()

    row = client.get("/api/admin/bitstreams").json()["rows"][0]
    assert row["has_file"] is False
    assert client.get(f"/api/admin/bitstreams/{bitstream_id}/download").status_code == 410


def test_identical_uploads_by_two_users_are_reported(client, archive_dir):
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    bob = make_user("bob", "bob@example.com")
    lab_id = first_lab_id()
    shared = b"SAME-BYTES" * 200

    alice_reservation = make_reservation(alice, lab_id)
    bob_reservation = make_reservation(bob, lab_id)
    store_bitstream("alice", alice_reservation, lab_id, shared)
    store_bitstream("bob", bob_reservation, lab_id, shared)

    report = client.get("/api/admin/plagiarism").json()
    assert len(report["clusters"]) == 1
    assert [u["username"] for u in report["clusters"][0]["uploads"]] == ["alice", "bob"]
    assert report["edges"] == [{"source_user_id": alice, "target_user_id": bob, "weight": 1}]


def test_copy_report_ignores_one_persons_repeat_uploads(client, archive_dir):
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    lab_id = first_lab_id()
    reservation_id = make_reservation(alice, lab_id)
    same = b"MINE" * 500
    store_bitstream("alice", reservation_id, lab_id, same)
    store_bitstream("alice", reservation_id, lab_id, same)

    assert client.get("/api/admin/plagiarism").json()["clusters"] == []


def test_copy_report_ignores_a_file_the_staff_uploaded_first(client, archive_dir):
    """A worked example handed to the class is not plagiarism, however
    many students end up with a byte-identical copy of it."""
    as_admin(client)
    lab_id = first_lab_id()
    alice = make_user("alice", "alice@example.com")
    bob = make_user("bob", "bob@example.com")

    from app.database import SessionLocal
    from app.models import User

    db = SessionLocal()
    try:
        root_id = db.query(User).filter(User.username == "root").first().id
    finally:
        db.close()

    starter = b"STARTER-KIT" * 100
    store_bitstream("root", make_reservation(root_id, lab_id), lab_id, starter)
    store_bitstream("alice", make_reservation(alice, lab_id), lab_id, starter)
    store_bitstream("bob", make_reservation(bob, lab_id), lab_id, starter)

    assert client.get("/api/admin/plagiarism").json()["clusters"] == []


def test_copy_report_ignores_empty_uploads(client, archive_dir):
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    bob = make_user("bob", "bob@example.com")
    lab_id = first_lab_id()
    store_bitstream("alice", make_reservation(alice, lab_id), lab_id, b"")
    store_bitstream("bob", make_reservation(bob, lab_id), lab_id, b"")

    assert client.get("/api/admin/plagiarism").json()["clusters"] == []


def test_a_plain_user_cannot_read_the_archive(client, archive_dir):
    as_admin(client)
    make_user("alice", "alice@example.com")
    login(client, "alice")
    assert client.get("/api/admin/bitstreams").status_code == 403
    assert client.get("/api/admin/plagiarism").status_code == 403


def test_uploaded_filenames_cannot_escape_the_archive(client, archive_dir):
    as_admin(client)
    alice = make_user("alice", "alice@example.com")
    lab_id = first_lab_id()
    reservation_id = make_reservation(alice, lab_id)
    store_bitstream(
        "alice", reservation_id, lab_id, b"X" * 64, filename="../../../../etc/cron.d/pwned"
    )

    written = [p for p in archive_dir.rglob("*") if p.is_file()]
    assert len(written) == 1
    # The whole traversal collapsed into a single flat filename inside the
    # reservation's own directory - it never became a path, so it never
    # climbed anywhere. A leading dot is stripped too, so nothing lands as
    # a hidden file either.
    assert written[0].parent == archive_dir / str(reservation_id)
    assert written[0].name.endswith("_etc_cron.d_pwned")
    assert not written[0].name.startswith(".")
