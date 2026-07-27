"""Cohorts, the instructor role, and invitation links.

Accounts beyond the one that logs in are created straight in the database
rather than through /register: registration is rate limited to 5 attempts
per window per IP (see config.py), and every test here shares the one
TestClient address, so registering a whole class would trip the limiter
rather than test anything about groups.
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


def role_of(username):
    from app.database import SessionLocal
    from app.models import User

    db = SessionLocal()
    try:
        return db.query(User).filter(User.username == username).first().role.value
    finally:
        db.close()


# ---- Groups -----------------------------------------------------------


def test_create_nested_groups_and_counts(client):
    as_admin(client)

    umbrella = client.post("/api/admin/groups", json={"name": "FPGA Vision Lab"}).json()
    term = client.post(
        "/api/admin/groups", json={"name": "Digitaltechnik 2 2026", "parent_id": umbrella["id"]}
    ).json()
    assert term["parent_id"] == umbrella["id"]

    alice = make_user("alice", "alice@example.com")
    resp = client.post(f"/api/admin/groups/{term['id']}/members", json={"user_ids": [alice]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["added"] == ["alice"]

    groups = {g["name"]: g for g in client.get("/api/admin/groups").json()}
    # Enrolment sits on the term, but the umbrella has to report it too or
    # "how big is this course" has no answer at the level people ask it.
    assert groups["Digitaltechnik 2 2026"]["member_count"] == 1
    assert groups["FPGA Vision Lab"]["member_count"] == 0
    assert groups["FPGA Vision Lab"]["total_member_count"] == 1
    assert groups["FPGA Vision Lab"]["depth"] == 0
    assert groups["Digitaltechnik 2 2026"]["depth"] == 1


def test_duplicate_group_name_is_rejected(client):
    as_admin(client)
    assert client.post("/api/admin/groups", json={"name": "Course"}).status_code == 201
    assert client.post("/api/admin/groups", json={"name": "course"}).status_code == 409


def test_group_cannot_be_moved_inside_its_own_subtree(client):
    as_admin(client)
    parent = client.post("/api/admin/groups", json={"name": "Parent"}).json()
    child = client.post("/api/admin/groups", json={"name": "Child", "parent_id": parent["id"]}).json()

    resp = client.patch(f"/api/admin/groups/{parent['id']}", json={"parent_id": child["id"]})
    assert resp.status_code == 400
    assert "subgroup" in resp.json()["detail"]

    assert client.patch(f"/api/admin/groups/{parent['id']}", json={"parent_id": parent["id"]}).status_code == 400


def test_deleting_a_parent_promotes_its_children(client):
    as_admin(client)
    parent = client.post("/api/admin/groups", json={"name": "Parent"}).json()
    child = client.post("/api/admin/groups", json={"name": "Child", "parent_id": parent["id"]}).json()

    assert client.delete(f"/api/admin/groups/{parent['id']}").status_code == 200

    remaining = client.get("/api/admin/groups").json()
    assert [g["name"] for g in remaining] == ["Child"]
    assert remaining[0]["parent_id"] is None
    assert remaining[0]["id"] == child["id"]


def test_bulk_add_by_email_reports_unknown_identifiers(client):
    as_admin(client)
    group = client.post("/api/admin/groups", json={"name": "Course"}).json()
    make_user("alice", "alice@example.com")
    make_user("bob", "bob@example.com")

    resp = client.post(
        f"/api/admin/groups/{group['id']}/members",
        json={"identifiers": ["alice@example.com", "BOB", "ghost@example.com"]},
    ).json()

    assert sorted(resp["added"]) == ["alice", "bob"]
    assert resp["unknown"] == ["ghost@example.com"]

    # Adding the same people again is not an error, just a no-op.
    again = client.post(
        f"/api/admin/groups/{group['id']}/members", json={"identifiers": ["alice"]}
    ).json()
    assert again["already_members"] == ["alice"]
    assert again["added"] == []


def test_deleting_a_group_keeps_its_members(client):
    as_admin(client)
    group = client.post("/api/admin/groups", json={"name": "Course"}).json()
    make_user("alice", "alice@example.com")
    client.post(f"/api/admin/groups/{group['id']}/members", json={"identifiers": ["alice"]})

    client.delete(f"/api/admin/groups/{group['id']}")

    users = {u["username"] for u in client.get("/api/admin/users").json()}
    assert "alice" in users


# ---- Instructor role --------------------------------------------------


def test_assigning_an_instructor_promotes_and_unassigning_demotes(client):
    as_admin(client)
    group = client.post("/api/admin/groups", json={"name": "Course"}).json()
    teacher_id = make_user("teacher", "teacher@example.com")

    client.post(f"/api/admin/groups/{group['id']}/instructors", json={"user_ids": [teacher_id]})
    assert role_of("teacher") == "instructor"

    client.delete(f"/api/admin/groups/{group['id']}/instructors/{teacher_id}")
    # Last group gone, so the role goes too - an instructor with no groups
    # can see nothing anyway.
    assert role_of("teacher") == "user"


def test_instructor_role_survives_login(client):
    """The admin allowlist sync must not treat instructor as "not admin,
    so demote to user" - it used to be the only thing that wrote roles."""
    as_admin(client)
    group = client.post("/api/admin/groups", json={"name": "Course"}).json()
    teacher_id = make_user("teacher", "teacher@example.com")
    client.post(f"/api/admin/groups/{group['id']}/instructors", json={"user_ids": [teacher_id]})

    login(client, "teacher")
    assert role_of("teacher") == "instructor"


def test_instructor_sees_only_their_own_groups_members(client):
    as_admin(client)
    mine = client.post("/api/admin/groups", json={"name": "Mine"}).json()
    theirs = client.post("/api/admin/groups", json={"name": "Theirs"}).json()

    teacher_id = make_user("teacher", "teacher@example.com")
    make_user("student", "student@example.com")
    make_user("stranger", "stranger@example.com")

    client.post(f"/api/admin/groups/{mine['id']}/instructors", json={"user_ids": [teacher_id]})
    client.post(f"/api/admin/groups/{mine['id']}/members", json={"identifiers": ["student"]})
    client.post(f"/api/admin/groups/{theirs['id']}/members", json={"identifiers": ["stranger"]})

    login(client, "teacher")
    members = {m["username"] for m in client.get("/api/instructor/members").json()}
    assert "student" in members
    assert "stranger" not in members
    # Their own account is always in scope, so their test runs stay visible.
    assert "teacher" in members

    # And the admin-only surface stays closed to them.
    assert client.get("/api/admin/users").status_code == 403


def test_instructor_scope_includes_subgroups(client):
    as_admin(client)
    umbrella = client.post("/api/admin/groups", json={"name": "Umbrella"}).json()
    term = client.post("/api/admin/groups", json={"name": "Term", "parent_id": umbrella["id"]}).json()

    teacher_id = make_user("teacher", "teacher@example.com")
    make_user("student", "student@example.com")
    client.post(f"/api/admin/groups/{umbrella['id']}/instructors", json={"user_ids": [teacher_id]})
    client.post(f"/api/admin/groups/{term['id']}/members", json={"identifiers": ["student"]})

    login(client, "teacher")
    members = {m["username"] for m in client.get("/api/instructor/members").json()}
    assert "student" in members
    assert {g["name"] for g in client.get("/api/instructor/groups").json()} == {"Umbrella", "Term"}


def test_plain_user_cannot_reach_the_instructor_panel(client):
    as_admin(client)
    make_user("alice", "alice@example.com")
    login(client, "alice")
    assert client.get("/api/instructor/overview").status_code == 403


def test_role_endpoint_refuses_admin_and_clears_teaching_on_demotion(client):
    as_admin(client)
    group = client.post("/api/admin/groups", json={"name": "Course"}).json()
    teacher_id = make_user("teacher", "teacher@example.com")
    client.post(f"/api/admin/groups/{group['id']}/instructors", json={"user_ids": [teacher_id]})

    # admin is granted through the allowlist, not this endpoint.
    assert client.post(f"/api/admin/users/{teacher_id}/role", json={"role": "admin"}).status_code == 422

    assert client.post(f"/api/admin/users/{teacher_id}/role", json={"role": "user"}).status_code == 200
    assert role_of("teacher") == "user"
    detail = client.get(f"/api/admin/groups/{group['id']}").json()
    assert detail["instructors"] == []


# ---- Invitations ------------------------------------------------------


def test_invitation_enrols_a_new_registration(client):
    as_admin(client)
    group = client.post("/api/admin/groups", json={"name": "Course"}).json()
    invitation = client.post("/api/admin/invitations", json={"group_id": group["id"]}).json()
    assert invitation["url"].endswith(f"/invite/{invitation['token']}")

    info = client.get(f"/api/invitations/{invitation['token']}").json()
    assert info == {
        "valid": True,
        "reason": None,
        "group_name": "Course",
        "allow_register": True,
        "expires_at": None,
        "remaining_uses": None,
    }

    client.cookies.clear()
    register(client, "newbie", "newbie@example.com", invitation_token=invitation["token"])

    login(client, "root")
    detail = client.get(f"/api/admin/groups/{group['id']}").json()
    assert [m["username"] for m in detail["members"]] == ["newbie"]

    redemptions = client.get(f"/api/admin/invitations/{invitation['id']}/redemptions").json()
    assert [r["username"] for r in redemptions] == ["newbie"]


def test_existing_user_accepts_an_invitation(client):
    as_admin(client)
    group = client.post("/api/admin/groups", json={"name": "Course"}).json()
    invitation = client.post("/api/admin/invitations", json={"group_id": group["id"]}).json()
    make_user("alice", "alice@example.com")

    login(client, "alice")
    first = client.post(f"/api/invitations/{invitation['token']}/accept")
    assert first.status_code == 200
    assert "joined" in first.json()["message"]

    # A second click must not burn another use.
    second = client.post(f"/api/invitations/{invitation['token']}/accept")
    assert "already a member" in second.json()["message"]

    login(client, "root")
    listed = client.get("/api/admin/invitations").json()[0]
    assert listed["uses_count"] == 1


def test_expired_and_exhausted_invitations_are_refused(client):
    as_admin(client)
    group = client.post("/api/admin/groups", json={"name": "Course"}).json()

    past = (datetime.utcnow() - timedelta(days=1)).isoformat()
    assert client.post(
        "/api/admin/invitations", json={"group_id": group["id"], "expires_at": past}
    ).status_code == 400

    limited = client.post(
        "/api/admin/invitations", json={"group_id": group["id"], "max_uses": 1}
    ).json()
    make_user("alice", "alice@example.com")
    make_user("bob", "bob@example.com")

    login(client, "alice")
    assert client.post(f"/api/invitations/{limited['token']}/accept").status_code == 200

    login(client, "bob")
    resp = client.post(f"/api/invitations/{limited['token']}/accept")
    assert resp.status_code == 400
    assert client.get(f"/api/invitations/{limited['token']}").json()["valid"] is False


def test_registration_survives_an_invalid_invitation_token(client):
    """A stale link must not cost someone their account - only their
    automatic enrolment."""
    register(client, "newbie", "newbie@example.com", invitation_token="not-a-real-token")
    assert role_of("newbie") == "user"


def test_disabling_an_invitation_keeps_the_people_it_already_enrolled(client):
    as_admin(client)
    group = client.post("/api/admin/groups", json={"name": "Course"}).json()
    invitation = client.post("/api/admin/invitations", json={"group_id": group["id"]}).json()
    make_user("alice", "alice@example.com")

    login(client, "alice")
    client.post(f"/api/invitations/{invitation['token']}/accept")

    login(client, "root")
    disabled = client.post(f"/api/admin/invitations/{invitation['id']}/disable").json()
    assert disabled["is_usable"] is False

    detail = client.get(f"/api/admin/groups/{group['id']}").json()
    assert [m["username"] for m in detail["members"]] == ["alice"]


def test_invitation_lookup_leaks_nothing_about_an_unknown_token(client):
    info = client.get("/api/invitations/whatever").json()
    assert info["valid"] is False
    assert info["group_name"] is None
