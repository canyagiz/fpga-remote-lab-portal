"""Withholding one experiment inside a board.

A level below test_lab_access.py: that one covers who may hold a board,
this covers what they may run once they do. The property carrying the
most weight is the first test - restrictions subtract, so an installation
that never configures one behaves exactly as it did before this existed.

The second most important is that the refusal happens at the proxy. The
greyed-out button is a courtesy; the 403 is the boundary.
"""

from unittest.mock import patch

from tests.helpers import login, make_admin, register


def make_user(username, email):
    from app.database import SessionLocal
    from app.models import User
    from app.security import hash_password

    db = SessionLocal()
    try:
        user = User(
            username=username,
            email=email,
            password_hash=hash_password("Password123"),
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


def make_lab(client, name="Cyclone IV Lab"):
    return client.post(
        "/api/labs",
        json={
            "name": name,
            "description": "FPGA board",
            "backend_url": "http://10.30.70.23:5001",
            "is_public": True,
        },
    ).json()["id"]


def make_group(client, name="Course A"):
    return client.post("/api/admin/groups", json={"name": name}).json()


def withhold(client, group_id, key, reason=None):
    return client.put(
        f"/api/admin/groups/{group_id}/experiments/{key}",
        json={"enabled": False, "reason": reason},
    )


def open_session(client, lab_id):
    """Put the caller in an active session on the board, the way
    access-now does, so the proxy can attribute traffic to them."""
    response = client.post(
        "/api/reservations/access-now", json={"lab_id": lab_id, "access_type": "demo"}
    )
    assert response.status_code == 201, response.text
    return response.json()


def close_session(client):
    """Hand the board back. Logging out does not do this synchronously -
    the sweep that releases an abandoned session runs on a timer - so a
    test handing one board between two people has to close it explicitly
    or the second person hits "the board is occupied"."""
    for reservation in client.get("/api/reservations/mine").json():
        client.post(f"/api/reservations/{reservation['id']}/complete")


def hardware_post(client, lab_id, action):
    """Drive one hardware action through the observing proxy.

    The upstream call is mocked: CT300 is not reachable from the test
    host, and what is under test is the decision made *before* the
    forward, not the forward itself.
    """
    upstream = type(
        "Resp", (), {"status_code": 200, "content": b"{}", "headers": {}, "json": lambda self: {}}
    )()

    async def fake_request(*args, **kwargs):
        return upstream

    with patch("httpx.AsyncClient.request", new=fake_request):
        return client.post(f"/hw/{lab_id}/{action}", json={})


# ---- The default ------------------------------------------------------


def test_every_experiment_is_available_until_one_is_withheld(client):
    as_admin(client)
    lab_id = make_lab(client)
    make_user("student", "student@example.com")
    login(client, "student")
    open_session(client, lab_id)

    for action in ("prog_invert", "prog_filter", "prog_edge", "img_next"):
        assert hardware_post(client, lab_id, action).status_code == 200, action


def test_the_catalogue_is_listed_for_admins(client):
    as_admin(client)
    catalogue = client.get("/api/admin/experiments").json()
    keys = {entry["key"] for entry in catalogue}
    assert {"invert", "sharpen", "edge", "mnist"} <= keys


def test_generic_board_controls_are_not_in_the_catalogue(client):
    """The drawing pad and the image carousel are board features, not
    course exercises - they must never show up as something to withhold."""
    as_admin(client)
    catalogue = client.get("/api/admin/experiments").json()
    keys = {entry["key"] for entry in catalogue}
    assert "drawing" not in keys
    assert "image_navigation" not in keys


def test_a_group_starts_with_everything_enabled(client):
    as_admin(client)
    group = make_group(client)
    entries = client.get(f"/api/admin/groups/{group['id']}/experiments").json()
    assert entries
    assert all(entry["enabled"] for entry in entries)


# ---- Withholding ------------------------------------------------------


def test_a_withheld_experiment_is_refused_at_the_proxy(client):
    """The actual boundary. The button being greyed out proves nothing -
    this is what a student with the console open runs into."""
    as_admin(client)
    lab_id = make_lab(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    client.post(
        f"/api/admin/groups/{group['id']}/members", json={"identifiers": ["student@example.com"]}
    )
    withhold(client, group["id"], "edge", "Not covered until week 9")

    login(client, "student")
    open_session(client, lab_id)

    refused = hardware_post(client, lab_id, "prog_edge")
    assert refused.status_code == 403, refused.text
    assert "Not covered until week 9" in refused.json()["detail"]

    # The experiments that were not withheld still work - a restriction
    # takes away one thing, not the session.
    assert hardware_post(client, lab_id, "prog_invert").status_code == 200


def test_a_restriction_follows_the_user_to_every_board(client):
    """The whole reason the catalogue is global rather than per board:
    blocking sharpen must block it on every Cyclone it happens to run on."""
    as_admin(client)
    cyclone_iv = make_lab(client, "Cyclone IV Lab")
    cyclone_v = make_lab(client, "Cyclone V Lab")
    group = make_group(client)
    make_user("student", "student@example.com")
    client.post(
        f"/api/admin/groups/{group['id']}/members", json={"identifiers": ["student@example.com"]}
    )
    withhold(client, group["id"], "sharpen")

    login(client, "student")
    open_session(client, cyclone_iv)
    assert hardware_post(client, cyclone_iv, "prog_filter").status_code == 403

    # One active session per person, so the first board has to go back
    # before the second can be claimed.
    close_session(client)
    open_session(client, cyclone_v)
    assert hardware_post(client, cyclone_v, "prog_filter").status_code == 403


def test_the_result_poll_is_never_blockable(client):
    """read_leds belongs to no experiment on purpose: it is how every
    permitted experiment reports its result, so blocking it would break
    the ones the student is still allowed to run."""
    as_admin(client)
    lab_id = make_lab(client, "Arty Z7 Lab")
    group = make_group(client)
    make_user("student", "student@example.com")
    client.post(
        f"/api/admin/groups/{group['id']}/members", json={"identifiers": ["student@example.com"]}
    )
    for key in ("mnist", "invert", "sharpen", "edge"):
        withhold(client, group["id"], key)

    login(client, "student")
    open_session(client, lab_id)
    assert hardware_post(client, lab_id, "read_leds").status_code == 200


def test_restoring_an_experiment_lets_it_through_again(client):
    as_admin(client)
    lab_id = make_lab(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    client.post(
        f"/api/admin/groups/{group['id']}/members", json={"identifiers": ["student@example.com"]}
    )
    withhold(client, group["id"], "invert")

    login(client, "student")
    open_session(client, lab_id)
    assert hardware_post(client, lab_id, "prog_invert").status_code == 403

    login(client, "root")
    client.put(
        f"/api/admin/groups/{group['id']}/experiments/invert", json={"enabled": True}
    )

    login(client, "student")
    assert hardware_post(client, lab_id, "prog_invert").status_code == 200


def test_a_block_on_the_umbrella_reaches_a_child_course(client):
    as_admin(client)
    lab_id = make_lab(client)
    umbrella = make_group(client, "FPGA Vision Lab")
    term = client.post(
        "/api/admin/groups", json={"name": "Term 2026", "parent_id": umbrella["id"]}
    ).json()
    make_user("student", "student@example.com")
    client.post(
        f"/api/admin/groups/{term['id']}/members", json={"identifiers": ["student@example.com"]}
    )
    withhold(client, umbrella["id"], "edge")

    # And the child group's own view says where it comes from, rather than
    # showing a toggle that would not work.
    entries = client.get(f"/api/admin/groups/{term['id']}/experiments").json()
    edge = next(e for e in entries if e["experiment"]["key"] == "edge")
    assert edge["enabled"] is False
    assert edge["inherited_from_group_name"] == "FPGA Vision Lab"

    login(client, "student")
    open_session(client, lab_id)
    assert hardware_post(client, lab_id, "prog_edge").status_code == 403


def test_admins_are_exempt(client):
    """They have to be able to try what they just turned off."""
    as_admin(client)
    lab_id = make_lab(client)
    group = make_group(client)
    client.post(f"/api/admin/groups/{group['id']}/members", json={"identifiers": ["root"]})
    withhold(client, group["id"], "invert")

    open_session(client, lab_id)
    assert hardware_post(client, lab_id, "prog_invert").status_code == 200


# ---- Per person -------------------------------------------------------


def test_one_person_can_be_blocked_without_touching_their_course(client):
    as_admin(client)
    lab_id = make_lab(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    make_user("classmate", "classmate@example.com")
    for identifier in ("student@example.com", "classmate@example.com"):
        client.post(f"/api/admin/groups/{group['id']}/members", json={"identifiers": [identifier]})

    from app.database import SessionLocal
    from app.models import User

    db = SessionLocal()
    try:
        student_id = db.query(User).filter(User.username == "student").first().id
    finally:
        db.close()

    client.put(
        f"/api/admin/users/{student_id}/experiments/invert",
        json={"enabled": False, "reason": "Resit - do experiment 2 instead"},
    )

    login(client, "student")
    open_session(client, lab_id)
    refused = hardware_post(client, lab_id, "prog_invert")
    assert refused.status_code == 403
    assert "Resit" in refused.json()["detail"]
    close_session(client)

    login(client, "classmate")
    open_session(client, lab_id)
    assert hardware_post(client, lab_id, "prog_invert").status_code == 200


def test_clearing_a_personal_block_says_when_the_group_still_blocks_it(client):
    """Reporting plain success here would be a lie the admin only finds
    out about when the student says it is still greyed out."""
    as_admin(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    client.post(
        f"/api/admin/groups/{group['id']}/members", json={"identifiers": ["student@example.com"]}
    )
    withhold(client, group["id"], "edge")

    from app.database import SessionLocal
    from app.models import User

    db = SessionLocal()
    try:
        student_id = db.query(User).filter(User.username == "student").first().id
    finally:
        db.close()

    client.put(f"/api/admin/users/{student_id}/experiments/edge", json={"enabled": False})
    cleared = client.put(
        f"/api/admin/users/{student_id}/experiments/edge", json={"enabled": True}
    )
    assert cleared.status_code == 200
    assert "still withheld by one of" in cleared.json()["message"]


# ---- What the in-lab script is told ------------------------------------


def test_the_session_payload_carries_the_buttons_to_grey_out(client):
    as_admin(client)
    lab_id = make_lab(client)
    group = make_group(client)
    make_user("student", "student@example.com")
    client.post(
        f"/api/admin/groups/{group['id']}/members", json={"identifiers": ["student@example.com"]}
    )
    withhold(client, group["id"], "edge", "Week 9")

    login(client, "student")
    open_session(client, lab_id)
    progress = client.get("/api/labs/session/progress").json()
    blocked = progress["blocked_experiments"]
    assert len(blocked) == 1
    assert blocked[0]["key"] == "edge"
    assert blocked[0]["reason"] == "Week 9"
    # The ids the overlay's own JS uses, which is what makes them safe to
    # key on from an injected script.
    assert blocked[0]["button_ids"] == ["bitfile3_button"]


def test_an_unrestricted_session_reports_nothing_blocked(client):
    as_admin(client)
    lab_id = make_lab(client)
    make_user("student", "student@example.com")
    login(client, "student")
    open_session(client, lab_id)
    progress = client.get("/api/labs/session/progress").json()
    assert progress["blocked_experiments"] == []


def test_a_plain_user_cannot_change_restrictions(client):
    as_admin(client)
    group = make_group(client)
    make_user("student", "student@example.com")

    login(client, "student")
    assert client.get("/api/admin/experiments").status_code == 403
    assert (
        client.put(
            f"/api/admin/groups/{group['id']}/experiments/edge", json={"enabled": False}
        ).status_code
        == 403
    )
