"""Asking to join a group, and the answer.

The mirror image of the invitation flow in test_groups_invitations.py:
there the staff reach out, here the student reaches in. Two properties
carry most of the weight - a group nobody opened stays invisible, and an
application never enrols anyone by itself.

Accounts are created straight in the database, as in
test_groups_invitations.py: registration is IP rate limited and every
test here shares one TestClient address.
"""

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


def make_group(client, name="Digitaltechnik 2", *, open_for_requests=True, parent_id=None):
    group = client.post(
        "/api/admin/groups",
        json={
            "name": name,
            "description": "Course group",
            "is_open_for_requests": open_for_requests,
            "parent_id": parent_id,
        },
    ).json()
    return group


def apply_to(client, group_id, message="Registered late"):
    return client.post(f"/api/groups/{group_id}/join-request", json={"message": message})


def is_member(username, group_id):
    from app.database import SessionLocal
    from app.models import User, user_groups

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        return (
            db.query(user_groups)
            .filter(user_groups.c.user_id == user.id, user_groups.c.group_id == group_id)
            .first()
            is not None
        )
    finally:
        db.close()


# ---- What is visible to ask about -------------------------------------


def test_groups_are_not_browsable_until_opened(client):
    """The default that keeps a fresh account from being handed a
    directory of every cohort on the installation."""
    as_admin(client)
    make_group(client, "Internal Admins", open_for_requests=False)

    make_user("student", "student@example.com")
    login(client, "student")
    assert client.get("/api/groups/open").json() == []


def test_an_opened_group_is_browsable_with_no_membership_details(client):
    as_admin(client)
    group = make_group(client)

    make_user("student", "student@example.com")
    login(client, "student")
    listed = client.get("/api/groups/open").json()
    assert [entry["name"] for entry in listed] == ["Digitaltechnik 2"]
    entry = listed[0]
    assert entry["is_member"] is False
    assert entry["request_status"] is None
    # Deliberately absent: this endpoint is readable by every account.
    assert "member_count" not in entry
    assert "instructors" not in entry


def test_applying_to_a_closed_group_reads_as_not_found(client):
    """404 rather than 403 - "no" and "no, and by the way this course is
    real" are different answers, and only one of them is safe here."""
    as_admin(client)
    group = make_group(client, "Internal Admins", open_for_requests=False)

    make_user("student", "student@example.com")
    login(client, "student")
    assert apply_to(client, group["id"]).status_code == 404


# ---- Applying ---------------------------------------------------------


def test_applying_does_not_enrol_anyone(client):
    """The whole difference between this and an invitation link."""
    as_admin(client)
    group = make_group(client)

    make_user("student", "student@example.com")
    login(client, "student")
    response = apply_to(client, group["id"])
    assert response.status_code == 201, response.text
    assert response.json()["request_status"] == "pending"
    assert is_member("student", group["id"]) is False


def test_applying_twice_is_a_no_op_rather_than_an_error(client):
    """A double-click is not a mistake worth reporting to the person who
    made it."""
    as_admin(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    login(client, "student")

    first = apply_to(client, group["id"])
    second = apply_to(client, group["id"])
    assert second.status_code == 201
    assert second.json()["request_id"] == first.json()["request_id"]


def test_a_member_cannot_apply_again(client):
    as_admin(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    client.post(
        f"/api/admin/groups/{group['id']}/members", json={"identifiers": ["student@example.com"]}
    )

    login(client, "student")
    assert apply_to(client, group["id"]).status_code == 409


def test_a_guest_is_told_to_register(client):
    as_admin(client)
    group = make_group(client)

    client.cookies.clear()
    assert client.post("/api/auth/guest").status_code == 200
    assert client.get("/api/groups/open").json() == []
    response = apply_to(client, group["id"])
    assert response.status_code == 403
    assert "Register" in response.json()["detail"]


def test_withdrawing_a_pending_request_frees_it_to_be_made_again(client):
    as_admin(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    login(client, "student")

    request_id = apply_to(client, group["id"]).json()["request_id"]
    assert client.delete(f"/api/groups/join-requests/{request_id}").status_code == 200
    assert client.get("/api/groups/open").json()[0]["request_status"] is None
    assert apply_to(client, group["id"]).status_code == 201


def test_one_person_cannot_withdraw_another_persons_request(client):
    as_admin(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    make_user("nosy", "nosy@example.com")

    login(client, "student")
    request_id = apply_to(client, group["id"]).json()["request_id"]

    login(client, "nosy")
    assert client.delete(f"/api/groups/join-requests/{request_id}").status_code == 404


# ---- Reviewing --------------------------------------------------------


def test_approving_enrols_the_applicant(client):
    as_admin(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    login(client, "student")
    apply_to(client, group["id"])

    login(client, "root")
    pending = client.get("/api/group-requests").json()
    assert len(pending) == 1
    assert pending[0]["username"] == "student"
    assert pending[0]["message"] == "Registered late"

    approved = client.post(f"/api/group-requests/{pending[0]['id']}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["decided_by_username"] == "root"
    assert is_member("student", group["id"]) is True


def test_rejecting_explains_itself_to_the_applicant(client):
    as_admin(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    login(client, "student")
    request_id = apply_to(client, group["id"]).json()["request_id"]

    login(client, "root")
    client.post(
        f"/api/group-requests/{request_id}/reject",
        json={"note": "Wrong term - ask again in April"},
    )

    login(client, "student")
    entry = client.get("/api/groups/open").json()[0]
    assert entry["request_status"] == "rejected"
    assert entry["decision_note"] == "Wrong term - ask again in April"
    assert is_member("student", group["id"]) is False


def test_a_rejected_applicant_may_apply_again_on_the_same_row(client):
    as_admin(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    login(client, "student")
    request_id = apply_to(client, group["id"]).json()["request_id"]

    login(client, "root")
    client.post(f"/api/group-requests/{request_id}/reject", json={"note": "Not this term"})

    login(client, "student")
    again = apply_to(client, group["id"], message="It is April now")
    assert again.status_code == 201
    assert again.json()["request_id"] == request_id
    assert again.json()["request_status"] == "pending"

    login(client, "root")
    pending = client.get("/api/group-requests").json()
    assert len(pending) == 1
    # The old refusal must not still be stamped on a fresh application.
    assert pending[0]["message"] == "It is April now"
    assert pending[0]["decision_note"] is None
    assert pending[0]["decided_by_username"] is None


def test_a_decided_request_cannot_be_decided_twice(client):
    as_admin(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    login(client, "student")
    request_id = apply_to(client, group["id"]).json()["request_id"]

    login(client, "root")
    client.post(f"/api/group-requests/{request_id}/approve", json={})
    second = client.post(f"/api/group-requests/{request_id}/reject", json={})
    assert second.status_code == 409


def test_an_instructor_only_sees_requests_for_the_groups_they_teach(client):
    as_admin(client)
    mine = make_group(client, "My Course")
    theirs = make_group(client, "Someone Else's Course")
    make_user("teacher", "teacher@example.com")
    client.post(
        f"/api/admin/groups/{mine['id']}/instructors", json={"identifiers": ["teacher@example.com"]}
    )
    make_user("student", "student@example.com")

    login(client, "student")
    apply_to(client, mine["id"])
    other_request = apply_to(client, theirs["id"]).json()["request_id"]

    login(client, "teacher")
    visible = client.get("/api/group-requests").json()
    assert [entry["group_name"] for entry in visible] == ["My Course"]
    # And cannot act on the one they were not shown, by id.
    assert client.post(f"/api/group-requests/{other_request}/approve", json={}).status_code == 404


def test_an_instructor_of_an_umbrella_reviews_for_its_children(client):
    """Teaching assignments walk down the tree everywhere else (see
    services/groups.py); the review inbox has to agree."""
    as_admin(client)
    umbrella = make_group(client, "FPGA Vision Lab", open_for_requests=False)
    term = make_group(client, "Term 2026", parent_id=umbrella["id"])
    make_user("teacher", "teacher@example.com")
    client.post(
        f"/api/admin/groups/{umbrella['id']}/instructors",
        json={"identifiers": ["teacher@example.com"]},
    )
    make_user("student", "student@example.com")
    login(client, "student")
    apply_to(client, term["id"])

    login(client, "teacher")
    visible = client.get("/api/group-requests").json()
    assert [entry["group_name"] for entry in visible] == ["Term 2026"]


def test_a_plain_user_cannot_open_the_review_inbox(client):
    as_admin(client)
    make_group(client)
    make_user("student", "student@example.com")

    login(client, "student")
    assert client.get("/api/group-requests").status_code == 403


def test_pending_count_shows_up_on_the_admin_group_list(client):
    as_admin(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    login(client, "student")
    apply_to(client, group["id"])

    login(client, "root")
    listed = client.get("/api/admin/groups").json()
    entry = next(item for item in listed if item["id"] == group["id"])
    assert entry["pending_request_count"] == 1
    assert entry["is_open_for_requests"] is True


def test_my_requests_survives_the_group_closing_its_door(client):
    """A pending application must not become invisible to the person who
    made it just because the group stopped accepting new ones."""
    as_admin(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    login(client, "student")
    apply_to(client, group["id"])

    login(client, "root")
    client.patch(f"/api/admin/groups/{group['id']}", json={"is_open_for_requests": False})

    login(client, "student")
    assert client.get("/api/groups/open").json() == []
    mine = client.get("/api/groups/my-requests").json()
    assert len(mine) == 1
    assert mine[0]["request_status"] == "pending"


# ---- The point of the whole thing -------------------------------------


def test_approval_opens_a_restricted_board(client):
    """End to end: the student who cannot see a board asks, is approved,
    and the board appears - which is the reason both halves of this
    feature were built."""
    as_admin(client)
    lab_id = client.post(
        "/api/labs",
        json={
            "name": "Cyclone V Board",
            "description": "FPGA board",
            "backend_url": "http://10.30.70.23:5003",
            "is_public": True,
        },
    ).json()["id"]
    client.patch(f"/api/labs/{lab_id}/access-policy", json={"access_policy": "groups"})
    group = make_group(client, "Thesis Students")
    client.post(
        f"/api/admin/groups/{group['id']}/quotas",
        json={"lab_id": lab_id, "time_allowed_seconds": 1200},
    )

    make_user("student", "student@example.com")
    login(client, "student")
    assert "Cyclone V Board" not in {lab["name"] for lab in client.get("/api/labs").json()}
    request_id = apply_to(client, group["id"]).json()["request_id"]

    login(client, "root")
    client.post(f"/api/group-requests/{request_id}/approve", json={})

    login(client, "student")
    assert "Cyclone V Board" in {lab["name"] for lab in client.get("/api/labs").json()}
