"""Reading the usage record: the filtered log, and the aggregates over it.

Everything here derives from rows the system already writes - a
reservation knows who, which board, when it started, when it ended, and
(since this change) where from. No new tracking was added to make the
dashboard possible; it was always in the table, just never read.

Both audiences go through these functions: an admin passing
`visible_user_ids=None` sees everything, an instructor passes the set of
users in the groups they teach. Keeping one implementation is what stops
the two views from drifting into different definitions of "a session".
"""

from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    Lab,
    Reservation,
    ReservationAccessType,
    ReservationStatus,
    UploadedBitstream,
    User,
)
from app.services import geoip

# How many buckets the session-length histogram is cut into. Matches the
# old instructor panel, which used 20 for the same chart.
_DURATION_BUCKETS = 20


def _effective_start(reservation: Reservation) -> datetime:
    """When this reservation "happened", for sorting and bucketing.

    A reservation that was booked but never used has no usage_start_time;
    it still belongs on the log, at the time it was created, or it would
    silently vanish from every count of what the system was asked to do.
    """
    return reservation.usage_start_time or reservation.created_at


def duration_seconds(reservation: Reservation) -> int | None:
    """How long the board was held, or None if it never was / still is.

    Measured start-to-end of the *reservation*, not of the hardware
    session: that window is exactly how long nobody else could use the
    board, which is the quantity every capacity question is really about.
    """
    if reservation.usage_start_time is None or reservation.usage_end_time is None:
        return None
    return max(int((reservation.usage_end_time - reservation.usage_start_time).total_seconds()), 0)


def _base_query(visible_user_ids: set[int] | None):
    query = (
        select(Reservation, User.username, User.email, Lab.name)
        .join(User, User.id == Reservation.user_id)
        .join(Lab, Lab.id == Reservation.lab_id)
    )
    if visible_user_ids is not None:
        if not visible_user_ids:
            # An instructor with no groups assigned yet. Filtering on an
            # empty IN () is false everywhere, which is the correct answer
            # (nothing visible) rather than an error.
            return query.where(Reservation.id < 0)
        query = query.where(Reservation.user_id.in_(visible_user_ids))
    return query


def bitstream_counts(db: Session, reservation_ids: list[int]) -> dict[int, int]:
    if not reservation_ids:
        return {}
    rows = db.execute(
        select(UploadedBitstream.reservation_id, func.count(UploadedBitstream.id))
        .where(UploadedBitstream.reservation_id.in_(reservation_ids))
        .group_by(UploadedBitstream.reservation_id)
    ).all()
    return {rid: count for rid, count in rows}


def query_log(
    db: Session,
    *,
    visible_user_ids: set[int] | None,
    user_id: int | None = None,
    lab_id: int | None = None,
    status: ReservationStatus | None = None,
    access_type: ReservationAccessType | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search: str | None = None,
    country: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[tuple]]:
    """(total matching, page of (reservation, username, email, lab_name))."""
    query = _base_query(visible_user_ids)

    if country:
        # Country is not a column - it is derived from origin_ip through
        # the offline lookup table - so the matching ids are resolved
        # first and handed to SQL as a plain filter. Doing it that way
        # (rather than fetching everything and filtering in Python) keeps
        # LIMIT/OFFSET and the total count inside the database, where
        # paging stays correct. The scan only touches rows that have an
        # origin recorded at all.
        located = db.execute(
            select(Reservation.id, Reservation.origin_ip).where(Reservation.origin_ip.is_not(None))
        ).all()
        matching = [rid for rid, ip in located if geoip.lookup_country(ip) == country]
        query = query.where(Reservation.id.in_(matching))

    if user_id is not None:
        query = query.where(Reservation.user_id == user_id)
    if lab_id is not None:
        query = query.where(Reservation.lab_id == lab_id)
    if status is not None:
        query = query.where(Reservation.status == status)
    if access_type is not None:
        query = query.where(Reservation.access_type == access_type)

    # Filtering on the same "effective start" the rows are sorted by, so a
    # date range never hides a row that the list is showing under that
    # date - coalesce keeps never-used reservations in range by their
    # creation time.
    effective = func.coalesce(Reservation.usage_start_time, Reservation.created_at)
    if date_from is not None:
        query = query.where(effective >= datetime.combine(date_from, datetime.min.time()))
    if date_to is not None:
        query = query.where(effective < datetime.combine(date_to + timedelta(days=1), datetime.min.time()))

    if search:
        pattern = f"%{search.strip()}%"
        query = query.where(
            or_(
                User.username.ilike(pattern),
                User.email.ilike(pattern),
                Reservation.origin_ip.ilike(pattern),
                Lab.name.ilike(pattern),
            )
        )

    # count() over the filtered subquery rather than len() of the rows -
    # the page is capped at `limit`, so counting in Python would report
    # the page size as the total.
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0

    rows = db.execute(query.order_by(effective.desc(), Reservation.id.desc()).limit(limit).offset(offset)).all()
    return total, rows


def overview_rows(
    db: Session, *, visible_user_ids: set[int] | None, since: datetime | None
) -> list[tuple]:
    query = _base_query(visible_user_ids)
    if since is not None:
        effective = func.coalesce(Reservation.usage_start_time, Reservation.created_at)
        query = query.where(effective >= since)
    return db.execute(query).all()


def aggregate(rows: list[tuple]) -> dict:
    """Every chart on the dashboard, computed in one pass over the rows.

    Done in Python rather than as half a dozen GROUP BY round trips
    because the whole working set is one row per session ever run on this
    installation - thousands, not millions - and one fetch that feeds six
    charts is both faster and dialect-independent (the test suite runs on
    SQLite, production on Postgres). If this ever grows past comfortably
    holding a year of sessions in memory, the shape to move to is a
    per-chart aggregate query, not a bigger fetch.
    """
    per_day: dict[date, int] = defaultdict(int)
    per_day_lab: dict[tuple[int, str], dict[date, int]] = defaultdict(lambda: defaultdict(int))
    heatmap: dict[tuple[int, int], int] = defaultdict(int)
    per_lab: dict[tuple[int, str], int] = defaultdict(int)
    per_user: dict[tuple[int, str], list[int]] = defaultdict(list)
    per_country: dict[str, int] = defaultdict(int)
    durations: list[int] = []
    total_seconds = 0
    started_sessions = 0
    unlocated = 0

    for reservation, username, _email, lab_name in rows:
        start = _effective_start(reservation)
        day = start.date()
        per_day[day] += 1
        per_day_lab[(reservation.lab_id, lab_name)][day] += 1
        per_lab[(reservation.lab_id, lab_name)] += 1

        if reservation.usage_start_time is not None:
            started_sessions += 1
            heatmap[(reservation.usage_start_time.weekday(), reservation.usage_start_time.hour)] += 1

        # Where the session was driven from. Reservations made before
        # origin_ip existed - and ones nobody ever accessed - have no
        # address at all; they are counted separately rather than lumped
        # into a country, so the map never implies coverage it does not
        # have.
        country = geoip.lookup_country(reservation.origin_ip)
        if country is None:
            unlocated += 1
        else:
            per_country[country] += 1

        seconds = duration_seconds(reservation)
        if seconds is not None:
            durations.append(seconds)
            total_seconds += seconds
            per_user[(reservation.user_id, username)].append(seconds)
        else:
            per_user[(reservation.user_id, username)].append(0)

    # Histogram bounds come from the data, not from the configured session
    # length: a quota change (or a session that overran) would otherwise
    # push real sessions off the end of the chart.
    histogram: list[dict] = []
    if durations:
        longest = max(durations)
        bucket_size = max(longest // _DURATION_BUCKETS, 1)
        counts: dict[int, int] = defaultdict(int)
        for value in durations:
            index = min(value // bucket_size, _DURATION_BUCKETS - 1)
            counts[index] += 1
        histogram = [
            {
                "lower_seconds": index * bucket_size,
                "upper_seconds": (index + 1) * bucket_size,
                "count": counts.get(index, 0),
            }
            for index in range(_DURATION_BUCKETS)
            if counts.get(index, 0) > 0
        ]

    top_users = sorted(
        (
            {
                "user_id": user_id,
                "username": username,
                "session_count": len(seconds_list),
                "total_seconds": sum(seconds_list),
            }
            for (user_id, username), seconds_list in per_user.items()
        ),
        key=lambda entry: (entry["total_seconds"], entry["session_count"]),
        reverse=True,
    )[:10]

    return {
        "daily_total": [{"date": day, "count": count} for day, count in sorted(per_day.items())],
        "daily_by_lab": [
            {
                "lab_id": lab_id,
                "lab_name": lab_name,
                "points": [{"date": day, "count": count} for day, count in sorted(days.items())],
            }
            # Same cut the old dashboard made: the busiest nine boards get
            # their own line, so the chart legend stays readable.
            for (lab_id, lab_name), days in sorted(
                per_day_lab.items(), key=lambda kv: sum(kv[1].values()), reverse=True
            )[:9]
        ],
        "heatmap": [
            {"weekday": weekday, "hour": hour, "count": count}
            for (weekday, hour), count in sorted(heatmap.items())
        ],
        "duration_histogram": histogram,
        "per_lab": [
            {"lab_id": lab_id, "lab_name": lab_name, "count": count}
            for (lab_id, lab_name), count in sorted(per_lab.items(), key=lambda kv: -kv[1])
        ],
        "top_users": top_users,
        "total_seconds_used": total_seconds,
        "started_sessions": started_sessions,
        "geo": [
            {"country_code": code, "count": count}
            for code, count in sorted(per_country.items(), key=lambda kv: -kv[1])
        ],
        "geo_unlocated": unlocated,
        "geo_available": geoip.is_available(),
    }
