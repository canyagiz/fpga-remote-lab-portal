"""Admin dashboard and usage log.

The response builders are module-level functions rather than route bodies
because the instructor panel serves the same two views narrowed to one
person's groups (see routers/instructor.py) - one implementation, two
audiences, no chance of the numbers disagreeing.
"""

from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_admin
from app.models import (
    Group,
    Lab,
    Reservation,
    ReservationEvent,
    ReservationAccessType,
    ReservationStatus,
    UploadedBitstream,
    User,
    user_groups,
)
from app.schemas import (
    AdminOverviewOut,
    AdminUsageDetail,
    AdminUsagePage,
    AdminUsageRow,
    BitstreamOut,
    ObjectiveProgressOut,
    ReservationEventOut,
)
from app.services import bitstreams as bitstream_service
from app.services import objectives as objectives_service
from app.services import usage as usage_service

router = APIRouter(prefix="/admin", tags=["admin-stats"], dependencies=[Depends(require_admin)])


def _to_row(
    reservation: Reservation,
    username: str,
    email: str,
    lab_name: str,
    bitstream_count: int,
    objectives: dict | None = None,
) -> AdminUsageRow:
    # Zeroes, not nulls, for a board with no criteria configured: the log
    # renders "0 of 0" as a dash, which is the honest answer - nothing was
    # ever asked of this session, so it neither passed nor failed.
    summary = objectives or {"required_total": 0, "required_done": 0, "all_required_done": False}
    return AdminUsageRow(
        reservation_id=reservation.id,
        user_id=reservation.user_id,
        username=username,
        email=email,
        lab_id=reservation.lab_id,
        lab_name=lab_name,
        status=reservation.status,
        access_type=reservation.access_type,
        created_at=reservation.created_at,
        usage_start_time=reservation.usage_start_time,
        usage_end_time=reservation.usage_end_time,
        origin_ip=reservation.origin_ip,
        duration_seconds=usage_service.duration_seconds(reservation),
        bitstream_count=bitstream_count,
        objectives_total=summary["required_total"],
        objectives_done=summary["required_done"],
        objectives_complete=summary["all_required_done"],
    )


def build_usage_page(
    db: Session,
    *,
    visible_user_ids: set[int] | None,
    user_id: int | None,
    lab_id: int | None,
    status_filter: ReservationStatus | None,
    access_type: ReservationAccessType | None,
    date_from: date | None,
    date_to: date | None,
    search: str | None,
    limit: int,
    offset: int,
    country: str | None = None,
) -> AdminUsagePage:
    total, rows = usage_service.query_log(
        db,
        visible_user_ids=visible_user_ids,
        user_id=user_id,
        lab_id=lab_id,
        status=status_filter,
        access_type=access_type,
        date_from=date_from,
        date_to=date_to,
        search=search,
        country=country,
        limit=limit,
        offset=offset,
    )
    counts = usage_service.bitstream_counts(db, [reservation.id for reservation, *_ in rows])
    # One query for every criterion in play on this page rather than one
    # per row - see services/objectives.py::summaries_for.
    summaries = objectives_service.summaries_for(db, [reservation for reservation, *_ in rows])
    return AdminUsagePage(
        total=total,
        limit=limit,
        offset=offset,
        rows=[
            _to_row(
                reservation,
                username,
                email,
                lab_name,
                counts.get(reservation.id, 0),
                summaries.get(reservation.id),
            )
            for reservation, username, email, lab_name in rows
        ],
    )


def build_usage_detail(
    db: Session, reservation_id: int, *, visible_user_ids: set[int] | None
) -> AdminUsageDetail:
    row = db.execute(
        select(Reservation, User.username, User.email, Lab.name)
        .join(User, User.id == Reservation.user_id)
        .join(Lab, Lab.id == Reservation.lab_id)
        .where(Reservation.id == reservation_id)
    ).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    reservation, username, email, lab_name = row
    # Same 404 an instructor would get for a session that does not exist:
    # a different error here would confirm the existence of sessions
    # outside their scope.
    if visible_user_ids is not None and reservation.user_id not in visible_user_ids:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    uploads = db.scalars(
        select(UploadedBitstream)
        .where(UploadedBitstream.reservation_id == reservation_id)
        .order_by(UploadedBitstream.uploaded_at)
    ).all()

    group_names = db.scalars(
        select(Group.name)
        .join(user_groups, user_groups.c.group_id == Group.id)
        .where(user_groups.c.user_id == reservation.user_id)
        .order_by(Group.name)
    ).all()

    progress = objectives_service.progress_for(db, reservation)
    events = db.scalars(
        select(ReservationEvent)
        .where(ReservationEvent.reservation_id == reservation_id)
        .order_by(ReservationEvent.created_at, ReservationEvent.id)
    ).all()

    base = _to_row(
        reservation,
        username,
        email,
        lab_name,
        len(uploads),
        {
            "required_total": progress["required_total"],
            "required_done": progress["required_done"],
            "all_required_done": progress["all_required_done"],
        },
    )
    return AdminUsageDetail(
        **base.model_dump(),
        objectives=[ObjectiveProgressOut(**item) for item in progress["objectives"]],
        # The raw timeline behind those counters: what the student did, in
        # order. This is the part an instructor actually reads when a
        # session went wrong.
        events=[
            ReservationEventOut(kind=e.kind, payload=e.payload or {}, created_at=e.created_at)
            for e in events
        ],
        user_agent=reservation.user_agent,
        reservation_date=reservation.reservation_date,
        reservation_time=reservation.reservation_time,
        hardware_started_at=reservation.hardware_started_at,
        weblab_session_started=reservation.weblab_session_url is not None,
        groups=list(group_names),
        bitstreams=[
            BitstreamOut(
                id=upload.id,
                reservation_id=upload.reservation_id,
                user_id=upload.user_id,
                username=username,
                lab_id=upload.lab_id,
                lab_name=lab_name,
                filename=upload.filename,
                sha256=upload.sha256,
                size_bytes=upload.size_bytes,
                programmed_ok=upload.programmed_ok,
                uploaded_at=upload.uploaded_at,
                has_file=bitstream_service.resolve_stored_file(upload) is not None,
            )
            for upload in uploads
        ],
    )


def build_overview(db: Session, *, visible_user_ids: set[int] | None, days: int) -> AdminOverviewOut:
    since = datetime.utcnow() - timedelta(days=days)
    rows = usage_service.overview_rows(db, visible_user_ids=visible_user_ids, since=since)
    aggregates = usage_service.aggregate(rows)

    week_ago = datetime.utcnow() - timedelta(days=7)
    sessions_last_7_days = sum(
        1
        for reservation, *_ in rows
        if (reservation.usage_start_time or reservation.created_at) >= week_ago
    )
    active_now = sum(1 for reservation, *_ in rows if reservation.status == ReservationStatus.active)

    if visible_user_ids is None:
        total_users = db.scalar(select(func.count(User.id))) or 0
    else:
        total_users = len(visible_user_ids)

    latest = build_usage_page(
        db,
        visible_user_ids=visible_user_ids,
        user_id=None,
        lab_id=None,
        status_filter=None,
        access_type=None,
        date_from=None,
        date_to=None,
        search=None,
        limit=10,
        offset=0,
    )

    return AdminOverviewOut(
        total_users=total_users,
        total_sessions=len(rows),
        sessions_last_7_days=sessions_last_7_days,
        active_now=active_now,
        latest_uses=latest.rows,
        **{
            key: aggregates[key]
            for key in (
                "daily_total",
                "daily_by_lab",
                "heatmap",
                "duration_histogram",
                "per_lab",
                "top_users",
                "total_seconds_used",
                "geo",
                "geo_unlocated",
                "geo_available",
            )
        },
    )


@router.get("/overview", response_model=AdminOverviewOut)
def overview(
    days: int = Query(default=365, ge=1, le=3650),
    db: Session = Depends(get_db),
):
    return build_overview(db, visible_user_ids=None, days=days)


@router.get("/usage", response_model=AdminUsagePage)
def usage_log(
    user_id: int | None = None,
    lab_id: int | None = None,
    status_filter: ReservationStatus | None = Query(default=None, alias="status"),
    access_type: ReservationAccessType | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search: str | None = None,
    # ISO alpha-2, or "LOCAL". Set by the dashboard map when a country is
    # clicked, and usable on its own as a plain filter.
    country: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    return build_usage_page(
        db,
        visible_user_ids=None,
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
def usage_detail(reservation_id: int, db: Session = Depends(get_db)):
    return build_usage_detail(db, reservation_id, visible_user_ids=None)
