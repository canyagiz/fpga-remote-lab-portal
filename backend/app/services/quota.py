"""How long a user gets on a board, and who wins when two want it.

Absent a group grant, every session defaults to the flat Demo/Lab length
from services/availability.py::session_length_for. That is the right
default and stays the fallback, but it cannot express the things a
teaching lab actually needs: a first-year course that only needs two
minutes on a heavily shared board, a thesis student who needs twenty, or
an open online course that should always yield to the on-campus term.

A quota is granted to a *group* on a *lab* (see models.GroupLabPermission),
never to an individual - the unit being taught is a cohort, and per-user
grants are how the old system ended up with thousands of unreviewable
permission rows.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import GroupLabPermission, Lab, Reservation, ReservationAccessType, User
from app.services.availability import session_length_for
from app.services.groups import quota_group_ids

# Used for anyone with no group quota on this lab. Deliberately mid-range
# rather than 0 so a later grant can sort either side of the default
# without having to renumber everything that already exists.
DEFAULT_PRIORITY = 5


@dataclass(frozen=True)
class LabQuota:
    time_allowed_seconds: int
    priority: int
    initialization_in_accounting: bool
    # Which group granted this, or None when it is the global default.
    # Surfaced to admins so "why does this student get 12 minutes?" has an
    # answer that does not require reading the permission table by hand.
    source_group_id: int | None


def resolve(db: Session, user: User, lab: Lab, access_type: ReservationAccessType) -> LabQuota:
    """The quota in force for this user on this lab.

    With several applicable grants (a user in two courses, or a course
    plus its umbrella) the most generous one wins, tie-broken by best
    priority. Taking the *worst* would mean adding someone to an extra
    course could silently shorten their sessions - a rule that is
    impossible to reason about from the UI. All three knobs come from
    that single winning row rather than being maximised independently, so
    what applies is always one grant an admin can point at.
    """
    group_ids = quota_group_ids(db, user.id)
    if group_ids:
        rows = db.scalars(
            select(GroupLabPermission).where(
                GroupLabPermission.lab_id == lab.id,
                GroupLabPermission.group_id.in_(group_ids),
            )
        ).all()
        if rows:
            best = max(rows, key=lambda r: (r.time_allowed_seconds, -r.priority))
            return LabQuota(
                time_allowed_seconds=best.time_allowed_seconds,
                priority=best.priority,
                initialization_in_accounting=best.initialization_in_accounting,
                source_group_id=best.group_id,
            )

    return LabQuota(
        time_allowed_seconds=int(session_length_for(access_type).total_seconds()),
        priority=DEFAULT_PRIORITY,
        initialization_in_accounting=False,
        source_group_id=None,
    )


def remaining_seconds(reservation: Reservation, quota: LabQuota, *, floor: int = 30) -> int:
    """Session length to hand the hardware, minus time already spent.

    `initialization_in_accounting` picks which clock this counts from:

      * False - hardware_started_at, i.e. the moment a session actually
        opened on the board. Everything before that (health checks, the
        JTAG programming run, a retry after CT300 was mid-restart) is on
        the house.
      * True - usage_start_time, the moment the board was claimed and
        stopped being available to anyone else. On a contended board that
        is the honest measure, because the board was unusable by others
        for that whole window whether or not the user was driving it yet.

    The floor exists because a user who somehow arrives with no time left
    should still get a few seconds of session rather than a hardware call
    with a zero or negative duration.
    """
    anchor = (
        reservation.usage_start_time
        if quota.initialization_in_accounting
        else reservation.hardware_started_at
    )
    if anchor is None:
        elapsed = 0.0
    else:
        elapsed = (datetime.utcnow() - anchor).total_seconds()
    return max(int(quota.time_allowed_seconds - elapsed), floor)
