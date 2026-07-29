"""Notices shown as tiles on the landing page.

Public listing is scoped to logged-in users, same as every other data
endpoint in this app (see routers/labs.py::list_labs) - there is no
reason to expose lab announcements to unauthenticated internet traffic.
Management is admin-only, so this is one file rather than split into a
separate admin_announcements.py: the split elsewhere in this codebase
exists for admin-only feature areas, but here the public and admin sides
are two views of the same table, not separate concerns.

Body is markdown - rendered on the frontend detail page - so images
inside the text work through the standard `![alt](url)` syntax with no
extra field needed for them. Those inline images are uploaded through
/admin/media while the author is still typing (the announcement row does
not exist yet, so they cannot be keyed by announcement id) and land in
the same media directory under an `inline-<uuid>` name. The one extra
column, image_filename, is just the optional cover shown on the tile and
at the top of the detail page.
"""

import re
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.deps import get_current_user, require_admin
from app.models import Announcement, User
from app.schemas import AnnouncementMediaOut, AnnouncementOut, AnnouncementUpdate, MessageOut

router = APIRouter(prefix="/announcements", tags=["announcements"])

# Only these survive as a cover image. Kept small and image-only - this
# is a landing-page tile, not a general file host.
_ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}
_MAX_IMAGE_BYTES = 8 * 1024 * 1024

# Inline (in-body) images get this prefix so they never collide with the
# `<announcement_id>.<ext>` cover images sharing the directory.
_INLINE_PREFIX = "inline-"
# What a media filename coming back in from a URL is allowed to look like.
# No slashes and no percent-escapes get through, which is what keeps
# /media/{filename} from being a directory traversal.
_MEDIA_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
_MEDIA_URL_PREFIX = "/api/announcements/media/"


def _media_root() -> Path:
    root = Path(settings.announcement_media_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _get_announcement(db: Session, announcement_id: int) -> Announcement:
    announcement = db.get(Announcement, announcement_id)
    if announcement is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Announcement not found")
    return announcement


def _to_out(announcement: Announcement) -> AnnouncementOut:
    return AnnouncementOut(
        id=announcement.id,
        title=announcement.title,
        body=announcement.body,
        is_active=announcement.is_active,
        created_at=announcement.created_at,
        has_image=announcement.image_filename is not None,
    )


def _split_md_title(text: str) -> tuple[str, str]:
    """A leading '# Heading' line becomes the title; everything after it
    becomes the body. A file with no such heading has no title of its
    own - the caller falls back to whatever was typed in the form."""
    lines = text.lstrip().splitlines()
    if lines and lines[0].startswith("# "):
        return lines[0][2:].strip(), "\n".join(lines[1:]).strip()
    return "", text.strip()


async def _read_image(image: UploadFile) -> tuple[bytes, str]:
    """Shared gate for both upload paths: an allowed extension and a size
    a landing-page tile can justify. Returns the bytes and the extension."""
    ext = (image.filename or "").rsplit(".", 1)[-1].lower() if "." in (image.filename or "") else ""
    if ext not in _ALLOWED_IMAGE_EXTENSIONS:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Image must be one of: " + ", ".join(sorted(_ALLOWED_IMAGE_EXTENSIONS)),
        )
    raw = await image.read(_MAX_IMAGE_BYTES + 1)
    if len(raw) > _MAX_IMAGE_BYTES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Image too large (max 8 MB)")
    return raw, ext


async def _store_image(announcement_id: int, image: UploadFile) -> str:
    raw, ext = await _read_image(image)
    root = _media_root()
    # Drop any stale image left over from a different extension - one
    # cover image per announcement, not one per extension ever uploaded.
    for old in root.glob(f"{announcement_id}.*"):
        old.unlink()
    filename = f"{announcement_id}.{ext}"
    (root / filename).write_bytes(raw)
    return filename


def _delete_image(announcement: Announcement) -> None:
    if not announcement.image_filename:
        return
    path = _media_root() / announcement.image_filename
    path.unlink(missing_ok=True)


def _inline_media_names(body: str) -> set[str]:
    """The inline images a body actually points at, by filename."""
    return {
        name
        for name in re.findall(rf"{re.escape(_MEDIA_URL_PREFIX)}([A-Za-z0-9._-]+)", body or "")
        if _MEDIA_NAME_RE.match(name)
    }


def _delete_orphaned_inline_media(db: Session, body: str, keep_announcement_id: int) -> None:
    """Drop in-body images that no *other* announcement still references.

    Called when an announcement is deleted. The same file can legitimately
    appear in two bodies (an admin copying markdown from one notice into
    another), so a reference count over the remaining rows decides, rather
    than deleting everything the departing body mentioned.
    """
    candidates = _inline_media_names(body)
    if not candidates:
        return
    others = db.scalars(select(Announcement.body).where(Announcement.id != keep_announcement_id))
    still_used: set[str] = set()
    for other_body in others:
        still_used |= _inline_media_names(other_body)
    root = _media_root()
    for name in candidates - still_used:
        (root / name).unlink(missing_ok=True)


@router.get("", response_model=list[AnnouncementOut])
def list_announcements(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """What the landing page shows - active only, newest first."""
    query = (
        select(Announcement)
        .where(Announcement.is_active.is_(True))
        .order_by(Announcement.created_at.desc())
    )
    return [_to_out(a) for a in db.scalars(query)]


@router.get("/admin", response_model=list[AnnouncementOut])
def list_all_announcements(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """Everything, active or not, for the management page."""
    return [_to_out(a) for a in db.scalars(select(Announcement).order_by(Announcement.created_at.desc()))]


@router.get("/media/{filename}")
def get_announcement_media(filename: str, _: User = Depends(get_current_user)):
    """Serves an image that was dropped into a body while it was being
    written. Declared above the `/{announcement_id}` routes so a literal
    "media" segment is never read as an id.

    Same audience as the announcements themselves: logged-in users. The
    filename is matched against a strict pattern and the resolved path is
    re-checked against the media root, so nothing outside that directory
    is reachable even if the pattern is ever loosened.
    """
    if not _MEDIA_NAME_RE.match(filename):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such image")
    root = _media_root()
    path = (root / filename).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such image")
    return FileResponse(path)


@router.post("/admin/media", response_model=AnnouncementMediaOut, status_code=201)
async def upload_announcement_media(
    image: UploadFile = File(...),
    _: User = Depends(require_admin),
):
    """Takes one image dropped/pasted into the editor and hands back the URL
    to embed in the markdown.

    Deliberately not tied to an announcement id: the editor uploads while
    the author is still composing, so the row does not exist yet. The cost
    is that abandoning a draft leaves the file behind; deleting an
    announcement cleans up the ones its body referenced.
    """
    raw, ext = await _read_image(image)
    filename = f"{_INLINE_PREFIX}{uuid4().hex}.{ext}"
    (_media_root() / filename).write_bytes(raw)
    return AnnouncementMediaOut(filename=filename, url=f"{_MEDIA_URL_PREFIX}{filename}")


@router.get("/{announcement_id}", response_model=AnnouncementOut)
def get_announcement(announcement_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """The detail page. Reachable regardless of is_active - a direct link
    someone was sent shouldn't 404 just because an admin later hid it
    from the landing page."""
    return _to_out(_get_announcement(db, announcement_id))


@router.get("/{announcement_id}/image")
def get_announcement_image(announcement_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    announcement = _get_announcement(db, announcement_id)
    if not announcement.image_filename:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This announcement has no image")
    path = _media_root() / announcement.image_filename
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This announcement has no image")
    return FileResponse(path)


@router.post("/admin", response_model=AnnouncementOut, status_code=201)
async def create_announcement(
    title: str | None = Form(default=None),
    body: str | None = Form(default=None),
    is_active: bool = Form(default=True),
    md_file: UploadFile | None = File(default=None),
    image: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    """Either type a title+body directly, or upload a .md file (whose
    leading '# Heading' becomes the title if the title field was left
    blank) - the two are equivalent inputs to the same three columns, so
    one endpoint takes either instead of the frontend picking between
    two API calls for what is, to the database, the same row."""
    if md_file is not None and md_file.filename:
        raw = (await md_file.read()).decode("utf-8", errors="replace")
        parsed_title, parsed_body = _split_md_title(raw)
        title = (title or "").strip() or parsed_title
        body = (body or "").strip() or parsed_body

    title = (title or "").strip()
    body = (body or "").strip()
    if not title or not body:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "A title and a body are required - type them, or upload a .md file starting with a "
            "'# Heading' line.",
        )

    announcement = Announcement(title=title, body=body, is_active=is_active, created_by_user_id=user.id)
    db.add(announcement)
    db.flush()  # assigns announcement.id, needed to name the image file below

    if image is not None and image.filename:
        announcement.image_filename = await _store_image(announcement.id, image)

    db.commit()
    db.refresh(announcement)
    return _to_out(announcement)


@router.post("/admin/{announcement_id}/image", response_model=AnnouncementOut)
async def upload_announcement_image(
    announcement_id: int,
    image: UploadFile = File(...),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    announcement = _get_announcement(db, announcement_id)
    announcement.image_filename = await _store_image(announcement.id, image)
    db.commit()
    db.refresh(announcement)
    return _to_out(announcement)


@router.patch("/admin/{announcement_id}", response_model=AnnouncementOut)
def update_announcement(
    announcement_id: int,
    payload: AnnouncementUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    announcement = _get_announcement(db, announcement_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(announcement, field, value)
    db.commit()
    db.refresh(announcement)
    return _to_out(announcement)


@router.delete("/admin/{announcement_id}", response_model=MessageOut)
def delete_announcement(announcement_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    announcement = _get_announcement(db, announcement_id)
    _delete_image(announcement)
    _delete_orphaned_inline_media(db, announcement.body, announcement.id)
    db.delete(announcement)
    db.commit()
    return MessageOut(success=True, message="Announcement deleted")
