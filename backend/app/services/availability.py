from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Lab, Reservation, ReservationAccessType, ReservationStatus, User

# Every time value handled here is naive UTC: usage_start_time comes
# straight from datetime.utcnow(), and reservation_date/reservation_time
# are sent by the frontend already converted to UTC (see LabsPage's
# localToUtcParts). Callers re-attach tzinfo=utc only at the response
# boundary (schemas), never in here.


def session_length_for(lab: Lab, access_type: ReservationAccessType) -> timedelta:
    """How long a session of this access type occupies the board for -
    both the actual hardware session length and the calendar slot width
    used for overlap/availability checks below. Demo is a short,
    button-driven walkthrough over pre-built bitstreams; Lab hands over
    full programming control and reasonably takes longer.

    A lab's own demo_session_duration_seconds/lab_session_duration_seconds
    (admin-editable, Fleet page) override the global default when set;
    NULL (the common case - most labs never touch this) falls back to
    settings.*, so a later change to the global default keeps applying to
    every lab that was never individually overridden."""
    lab_override = (
        lab.demo_session_duration_seconds
        if access_type == ReservationAccessType.demo
        else lab.lab_session_duration_seconds
    )
    seconds = (
        lab_override
        if lab_override is not None
        else (
            settings.demo_session_duration_seconds
            if access_type == ReservationAccessType.demo
            else settings.lab_session_duration_seconds
        )
    )
    return timedelta(seconds=seconds)


ACCESS_GRACE_PERIOD = timedelta(seconds=settings.access_grace_period_seconds)


def access_deadline(reservation: Reservation) -> datetime | None:
    """The last instant a *pending, scheduled* reservation can still be
    turned into a real session via Access - `reservation_time` plus a
    short grace period, not the full session length. None for anything
    that isn't a not-yet-activated scheduled booking (active sessions
    have their own session_ends_at instead; immediate/queue entries have
    no scheduled slot to have a deadline against)."""
    if (
        reservation.status != ReservationStatus.pending
        or reservation.reservation_date is None
        or reservation.reservation_time is None
    ):
        return None
    scheduled_at = datetime.combine(reservation.reservation_date, reservation.reservation_time)
    return scheduled_at + ACCESS_GRACE_PERIOD


def effective_session_length(db: Session, reservation: Reservation) -> timedelta:
    """session_length_for, but honouring the quota the holder's group was
    granted (services/quota.py) - the board is occupied for as long as
    that person's session actually runs, not for the flat default.

    Imported inside the function on purpose: quota.py falls back to
    session_length_for above, so importing it at module level would be a
    cycle. This is the only direction that needs breaking.
    """
    from app.services import quota as quota_service

    return quota_service.session_length_for_reservation(db, reservation)


def reservation_window(db: Session, reservation: Reservation) -> tuple[datetime, datetime] | None:
    """The [start, end) UTC window a reservation occupies on the board, or
    None for an immediate-queue entry that has no committed time yet (a FIFO
    waiter behind an active session)."""
    if reservation.status == ReservationStatus.active and reservation.usage_start_time is not None:
        start = reservation.usage_start_time
    elif reservation.reservation_date is not None and reservation.reservation_time is not None:
        start = datetime.combine(reservation.reservation_date, reservation.reservation_time)
    else:
        return None
    return start, start + effective_session_length(db, reservation)


def open_windows(db: Session, lab_id: int, exclude_id: int | None = None) -> list[tuple[datetime, datetime]]:
    """Sorted [start, end) windows for every open (pending/active)
    reservation on this lab that has a determinable time."""
    reservations = db.scalars(
        select(Reservation).where(
            Reservation.lab_id == lab_id,
            Reservation.status.in_([ReservationStatus.pending, ReservationStatus.active]),
        )
    ).all()
    windows = []
    for r in reservations:
        if exclude_id is not None and r.id == exclude_id:
            continue
        window = reservation_window(db, r)
        if window is not None:
            windows.append(window)
    windows.sort(key=lambda w: w[0])
    return windows


def overlapping_reservation(
    db: Session, lab_id: int, start: datetime, end: datetime, exclude_id: int | None = None
) -> Reservation | None:
    """First open reservation for the lab whose occupied window overlaps
    [start, end). Half-open, so a booking that begins exactly when another
    ends does *not* count as an overlap."""
    reservations = db.scalars(
        select(Reservation).where(
            Reservation.lab_id == lab_id,
            Reservation.status.in_([ReservationStatus.pending, ReservationStatus.active]),
        )
    ).all()
    for other in reservations:
        if exclude_id is not None and other.id == exclude_id:
            continue
        window = reservation_window(db, other)
        if window is None:
            continue
        other_start, other_end = window
        if start < other_end and other_start < end:
            return other
    return None


def overlapping_own_reservation(
    db: Session, user_id: int, start: datetime, end: datetime, exclude_id: int | None = None
) -> Reservation | None:
    """First open reservation belonging to this user - on ANY board - whose
    occupied window overlaps [start, end). Unlike overlapping_reservation
    (which is scoped to one lab, to protect the board), this protects the
    person: nobody can be handed two boards for the same moment, so a user
    may reserve different boards only at non-overlapping times. Half-open,
    same as overlapping_reservation, so back-to-back slots don't collide."""
    reservations = db.scalars(
        select(Reservation).where(
            Reservation.user_id == user_id,
            Reservation.status.in_([ReservationStatus.pending, ReservationStatus.active]),
        )
    ).all()
    for other in reservations:
        if exclude_id is not None and other.id == exclude_id:
            continue
        window = reservation_window(db, other)
        if window is None:
            continue
        other_start, other_end = window
        if start < other_end and other_start < end:
            return other
    return None


def next_available_at(
    db: Session,
    lab: Lab,
    access_type: ReservationAccessType,
    now: datetime | None = None,
    user: User | None = None,
) -> datetime | None:
    """Earliest moment at/after `now` when a fresh session of this access
    type could start on this board without overlapping any open
    reservation. None means the board is free right now.

    A Lab session needs more contiguous free time than a Demo one, so the
    answer genuinely depends on which type is being asked about - not just
    a display detail.

    `user` is who is asking: with a group quota on this board their
    session is longer (or shorter) than the default, so the gap they need
    differs from the one anybody else needs. Omitting them answers for the
    board default, which is all an anonymous catalogue view can say.

    Open reservations for a single lab never overlap each other (enforced
    at booking time - see overlapping_reservation's callers), so a single
    chronological pass is sufficient: push the candidate start past any
    window it would collide with, in order.
    """
    if now is None:
        now = datetime.utcnow()
    if user is not None:
        from app.services import quota as quota_service  # see effective_session_length

        session_length = quota_service.session_length(db, user, lab, access_type)
    else:
        session_length = session_length_for(lab, access_type)
    candidate = now
    for start, end in open_windows(db, lab.id):
        if candidate < end and start < candidate + session_length:
            candidate = end
    return None if candidate <= now else candidate
