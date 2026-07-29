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
extra field needed for them. The one extra field, image_filename, is
just the optional cover shown on the tile and at the top of the detail
page.
"""

from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.deps import get_current_user, require_admin
from app.models import Announcement, User
from app.schemas import AnnouncementOut, AnnouncementUpdate, MessageOut

router = APIRouter(prefix="/announcements", tags=["announcements"])

# Only these survive as a cover image. Kept small and image-only - this
# is a landing-page tile, not a general file host.
_ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}
_MAX_IMAGE_BYTES = 8 * 1024 * 1024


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


async def _store_image(announcement_id: int, image: UploadFile) -> str:
    ext = (image.filename or "").rsplit(".", 1)[-1].lower() if "." in (image.filename or "") else ""
    if ext not in _ALLOWED_IMAGE_EXTENSIONS:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Image must be one of: " + ", ".join(sorted(_ALLOWED_IMAGE_EXTENSIONS)),
        )
    raw = await image.read(_MAX_IMAGE_BYTES + 1)
    if len(raw) > _MAX_IMAGE_BYTES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Image too large (max 8 MB)")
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
    db.delete(announcement)
    db.commit()
    return MessageOut(success=True, message="Announcement deleted")
