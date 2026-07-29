"""Notices shown in a tile on the landing page.

Public listing is scoped to logged-in users, same as every other data
endpoint in this app (see routers/labs.py::list_labs) - there is no
reason to expose lab announcements to unauthenticated internet traffic.
Management is admin-only, so this is one file rather than split into a
separate admin_announcements.py: the split elsewhere in this codebase
exists for admin-only feature areas, but here the public and admin sides
are two views of the same three-field table, not separate concerns.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user, require_admin
from app.models import Announcement, User
from app.schemas import AnnouncementCreate, AnnouncementOut, AnnouncementUpdate, MessageOut

router = APIRouter(prefix="/announcements", tags=["announcements"])


def _get_announcement(db: Session, announcement_id: int) -> Announcement:
    announcement = db.get(Announcement, announcement_id)
    if announcement is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Announcement not found")
    return announcement


@router.get("", response_model=list[AnnouncementOut])
def list_announcements(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """What the landing page tile shows - active only, newest first."""
    query = (
        select(Announcement)
        .where(Announcement.is_active.is_(True))
        .order_by(Announcement.created_at.desc())
    )
    return list(db.scalars(query))


@router.get("/admin", response_model=list[AnnouncementOut])
def list_all_announcements(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """Everything, active or not, for the management page."""
    return list(db.scalars(select(Announcement).order_by(Announcement.created_at.desc())))


@router.post("/admin", response_model=AnnouncementOut, status_code=201)
def create_announcement(
    payload: AnnouncementCreate, db: Session = Depends(get_db), user: User = Depends(require_admin)
):
    announcement = Announcement(
        title=payload.title,
        body=payload.body,
        is_active=payload.is_active,
        created_by_user_id=user.id,
    )
    db.add(announcement)
    db.commit()
    db.refresh(announcement)
    return announcement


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
    return announcement


@router.delete("/admin/{announcement_id}", response_model=MessageOut)
def delete_announcement(
    announcement_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)
):
    announcement = _get_announcement(db, announcement_id)
    db.delete(announcement)
    db.commit()
    return MessageOut(success=True, message="Announcement deleted")
