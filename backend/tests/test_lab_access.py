"""Boards restricted to specific courses.

The rule under test lives in services/lab_access.py: a lab is reachable
by everyone until an admin switches its access_policy to `groups`, after
which a GroupLabPermission row is what lets a cohort in.

The first test in each section is the one that matters most - it pins the
"nothing changed for anyone who did not ask for this" promise the whole
design rests on.

Accounts are created straight in the database for the same reason
test_groups_invitations.py does it: registration is IP rate limited and
every test here shares one TestClient address.
"""

from datetime import datetime, timedelta

from tests.helpers import login, make_admin, register


def make_user(username, email, role="user"):
    from app.database import SessionLocal
    from app.models import User, UserRole
    from app.security import hash_password

    db = SessionLocal()
    try:
        user = User(
            username=username,
            email=email,
            password_hash=hash_password("Password123"),
            role=UserRole(role),
            two_factor_enabled=False,
        )
        db.add(user)
        db.commit()
        return user.id
    finally:
        db.close()


def as_admin(client):
    register(client, "root", "root@example.com")
    login(client, "root")
    make_admin("root")


def make_lab(client, name="Restricted Board", **overrides):
    payload = {
        "name": name,
        "description": "FPGA board",
        "backend_url": "http://10.30.70.23:5003",
        "is_public": True,
    }
    payload.update(overrides)
    return client.post("/api/labs", json=payload).json()["id"]


def restrict(client, lab_id):
    response = client.patch(
        f"/api/labs/{lab_id}/access-policy", json={"access_policy": "groups"}
    )
    assert response.status_code == 200, response.text
    return response.json()


def lab_names(client):
    return {lab["name"] for lab in client.get("/api/labs").json()}


# ---- The default: nothing changes -------------------------------------


def test_labs_are_open_to_everyone_by_default(client):
    """The promise the migration rests on: a lab nobody has restricted
    behaves exactly as it did before this feature existed, including for
    a user who belongs to no group at all."""
    as_admin(client)
    make_lab(client, "Open Board")
    assert client.get("/api/labs").json()[-1]["access_policy"] == "open"

    make_user("student", "student@example.com")
    login(client, "student")
    assert "Open Board" in lab_names(client)


def test_group_membership_does_not_hide_open_labs(client):
    """A grant on one board must not turn every *other* board into a
    members-only one - the failure mode of treating a missing permission
    row as a denial everywhere."""
    as_admin(client)
    granted = make_lab(client, "Granted Board")
    make_lab(client, "Untouched Board")
    group = client.post("/api/admin/groups", json={"name": "Course A"}).json()
    client.post(
        f"/api/admin/groups/{group['id']}/quotas",
        json={"lab_id": granted, "time_allowed_seconds": 300},
    )

    make_user("outsider", "outsider@example.com")
    login(client, "outsider")
    assert "Untouched Board" in lab_names(client)
    assert "Granted Board" in lab_names(client)


# ---- Restricted labs --------------------------------------------------


def test_restricted_lab_is_hidden_from_non_members(client):
    as_admin(client)
    lab_id = make_lab(client)
    restrict(client, lab_id)

    make_user("outsider", "outsider@example.com")
    login(client, "outsider")
    assert "Restricted Board" not in lab_names(client)


def test_member_with_a_grant_sees_and_can_book_a_restricted_lab(client):
    as_admin(client)
    lab_id = make_lab(client)
    restrict(client, lab_id)
    group = client.post("/api/admin/groups", json={"name": "Course A"}).json()
    client.post(
        f"/api/admin/groups/{group['id']}/quotas",
        json={"lab_id": lab_id, "time_allowed_seconds": 300},
    )
    make_user("student", "student@example.com")
    client.post(
        f"/api/admin/groups/{group['id']}/members",
        json={"identifiers": ["student@example.com"]},
    )

    login(client, "student")
    assert "Restricted Board" in lab_names(client)

    slot = datetime.utcnow() + timedelta(hours=2)
    response = client.post(
        "/api/reservations",
        json={
            "lab_id": lab_id,
            "reservation_date": slot.date().isoformat(),
            "reservation_time": slot.time().replace(microsecond=0).isoformat(),
            "access_type": "demo",
        },
    )
    assert response.status_code == 201, response.text


def test_membership_alone_is_not_enough_without_a_grant(client):
    """Being on a course does not open every restricted board - only the
    ones that course was actually given."""
    as_admin(client)
    lab_id = make_lab(client)
    restrict(client, lab_id)
    group = client.post("/api/admin/groups", json={"name": "Course A"}).json()
    make_user("student", "student@example.com")
    client.post(
        f"/api/admin/groups/{group['id']}/members",
        json={"identifiers": ["student@example.com"]},
    )

    login(client, "student")
    assert "Restricted Board" not in lab_names(client)


def test_a_grant_on_the_umbrella_reaches_a_child_group(client):
    """Quotas already inherit down the tree (services/quota.py); access
    has to inherit the same way or the two would disagree about what one
    row means."""
    as_admin(client)
    lab_id = make_lab(client)
    restrict(client, lab_id)
    umbrella = client.post("/api/admin/groups", json={"name": "FPGA Vision Lab"}).json()
    term = client.post(
        "/api/admin/groups", json={"name": "Term 2026", "parent_id": umbrella["id"]}
    ).json()
    client.post(
        f"/api/admin/groups/{umbrella['id']}/quotas",
        json={"lab_id": lab_id, "time_allowed_seconds": 300},
    )
    make_user("student", "student@example.com")
    client.post(
        f"/api/admin/groups/{term['id']}/members",
        json={"identifiers": ["student@example.com"]},
    )

    login(client, "student")
    assert "Restricted Board" in lab_names(client)


def test_disabling_a_grant_revokes_access_but_keeps_the_quota(client):
    as_admin(client)
    lab_id = make_lab(client)
    restrict(client, lab_id)
    group = client.post("/api/admin/groups", json={"name": "Course A"}).json()
    quota = client.post(
        f"/api/admin/groups/{group['id']}/quotas",
        json={"lab_id": lab_id, "time_allowed_seconds": 900},
    ).json()
    make_user("student", "student@example.com")
    client.post(
        f"/api/admin/groups/{group['id']}/members",
        json={"identifiers": ["student@example.com"]},
    )

    disabled = client.patch(f"/api/admin/quotas/{quota['id']}", json={"enabled": False}).json()
    assert disabled["enabled"] is False
    # The tuned numbers survive being switched off - that is the whole
    # reason this is a flag rather than a delete.
    assert disabled["time_allowed_seconds"] == 900

    login(client, "student")
    assert "Restricted Board" not in lab_names(client)


def test_admins_always_see_restricted_labs(client):
    as_admin(client)
    lab_id = make_lab(client)
    restrict(client, lab_id)
    assert "Restricted Board" in lab_names(client)


def test_instructor_of_the_granted_group_gets_in(client):
    """An instructor has to be able to open the board they teach on
    without enrolling themselves as their own student."""
    as_admin(client)
    lab_id = make_lab(client)
    restrict(client, lab_id)
    group = client.post("/api/admin/groups", json={"name": "Course A"}).json()
    client.post(
        f"/api/admin/groups/{group['id']}/quotas",
        json={"lab_id": lab_id, "time_allowed_seconds": 300},
    )
    make_user("teacher", "teacher@example.com")
    client.post(
        f"/api/admin/groups/{group['id']}/instructors",
        json={"identifiers": ["teacher@example.com"]},
    )

    login(client, "teacher")
    assert "Restricted Board" in lab_names(client)


# ---- The listing is not the boundary ----------------------------------


def test_booking_a_hidden_restricted_lab_directly_is_refused(client):
    """Hiding it from the catalogue is a rendering hint; this is the
    actual gate. Both booking endpoints are checked because they are two
    separate doors into the same hardware."""
    as_admin(client)
    lab_id = make_lab(client)
    restrict(client, lab_id)

    make_user("outsider", "outsider@example.com")
    login(client, "outsider")

    slot = datetime.utcnow() + timedelta(hours=2)
    scheduled = client.post(
        "/api/reservations",
        json={
            "lab_id": lab_id,
            "reservation_date": slot.date().isoformat(),
            "reservation_time": slot.time().replace(microsecond=0).isoformat(),
            "access_type": "demo",
        },
    )
    assert scheduled.status_code == 403, scheduled.text

    immediate = client.post(
        "/api/reservations/access-now", json={"lab_id": lab_id, "access_type": "demo"}
    )
    assert immediate.status_code == 403, immediate.text


def test_restriction_applied_later_closes_an_existing_reservation_out(client):
    """A booking made while the board was open is not a standing key to
    it - access_lab re-checks on every entry."""
    as_admin(client)
    lab_id = make_lab(client)
    make_user("student", "student@example.com")
    login(client, "student")
    booked = client.post(
        "/api/reservations/access-now", json={"lab_id": lab_id, "access_type": "demo"}
    )
    assert booked.status_code == 201, booked.text

    login(client, "root")
    restrict(client, lab_id)

    login(client, "student")
    response = client.get(f"/api/labs/{lab_id}/access")
    assert response.status_code == 403, response.text
    assert "restricted to specific groups" in response.json()["detail"]


def test_restricted_labs_stay_off_the_calendar(client):
    """The calendar carries the lab's name and who is holding it - the
    detail the restriction was meant to keep quiet."""
    as_admin(client)
    lab_id = make_lab(client)
    make_user("insider", "insider@example.com")
    login(client, "insider")
    slot = datetime.utcnow() + timedelta(hours=3)
    client.post(
        "/api/reservations",
        json={
            "lab_id": lab_id,
            "reservation_date": slot.date().isoformat(),
            "reservation_time": slot.time().replace(microsecond=0).isoformat(),
            "access_type": "demo",
        },
    )

    login(client, "root")
    restrict(client, lab_id)

    make_user("outsider", "outsider@example.com")
    login(client, "outsider")
    entries = client.get("/api/reservations/calendar").json()
    assert all(entry["lab_id"] != lab_id for entry in entries)


def test_guest_cannot_reach_a_restricted_lab(client):
    """A guest belongs to no group by construction, so this falls out of
    the rule rather than needing its own branch - worth pinning anyway,
    since guests are the one caller that reaches the catalogue without
    ever having registered."""
    as_admin(client)
    lab_id = make_lab(client)
    restrict(client, lab_id)

    client.cookies.clear()
    started = client.post("/api/auth/guest")
    assert started.status_code == 200, started.text
    assert "Restricted Board" not in lab_names(client)

    response = client.post(
        "/api/reservations/access-now", json={"lab_id": lab_id, "access_type": "demo"}
    )
    assert response.status_code == 403, response.text


# ---- Quota resolution -------------------------------------------------


def test_a_disabled_grant_stops_handing_out_its_session_length(client):
    """On an open lab the flag still has to mean something: a suspended
    row must not keep applying its quota, or the toggle would mean two
    different things depending on the lab it points at."""
    from app.database import SessionLocal
    from app.models import Lab, ReservationAccessType, User
    from app.services import quota as quota_service

    as_admin(client)
    lab_id = make_lab(client, "Open Board")
    group = client.post("/api/admin/groups", json={"name": "Course A"}).json()
    quota = client.post(
        f"/api/admin/groups/{group['id']}/quotas",
        json={"lab_id": lab_id, "time_allowed_seconds": 900},
    ).json()
    make_user("student", "student@example.com")
    client.post(
        f"/api/admin/groups/{group['id']}/members",
        json={"identifiers": ["student@example.com"]},
    )

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == "student").first()
        lab = db.get(Lab, lab_id)
        granted = quota_service.resolve(db, user, lab, ReservationAccessType.demo)
        assert granted.time_allowed_seconds == 900
        assert granted.source_group_id == group["id"]
    finally:
        db.close()

    client.patch(f"/api/admin/quotas/{quota['id']}", json={"enabled": False})

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == "student").first()
        lab = db.get(Lab, lab_id)
        fallback = quota_service.resolve(db, user, lab, ReservationAccessType.demo)
        assert fallback.source_group_id is None
        assert fallback.time_allowed_seconds != 900
    finally:
        db.close()
