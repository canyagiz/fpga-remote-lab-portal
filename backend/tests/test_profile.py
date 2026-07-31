from datetime import date, timedelta

from tests.helpers import login, register


def test_new_user_profile_has_only_full_name_from_registration(client):
    """full_name is now required at registration (see test_auth.py) and
    seeds the profile row at that point - every other field starts empty
    until the user fills in the rest via PUT /api/profile."""
    register(client, "user1", "user1@example.com", full_name="User One")
    login(client, "user1")

    response = client.get("/api/profile")
    assert response.status_code == 200
    assert response.json() == {
        "full_name": "User One",
        "school": None,
        "department": None,
        "date_of_birth": None,
        "bio": None,
        "social_links": None,
        "is_public": True,
        "hidden_fields": None,
    }


def test_update_profile_persists_fields(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")

    payload = {
        "full_name": "Ali Yagiz",
        "school": "H-BRS",
        "department": "Electrical Engineering",
        "date_of_birth": "2001-06-15",
        "bio": "FPGA enthusiast",
        "social_links": {"github": "https://github.com/example", "linkedin": "https://linkedin.com/in/example"},
        "is_public": True,
        "hidden_fields": None,
    }
    response = client.put("/api/profile", json=payload)
    assert response.status_code == 200
    assert response.json() == payload

    # Persisted, not just echoed back - a fresh GET must see the same data.
    response = client.get("/api/profile")
    assert response.json() == payload


def test_update_profile_can_clear_fields(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")
    client.put("/api/profile", json={"full_name": "Ali Yagiz"})

    response = client.put("/api/profile", json={})
    assert response.status_code == 200
    assert response.json()["full_name"] is None


def test_profile_requires_authentication(client):
    response = client.get("/api/profile")
    assert response.status_code == 401


def test_guest_cannot_update_profile(client):
    """The edit form is hidden client-side for a guest (ProfilePage.tsx),
    but that is only UX - a request that reaches PUT /api/profile directly
    must still be refused, same boundary philosophy as
    test_reservations.py::test_guest_cannot_schedule_a_future_lab_reservation."""
    assert client.post("/api/auth/guest").status_code == 200

    response = client.put("/api/profile", json={"full_name": "Someone Else"})
    assert response.status_code == 403

    # And the guest's profile was left untouched.
    assert client.get("/api/profile").json()["full_name"] is None


def test_profile_rejects_an_unreasonable_date_of_birth(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")
    today = date.today()

    # Too young (under 14).
    response = client.put(
        "/api/profile", json={"date_of_birth": (today - timedelta(days=4 * 365)).isoformat()}
    )
    assert response.status_code == 422

    # Too old (over 120).
    response = client.put(
        "/api/profile", json={"date_of_birth": (today - timedelta(days=200 * 365)).isoformat()}
    )
    assert response.status_code == 422

    # In the future.
    response = client.put(
        "/api/profile", json={"date_of_birth": (today + timedelta(days=1)).isoformat()}
    )
    assert response.status_code == 422


def test_social_link_must_point_to_its_own_platform(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")

    response = client.put("/api/profile", json={"social_links": {"linkedin": "https://github.com/someone"}})
    assert response.status_code == 422


def test_social_link_rejects_a_non_url(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")

    response = client.put("/api/profile", json={"social_links": {"github": "not-a-url"}})
    assert response.status_code == 422


def test_social_link_accepts_the_matching_platform(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")

    response = client.put(
        "/api/profile",
        json={"social_links": {"linkedin": "https://www.linkedin.com/in/someone", "x": "https://x.com/someone"}},
    )
    assert response.status_code == 200


def test_website_link_has_no_domain_restriction(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")

    response = client.put("/api/profile", json={"social_links": {"website": "https://my-own-site.example"}})
    assert response.status_code == 200


def test_private_profile_hides_everything_from_other_users(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")
    client.put("/api/profile", json={"full_name": "User One", "bio": "hi", "is_public": False})

    register(client, "user2", "user2@example.com")
    login(client, "user2")

    response = client.get("/api/profile/user1")
    assert response.status_code == 200
    body = response.json()
    assert body["is_public"] is False
    assert body["full_name"] is None
    assert body["bio"] is None


def test_hidden_fields_are_omitted_from_the_public_view_but_kept_for_the_owner(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")
    client.put(
        "/api/profile",
        json={
            "full_name": "User One",
            "date_of_birth": "2001-06-15",
            "bio": "secret bio",
            "hidden_fields": ["date_of_birth", "bio"],
        },
    )

    # The owner still sees their own real data when editing.
    mine = client.get("/api/profile").json()
    assert mine["date_of_birth"] == "2001-06-15"
    assert mine["bio"] == "secret bio"
    assert mine["hidden_fields"] == ["date_of_birth", "bio"]

    register(client, "user2", "user2@example.com")
    login(client, "user2")
    public = client.get("/api/profile/user1").json()
    assert public["full_name"] == "User One"
    assert public["date_of_birth"] is None
    assert public["bio"] is None


def test_hiding_a_single_social_link_leaves_the_others_visible(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")
    client.put(
        "/api/profile",
        json={
            "social_links": {"github": "https://github.com/someone", "x": "https://x.com/someone"},
            "hidden_fields": ["social:github"],
        },
    )

    register(client, "user2", "user2@example.com")
    login(client, "user2")
    public = client.get("/api/profile/user1").json()
    assert public["social_links"] == {"x": "https://x.com/someone"}


def test_public_profile_is_viewable_by_any_signed_in_user(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")
    client.put(
        "/api/profile",
        json={"full_name": "User One", "school": "H-BRS", "department": None, "date_of_birth": None,
              "bio": None, "social_links": None},
    )

    register(client, "user2", "user2@example.com")
    login(client, "user2")

    response = client.get("/api/profile/user1")
    assert response.status_code == 200
    assert response.json()["username"] == "user1"
    assert response.json()["full_name"] == "User One"


def test_public_profile_lookup_is_case_insensitive(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")

    response = client.get("/api/profile/USER1")
    assert response.status_code == 200
    assert response.json()["username"] == "user1"


def test_public_profile_404s_for_an_unknown_username(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")

    response = client.get("/api/profile/nobody-here")
    assert response.status_code == 404


def test_public_profile_requires_authentication(client):
    response = client.get("/api/profile/user1")
    assert response.status_code == 401


def test_profile_is_private_per_user(client):
    register(client, "user1", "user1@example.com")
    login(client, "user1")
    client.put("/api/profile", json={"full_name": "User One"})

    # Both users have a full_name from registration itself now - the
    # thing this test actually checks is that user2 sees their own
    # ("User Two"), never user1's overwritten one, not that it's None.
    register(client, "user2", "user2@example.com", full_name="User Two")
    login(client, "user2")

    response = client.get("/api/profile")
    assert response.json()["full_name"] == "User Two"
