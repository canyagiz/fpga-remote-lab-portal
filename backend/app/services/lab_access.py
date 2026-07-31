"""Who may use which board.

Until this existed, a lab had exactly one visibility knob - `is_public` -
and it was global: a board was either in everyone's catalogue or in
nobody's. That cannot express the thing a teaching lab is actually made
of, which is that different courses are taught different experiments. The
first-year cohort has no business programming the Cyclone; the thesis
students need it and nobody else should be queueing in front of them.

The answer here is deliberately two-sided, because a one-sided one gets
it wrong in a way that is hard to see:

  * `Lab.access_policy` says whether the board cares. `open` (the
    default, and what every lab was before this module) means group
    membership is irrelevant - anyone logged in may book it. Only when an
    admin switches a lab to `groups` does any of the rest apply.
  * `GroupLabPermission` then says which cohorts are in. A row that
    already grants a quota grants access too, so an admin who has
    configured "this course gets 4 minutes on the Cyclone" has by that
    act also said the course is allowed on it.

Doing it the other way round - treating a missing permission row as a
denial everywhere - would have flipped every existing installation from
"everyone may use every board" to "nobody may use anything" on the
deploy that shipped it. The policy column is what keeps the change
inert until it is asked for.

Every caller funnels through `can_use` so the catalogue, the two booking
endpoints and the access endpoint cannot drift apart. That mattered here
more than usual: hiding a lab from the catalogue is not access control,
and routers/labs.py::access_lab already carries a comment saying so.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    GroupLabPermission,
    Lab,
    LabAccessPolicy,
    User,
    UserRole,
)
from app.services.groups import descendant_ids, quota_group_ids, taught_group_ids


def _reach(db: Session, user: User) -> set[int]:
    """Every group whose grants count for this user.

    Enrolment walks *up* the tree (a grant on the umbrella reaches every
    term under it - the same rule services/quota.py resolves quotas by),
    while teaching walks *down* (someone assigned the umbrella teaches
    everything beneath it). Instructors are included because an
    instructor who cannot open the board they are teaching on is useless
    for the one thing they most need to do: try the experiment before
    handing it to a class.
    """
    reach = quota_group_ids(db, user.id)
    taught = taught_group_ids(db, user.id)
    if taught:
        reach |= descendant_ids(db, taught)
    return reach


def allowed_lab_ids(db: Session, user: User) -> set[int]:
    """Restricted labs this user holds an enabled grant for.

    Says nothing about `open` labs - those need no grant, and callers
    must not read an absence here as a denial for them.
    """
    reach = _reach(db, user)
    if not reach:
        return set()
    return set(
        db.scalars(
            select(GroupLabPermission.lab_id).where(
                GroupLabPermission.group_id.in_(reach),
                GroupLabPermission.enabled.is_(True),
            )
        ).all()
    )


def can_use(db: Session, user: User, lab: Lab, *, allowed: set[int] | None = None) -> bool:
    """Whether `user` may book or enter `lab`.

    `allowed` lets a caller filtering a whole catalogue pass the set it
    already computed instead of paying one query per lab.
    """
    if lab.access_policy is not LabAccessPolicy.groups:
        return True
    # Admins are exempt for the same reason they see unpublished labs:
    # they are the ones who have to test a restriction after setting it,
    # and locking the person holding the keys out of the room only means
    # the restriction gets configured blind.
    if user.role is UserRole.admin:
        return True
    if allowed is None:
        allowed = allowed_lab_ids(db, user)
    return lab.id in allowed


def denial_reason(lab: Lab) -> str:
    """What to tell someone who is not in. Deliberately vague about why.

    Naming the groups that would grant access would turn this endpoint
    into a directory of the courses running on the installation, readable
    by anyone with an account (or a guest session). "Ask your instructor"
    is also the only action the person can actually take.
    """
    return (
        f"{lab.name} is restricted to specific groups. "
        "Ask your instructor to be added to the group that uses it."
    )
