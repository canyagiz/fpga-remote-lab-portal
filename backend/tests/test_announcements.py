"""Announcements, with the focus on the in-body image store.

The cover image (one per announcement, named after its id) has been around
since the feature landed; what these cover is the separate media store the
editor uploads to while a post is still a draft - it has no announcement to
belong to yet, so it is addressed by filename, which is exactly the part
worth pinning down.

Every test points settings.announcement_media_dir at a tmp_path, so nothing
here writes into the working directory.
"""

from pathlib import Path

import pytest

from app.config import settings
from tests.helpers import login, register

# Not a real PNG - nothing in the upload path decodes the pixels, only the
# extension and the size are checked.
PNG = b"\x89PNG\r\n\x1a\nfake-image-bytes"


@pytest.fixture()
def media_dir(tmp_path, monkeypatch):
    directory = tmp_path / "announcement_media"
    monkeypatch.setattr(settings, "announcement_media_dir", str(directory))
    return directory


def as_admin(client):
    register(client, "root", "root@example.com")
    login(client, "root")


def upload_inline(client, name="shot.png", data=PNG):
    return client.post("/api/announcements/admin/media", files={"image": (name, data, "image/png")})


def post_announcement(client, title, body):
    response = client.post(
        "/api/announcements/admin",
        data={"title": title, "body": body, "is_active": "true"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_inline_image_is_stored_and_served(client, media_dir):
    as_admin(client)

    response = upload_inline(client)
    assert response.status_code == 201, response.text
    media = response.json()

    assert media["url"] == f"/api/announcements/media/{media['filename']}"
    # Named so it can never collide with a "<announcement_id>.<ext>" cover.
    assert media["filename"].startswith("inline-")
    assert (media_dir / media["filename"]).read_bytes() == PNG

    served = client.get(media["url"])
    assert served.status_code == 200
    assert served.content == PNG


def test_inline_image_is_readable_by_any_logged_in_user_but_not_anonymously(client, media_dir):
    as_admin(client)
    url = upload_inline(client).json()["url"]

    register(client, "alice", "alice@example.com")
    login(client, "alice")
    assert client.get(url).status_code == 200

    client.cookies.clear()
    assert client.get(url).status_code == 401


def test_inline_upload_is_admin_only(client, media_dir):
    register(client, "alice", "alice@example.com")
    login(client, "alice")
    assert upload_inline(client).status_code == 403


def test_inline_upload_rejects_non_images(client, media_dir):
    as_admin(client)
    assert upload_inline(client, name="payload.svg").status_code == 400
    assert upload_inline(client, name="payload", data=b"x").status_code == 400


def test_media_route_does_not_escape_the_media_directory(client, media_dir, tmp_path):
    as_admin(client)
    secret = tmp_path / "secret.txt"
    secret.write_text("not yours")

    # A name outside the allowed character set never reaches the disk.
    assert client.get("/api/announcements/media/bad name.png").status_code == 404
    assert client.get("/api/announcements/media/..%00.png").status_code == 404

    # Percent-encoded separators: whatever the URL layer does with these -
    # here they are normalised away before routing, so the SPA fallback
    # answers rather than this route - the file itself never comes back.
    for attempt in ("..%2Fsecret.txt", "%2e%2e%2fsecret.txt", "../secret.txt"):
        response = client.get(f"/api/announcements/media/{attempt}")
        assert b"not yours" not in response.content


def test_media_route_is_not_confused_with_an_announcement_id(client, media_dir):
    as_admin(client)
    # "media" would be a bad int if the /{announcement_id} route matched
    # first - a 422 here instead of a 404 would mean the ordering broke.
    assert client.get("/api/announcements/media/nope.png").status_code == 404


def test_deleting_an_announcement_drops_only_its_own_inline_images(client, media_dir):
    as_admin(client)
    only_mine = upload_inline(client).json()
    shared = upload_inline(client).json()

    doomed = post_announcement(
        client,
        "Maintenance",
        f"Text\n\n![]({only_mine['url']})\n\n![]({shared['url']})",
    )
    post_announcement(client, "Reminder", f"Same picture\n\n![]({shared['url']})")

    assert client.delete(f"/api/announcements/admin/{doomed}").status_code == 200

    assert not (media_dir / only_mine["filename"]).exists()
    # Still referenced by the announcement that stayed - deleting it would
    # break a post nobody touched.
    assert (media_dir / shared["filename"]).exists()


def test_deleting_an_announcement_drops_its_cover(client, media_dir):
    as_admin(client)
    response = client.post(
        "/api/announcements/admin",
        data={"title": "With cover", "body": "Body", "is_active": "true"},
        files={"image": ("cover.png", PNG, "image/png")},
    )
    assert response.status_code == 201, response.text
    announcement_id = response.json()["id"]
    assert response.json()["has_image"] is True

    covers = list(Path(media_dir).glob(f"{announcement_id}.*"))
    assert len(covers) == 1

    assert client.delete(f"/api/announcements/admin/{announcement_id}").status_code == 200
    assert not covers[0].exists()
