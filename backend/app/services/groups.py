"""Group hierarchy resolution.

Groups nest (a course umbrella, a child per term), and two questions get
asked of that tree constantly:

  * walking *up* - which quotas apply to this user? A permission granted
    on the umbrella has to reach every term underneath it, so from the
    user's own groups we collect all ancestors.
  * walking *down* - what may this instructor see? Someone assigned the
    umbrella is teaching everything under it, so from their assigned
    groups we collect all descendants.

Both walk the tree in Python over one `SELECT id, parent_id` rather than
issuing a recursive CTE. There are as many groups as there are courses
and terms - tens, not thousands - so the whole edge list is smaller than
the query plan for the clever version, and it behaves identically on
SQLite (tests) and Postgres (production) with no dialect-specific SQL.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Group, User, UserRole, group_instructors, user_groups


def _parent_map(db: Session) -> dict[int, int | None]:
    return {gid: parent for gid, parent in db.execute(select(Group.id, Group.parent_id)).all()}


def _children_map(db: Session) -> dict[int | None, list[int]]:
    children: dict[int | None, list[int]] = {}
    for gid, parent in db.execute(select(Group.id, Group.parent_id)).all():
        children.setdefault(parent, []).append(gid)
    return children


def ancestor_ids(db: Session, group_ids: set[int]) -> set[int]:
    """The given groups plus every group above them."""
    parents = _parent_map(db)
    result: set[int] = set()
    for gid in group_ids:
        current: int | None = gid
        # A cycle would be a bug (the API refuses to create one - see
        # routers/admin_groups.py), but a corrupted row must not hang the
        # request, so the seen-set bounds the walk regardless.
        while current is not None and current not in result:
            result.add(current)
            current = parents.get(current)
    return result


def descendant_ids(db: Session, group_ids: set[int]) -> set[int]:
    """The given groups plus every group below them."""
    children = _children_map(db)
    result: set[int] = set()
    stack = list(group_ids)
    while stack:
        gid = stack.pop()
        if gid in result:
            continue
        result.add(gid)
        stack.extend(children.get(gid, []))
    return result


def member_group_ids(db: Session, user_id: int) -> set[int]:
    """Groups the user is directly enrolled in."""
    return set(
        db.scalars(select(user_groups.c.group_id).where(user_groups.c.user_id == user_id)).all()
    )


def taught_group_ids(db: Session, user_id: int) -> set[int]:
    """Groups the user is directly assigned to teach."""
    return set(
        db.scalars(
            select(group_instructors.c.group_id).where(group_instructors.c.user_id == user_id)
        ).all()
    )


def quota_group_ids(db: Session, user_id: int) -> set[int]:
    """Every group whose quota applies to this user (own groups + ancestors)."""
    direct = member_group_ids(db, user_id)
    if not direct:
        return set()
    return ancestor_ids(db, direct)


def instructor_scope_group_ids(db: Session, user: User) -> set[int] | None:
    """Groups this user may see data for.

    None means "no restriction" and is returned for admins - callers use
    it to skip the filter entirely rather than building an `IN (...)` over
    every group id, which would also wrongly exclude users in no group at
    all.
    """
    if user.role is UserRole.admin:
        return None
    return descendant_ids(db, taught_group_ids(db, user.id))


def users_in_groups(db: Session, group_ids: set[int]) -> set[int]:
    if not group_ids:
        return set()
    return set(
        db.scalars(
            select(user_groups.c.user_id).where(user_groups.c.group_id.in_(group_ids))
        ).all()
    )


def visible_user_ids(db: Session, user: User) -> set[int] | None:
    """User ids whose activity `user` is allowed to see. None = everyone."""
    scope = instructor_scope_group_ids(db, user)
    if scope is None:
        return None
    # An instructor always sees their own activity, even on a board they
    # were only trying out - otherwise their own test runs vanish from the
    # very statistics they are checking.
    return users_in_groups(db, scope) | {user.id}
