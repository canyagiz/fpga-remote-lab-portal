"""A group quota has to size the *whole* session, not just the number
handed to the hardware.

Regression tests for a live bug: a group granted 10 minutes on a board
got a 10-minute WebLab session on CT300 (routers/labs.py::access_lab
already resolved the quota), while every other part of the system kept
using the flat board default - so the dashboard counted down 5 minutes,
the sweep reclaimed the board at 5 minutes and closed the hardware
session underneath a student who still had half their time left.
"""

from datetime import datetime, timedelta

from app.database import SessionLocal
from app.models import Reservation
from app.services.queue import sweep_expired_reservations
from tests.helpers import login, make_admin, register

# Comfortably longer than the default lab session (300s, see config.py),
# so any assertion below fails loudly if the default is used instead.
QUOTA_SECONDS = 900


def _admin_with_lab(client):
    register(client, "admin", "admin@example.com")
    login(client, "admin")
    make_admin("admin")
    return client.post(
        "/api/labs", json={"name": "Arty Z7", "description": "FPGA board"}
    ).json()["id"]


def _grant_quota(client, lab_id, email, seconds=QUOTA_SECONDS):
    """Put `email` in a course that holds a `seconds` quota on this board."""
    group = client.post("/api/admin/groups", json={"name": "Course A"}).json()
    client.post(
        f"/api/admin/groups/{group['id']}/quotas",
        json={"lab_id": lab_id, "time_allowed_seconds": seconds},
    )
    client.post(
        f"/api/admin/groups/{group['id']}/members", json={"identifiers": [email]}
    )
    return group["id"]


def _backdate_session(reservation_id, minutes):
    """Pretend the active session started `minutes` ago - both clocks, so
    the result doesn't depend on which one the quota bills against (see
    services/quota.py::session_deadline)."""
    started = datetime.utcnow() - timedelta(minutes=minutes)
    db = SessionLocal()
    try:
        reservation = db.get(Reservation, reservation_id)
        reservation.usage_start_time = started
        reservation.hardware_started_at = started
        db.commit()
    finally:
        db.close()


def _sweep():
    db = SessionLocal()
    try:
        return sweep_expired_reservations(db)
    finally:
        db.close()


def test_session_ends_at_follows_the_group_quota(client):
    lab_id = _admin_with_lab(client)
    register(client, "student", "student@example.com")
    _grant_quota(client, lab_id, "student@example.com")

    login(client, "student")
    resv = client.post("/api/reservations/access-now", json={"lab_id": lab_id}).json()
    _backdate_session(resv["id"], minutes=1)

    mine = client.get("/api/reservations/mine").json()[0]
    started = datetime.fromisoformat(mine["usage_start_time"])
    ends = datetime.fromisoformat(mine["session_ends_at"])
    assert (ends - started).total_seconds() == QUOTA_SECONDS


def test_sweep_leaves_a_quota_session_alone_past_the_board_default(client):
    """The board default is 300s; six minutes in, a 900s grant is still
    mid-session and the board must not be reclaimed."""
    lab_id = _admin_with_lab(client)
    register(client, "student", "student@example.com")
    _grant_quota(client, lab_id, "student@example.com")

    login(client, "student")
    resv = client.post("/api/reservations/access-now", json={"lab_id": lab_id}).json()
    _backdate_session(resv["id"], minutes=6)

    assert _sweep() == 0
    assert client.get("/api/reservations/mine").json()[0]["status"] == "active"


def test_sweep_still_expires_a_session_once_its_quota_runs_out(client):
    """The other half of the same rule: a longer grant delays the sweep,
    it does not switch it off."""
    lab_id = _admin_with_lab(client)
    register(client, "student", "student@example.com")
    _grant_quota(client, lab_id, "student@example.com")

    login(client, "student")
    resv = client.post("/api/reservations/access-now", json={"lab_id": lab_id}).json()
    _backdate_session(resv["id"], minutes=16)

    assert _sweep() == 1
    assert client.get("/api/reservations/mine").json() == []


def test_sweep_uses_the_board_default_without_a_grant(client):
    """Nobody's behaviour changes until an admin actually grants a quota."""
    lab_id = _admin_with_lab(client)
    register(client, "student", "student@example.com")

    login(client, "student")
    resv = client.post("/api/reservations/access-now", json={"lab_id": lab_id}).json()
    _backdate_session(resv["id"], minutes=6)

    assert _sweep() == 1


def test_a_quota_session_occupies_the_board_for_its_full_length(client):
    """The calendar/overlap side of the same number: with a 900s grant the
    holder's window really is 15 minutes wide, so somebody else's booking
    eight minutes in is refused - under the old code that slot looked free
    the moment the default 300s elapsed, handing two people one board."""
    lab_id = _admin_with_lab(client)
    register(client, "student", "student@example.com")
    register(client, "other", "other@example.com")
    _grant_quota(client, lab_id, "student@example.com")

    slot = (datetime.utcnow() + timedelta(hours=2)).replace(second=0, microsecond=0)
    login(client, "student")
    booked = client.post(
        "/api/reservations",
        json={
            "lab_id": lab_id,
            "reservation_date": slot.date().isoformat(),
            "reservation_time": slot.time().isoformat(),
        },
    )
    assert booked.status_code == 201

    login(client, "other")
    later = slot + timedelta(minutes=8)
    clashing = client.post(
        "/api/reservations",
        json={
            "lab_id": lab_id,
            "reservation_date": later.date().isoformat(),
            "reservation_time": later.time().isoformat(),
        },
    )
    assert clashing.status_code == 409

    # And a slot past the full 15 minutes is still bookable.
    clear = slot + timedelta(minutes=16)
    assert (
        client.post(
            "/api/reservations",
            json={
                "lab_id": lab_id,
                "reservation_date": clear.date().isoformat(),
                "reservation_time": clear.time().isoformat(),
            },
        ).status_code
        == 201
    )
