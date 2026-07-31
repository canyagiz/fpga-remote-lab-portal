"""The instructor panel: the admin views, narrowed to your own groups.

Every route here reuses the admin builder it corresponds to, passing the
set of users the caller is allowed to see. The scoping therefore lives in
exactly one place (services/groups.py::visible_user_ids) rather than
being re-derived per endpoint - which is how a panel like this ends up
leaking one view it forgot to filter.

An admin hitting these routes gets `None` for that set, i.e. the
unrestricted view, so the panel works for them too without a second
implementation.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_instructor
from app.models import (
    Group,
    GroupJoinRequest,
    JoinRequestStatus,
    ReservationAccessType,
    ReservationStatus,
    UploadedBitstream,
    User,
    group_instructors,
    user_groups,
)
from app.services import bitstreams as bitstream_service
from app.schemas import (
    AdminOverviewOut,
    AdminUsageDetail,
    AdminUsagePage,
    BitstreamPage,
    GroupMemberOut,
    GroupOut,
    PlagiarismReportOut,
)
from app.routers.admin_bitstreams import build_bitstream_page, build_plagiarism_report
from app.routers.admin_stats import build_overview, build_usage_detail, build_usage_page
from app.services.groups import descendant_ids, taught_group_ids, visible_user_ids

router = APIRouter(prefix="/instructor", tags=["instructor"], dependencies=[Depends(require_instructor)])


@router.get("/groups", response_model=list[GroupOut])
def my_groups(db: Session = Depends(get_db), user: User = Depends(require_instructor)):
    """Groups this instructor teaches, including everything nested under them."""
    scope = descendant_ids(db, taught_group_ids(db, user.id))
    if not scope:
        return []

    groups = db.scalars(select(Group).where(Group.id.in_(scope)).order_by(Group.name)).all()
    member_counts = {
        gid: count
        for gid, count in db.execute(
            select(user_groups.c.group_id, func.count(user_groups.c.user_id))
            .where(user_groups.c.group_id.in_(scope))
            .group_by(user_groups.c.group_id)
        ).all()
    }
    instructor_counts = {
        gid: count
        for gid, count in db.execute(
            select(group_instructors.c.group_id, func.count(group_instructors.c.user_id))
            .where(group_instructors.c.group_id.in_(scope))
            .group_by(group_instructors.c.group_id)
        ).all()
    }
    pending_counts = {
        gid: count
        for gid, count in db.execute(
            select(GroupJoinRequest.group_id, func.count(GroupJoinRequest.id))
            .where(
                GroupJoinRequest.group_id.in_(scope),
                GroupJoinRequest.status == JoinRequestStatus.pending,
            )
            .group_by(GroupJoinRequest.group_id)
        ).all()
    }

    return [
        GroupOut(
            id=group.id,
            name=group.name,
            description=group.description,
            parent_id=group.parent_id,
            created_at=group.created_at,
            member_count=member_counts.get(group.id, 0),
            instructor_count=instructor_counts.get(group.id, 0),
            total_member_count=sum(
                member_counts.get(gid, 0) for gid in descendant_ids(db, {group.id})
            ),
            # Depth relative to the whole tree would be meaningless here,
            # since the instructor may not be able to see the ancestors it
            # counts. Reported flat instead.
            depth=0,
            is_open_for_requests=group.is_open_for_requests,
            pending_request_count=pending_counts.get(group.id, 0),
        )
        for group in groups
    ]


@router.get("/members", response_model=list[GroupMemberOut])
def my_members(db: Session = Depends(get_db), user: User = Depends(require_instructor)):
    visible = visible_user_ids(db, user)
    query = select(User).order_by(User.username)
    if visible is not None:
        if not visible:
            return []
        query = query.where(User.id.in_(visible))
    return [
        GroupMemberOut(user_id=u.id, username=u.username, email=u.email, role=u.role)
        for u in db.scalars(query).all()
    ]


@router.get("/overview", response_model=AdminOverviewOut)
def overview(
    days: int = Query(default=365, ge=1, le=3650),
    db: Session = Depends(get_db),
    user: User = Depends(require_instructor),
):
    return build_overview(db, visible_user_ids=visible_user_ids(db, user), days=days)


@router.get("/usage", response_model=AdminUsagePage)
def usage_log(
    user_id: int | None = None,
    lab_id: int | None = None,
    status_filter: ReservationStatus | None = Query(default=None, alias="status"),
    access_type: ReservationAccessType | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search: str | None = None,
    country: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(require_instructor),
):
    return build_usage_page(
        db,
        visible_user_ids=visible_user_ids(db, user),
        user_id=user_id,
        lab_id=lab_id,
        status_filter=status_filter,
        access_type=access_type,
        date_from=date_from,
        date_to=date_to,
        search=search,
        country=country,
        limit=limit,
        offset=offset,
    )


@router.get("/usage/{reservation_id}", response_model=AdminUsageDetail)
def usage_detail(
    reservation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_instructor),
):
    return build_usage_detail(db, reservation_id, visible_user_ids=visible_user_ids(db, user))


@router.get("/bitstreams", response_model=BitstreamPage)
def bitstreams(
    lab_id: int | None = None,
    user_id: int | None = None,
    sha256: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(require_instructor),
):
    return build_bitstream_page(
        db,
        visible_user_ids=visible_user_ids(db, user),
        lab_id=lab_id,
        user_id=user_id,
        sha256=sha256,
        limit=limit,
        offset=offset,
    )


@router.get("/bitstreams/{bitstream_id}/download")
def download_bitstream(
    bitstream_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_instructor),
):
    """Same download as the admin route, gated on the file's owner.

    Checked against the caller's visible set rather than trusting the
    listing they came from - the id is in the URL, so nothing stops it
    being changed by hand.
    """
    record = db.get(UploadedBitstream, bitstream_id)
    visible = visible_user_ids(db, user)
    if record is None or (visible is not None and record.user_id not in visible):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bitstream not found")

    path = bitstream_service.resolve_stored_file(record)
    if path is None:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="The archived file is no longer available - only its record remains",
        )
    return FileResponse(path, media_type="application/octet-stream", filename=record.filename)


@router.get("/plagiarism", response_model=PlagiarismReportOut)
def plagiarism(
    lab_id: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_instructor),
):
    return build_plagiarism_report(db, visible_user_ids=visible_user_ids(db, user), lab_id=lab_id)
