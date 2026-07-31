"""Groups, their membership, their quotas, and invitation links.

All four live together because they are one administrative object in
practice: you create a course, put people in it, say how long its members
get on which board, and hand out a link that does the enrolment for you.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import delete, func, insert, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_admin
from app.models import (
    Group,
    GroupJoinRequest,
    GroupLabPermission,
    Invitation,
    InvitationRedemption,
    JoinRequestStatus,
    Lab,
    LabAccessPolicy,
    User,
    UserRole,
    group_instructors,
    user_groups,
)
from app.schemas import (
    AddMembersRequest,
    AddMembersResult,
    GroupCreate,
    GroupDetailOut,
    GroupMemberOut,
    GroupOut,
    GroupUpdate,
    InvitationCreate,
    InvitationOut,
    InvitationRedemptionOut,
    MessageOut,
    QuotaCreate,
    QuotaOut,
    QuotaUpdate,
)
from app.services import invitations as invitation_service
from app.services.groups import descendant_ids

router = APIRouter(prefix="/admin", tags=["admin-groups"], dependencies=[Depends(require_admin)])


# ---- Helpers ----------------------------------------------------------


def _get_group(db: Session, group_id: int) -> Group:
    group = db.get(Group, group_id)
    if group is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found")
    return group


def _depth_map(db: Session) -> dict[int, int]:
    parents = {gid: parent for gid, parent in db.execute(select(Group.id, Group.parent_id)).all()}
    depths: dict[int, int] = {}

    def depth_of(gid: int) -> int:
        if gid in depths:
            return depths[gid]
        parent = parents.get(gid)
        # Guard against a cycle that somehow got in: report depth 0 rather
        # than recursing forever. Creating one is refused below.
        depths[gid] = 0 if parent is None or parent == gid else depth_of(parent) + 1
        return depths[gid]

    for gid in parents:
        depth_of(gid)
    return depths


def _counts(db: Session, table) -> dict[int, int]:
    rows = db.execute(
        select(table.c.group_id, func.count(table.c.user_id)).group_by(table.c.group_id)
    ).all()
    return {gid: count for gid, count in rows}


def _pending_counts(db: Session) -> dict[int, int]:
    rows = db.execute(
        select(GroupJoinRequest.group_id, func.count(GroupJoinRequest.id))
        .where(GroupJoinRequest.status == JoinRequestStatus.pending)
        .group_by(GroupJoinRequest.group_id)
    ).all()
    return {gid: count for gid, count in rows}


def _to_group_out(
    group: Group,
    *,
    member_counts: dict[int, int],
    instructor_counts: dict[int, int],
    depths: dict[int, int],
    subtree: dict[int, set[int]],
    pending_counts: dict[int, int] | None = None,
) -> GroupOut:
    return GroupOut(
        id=group.id,
        name=group.name,
        description=group.description,
        parent_id=group.parent_id,
        created_at=group.created_at,
        member_count=member_counts.get(group.id, 0),
        instructor_count=instructor_counts.get(group.id, 0),
        total_member_count=sum(member_counts.get(gid, 0) for gid in subtree.get(group.id, {group.id})),
        depth=depths.get(group.id, 0),
        is_open_for_requests=group.is_open_for_requests,
        pending_request_count=(pending_counts or {}).get(group.id, 0),
    )


def _member_out(user: User) -> GroupMemberOut:
    return GroupMemberOut(user_id=user.id, username=user.username, email=user.email, role=user.role)


def _quota_out(
    permission: GroupLabPermission,
    group_name: str,
    lab_name: str,
    lab_access_policy: LabAccessPolicy,
) -> QuotaOut:
    return QuotaOut(
        id=permission.id,
        group_id=permission.group_id,
        group_name=group_name,
        lab_id=permission.lab_id,
        lab_name=lab_name,
        time_allowed_seconds=permission.time_allowed_seconds,
        priority=permission.priority,
        initialization_in_accounting=permission.initialization_in_accounting,
        enabled=permission.enabled,
        lab_access_policy=lab_access_policy,
    )


def _quotas_for_group(db: Session, group: Group) -> list[QuotaOut]:
    rows = db.execute(
        select(GroupLabPermission, Lab.name, Lab.access_policy)
        .join(Lab, Lab.id == GroupLabPermission.lab_id)
        .where(GroupLabPermission.group_id == group.id)
        .order_by(Lab.name)
    ).all()
    return [
        _quota_out(permission, group.name, lab_name, policy)
        for permission, lab_name, policy in rows
    ]


# ---- Groups -----------------------------------------------------------


@router.get("/groups", response_model=list[GroupOut])
def list_groups(db: Session = Depends(get_db)):
    """Flat list, annotated with depth so the client can render the tree.

    Sending a flat list rather than a nested structure keeps the sort and
    filter logic on the client trivial, and the depth is the only thing
    the nesting was carrying.
    """
    groups = db.scalars(select(Group).order_by(Group.name)).all()
    depths = _depth_map(db)
    subtree = {group.id: descendant_ids(db, {group.id}) for group in groups}
    member_counts = _counts(db, user_groups)
    instructor_counts = _counts(db, group_instructors)
    pending_counts = _pending_counts(db)
    entries = [
        _to_group_out(
            group,
            member_counts=member_counts,
            instructor_counts=instructor_counts,
            depths=depths,
            subtree=subtree,
            pending_counts=pending_counts,
        )
        for group in groups
    ]
    # Parents before their children, so a client rendering the list in
    # order gets a valid tree without sorting it itself.
    entries.sort(key=lambda entry: (entry.depth, entry.name.lower()))
    return entries


@router.post("/groups", response_model=GroupOut, status_code=201)
def create_group(payload: GroupCreate, db: Session = Depends(get_db)):
    if payload.parent_id is not None:
        _get_group(db, payload.parent_id)

    group = Group(
        name=payload.name.strip(),
        description=payload.description,
        parent_id=payload.parent_id,
        is_open_for_requests=payload.is_open_for_requests,
    )
    db.add(group)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="A group with that name already exists"
        )
    db.refresh(group)
    return _to_group_out(
        group,
        member_counts={},
        instructor_counts={},
        depths=_depth_map(db),
        subtree={group.id: {group.id}},
        pending_counts={},
    )


@router.get("/groups/{group_id}", response_model=GroupDetailOut)
def group_detail(group_id: int, db: Session = Depends(get_db)):
    group = _get_group(db, group_id)
    depths = _depth_map(db)
    member_counts = _counts(db, user_groups)
    instructor_counts = _counts(db, group_instructors)
    base = _to_group_out(
        group,
        member_counts=member_counts,
        instructor_counts=instructor_counts,
        depths=depths,
        subtree={group.id: descendant_ids(db, {group.id})},
        pending_counts=_pending_counts(db),
    )
    return GroupDetailOut(
        **base.model_dump(),
        members=[_member_out(user) for user in sorted(group.members, key=lambda u: u.username.lower())],
        instructors=[
            _member_out(user) for user in sorted(group.instructors, key=lambda u: u.username.lower())
        ],
        quotas=_quotas_for_group(db, group),
    )


@router.patch("/groups/{group_id}", response_model=GroupOut)
def update_group(group_id: int, payload: GroupUpdate, db: Session = Depends(get_db)):
    group = _get_group(db, group_id)

    if payload.name is not None:
        group.name = payload.name.strip()
    if payload.description is not None:
        group.description = payload.description
    if payload.is_open_for_requests is not None:
        group.is_open_for_requests = payload.is_open_for_requests

    if payload.clear_parent:
        group.parent_id = None
    elif payload.parent_id is not None:
        if payload.parent_id == group_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="A group cannot be its own parent"
            )
        _get_group(db, payload.parent_id)
        # Re-parenting a group under one of its own descendants would
        # detach that whole branch from the tree into a closed loop -
        # invisible in every listing and unreachable from any root.
        if payload.parent_id in descendant_ids(db, {group_id}):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot move a group inside one of its own subgroups",
            )
        group.parent_id = payload.parent_id

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="A group with that name already exists"
        )
    db.refresh(group)
    return _to_group_out(
        group,
        member_counts=_counts(db, user_groups),
        instructor_counts=_counts(db, group_instructors),
        depths=_depth_map(db),
        subtree={group.id: descendant_ids(db, {group.id})},
        pending_counts=_pending_counts(db),
    )


@router.delete("/groups/{group_id}", response_model=MessageOut)
def delete_group(group_id: int, db: Session = Depends(get_db)):
    """Delete a group. Members keep their accounts; children are promoted.

    Nothing about a person is stored on the membership row, so removing
    the group only removes an enrolment - never a user, never their
    session history. Child groups become top-level (ON DELETE SET NULL)
    rather than disappearing with the parent.
    """
    group = _get_group(db, group_id)
    name = group.name
    db.delete(group)
    db.commit()
    return MessageOut(success=True, message=f"Group {name} deleted")


# ---- Membership -------------------------------------------------------


def _resolve_identifiers(db: Session, payload: AddMembersRequest) -> tuple[list[User], list[str]]:
    users: dict[int, User] = {}
    unknown: list[str] = []

    if payload.user_ids:
        for user in db.scalars(select(User).where(User.id.in_(payload.user_ids))).all():
            users[user.id] = user
        missing = set(payload.user_ids) - set(users)
        unknown.extend(str(user_id) for user_id in sorted(missing))

    for raw in payload.identifiers:
        identifier = raw.strip()
        if not identifier:
            continue
        # Matched case-insensitively against both username and email,
        # because a pasted class list is whatever the registrar exported -
        # forcing admins to know which column they have would make the
        # bulk path useless.
        user = db.scalar(
            select(User).where(
                or_(
                    func.lower(User.username) == identifier.lower(),
                    func.lower(User.email) == identifier.lower(),
                )
            )
        )
        if user is None:
            unknown.append(identifier)
        else:
            users[user.id] = user

    return list(users.values()), unknown


def _add_links(db: Session, table, group_id: int, users: list[User]) -> tuple[list[str], list[str]]:
    existing = set(
        db.scalars(select(table.c.user_id).where(table.c.group_id == group_id)).all()
    )
    added: list[str] = []
    already: list[str] = []
    for user in users:
        if user.id in existing:
            already.append(user.username)
            continue
        db.execute(insert(table).values(user_id=user.id, group_id=group_id))
        added.append(user.username)
    return added, already


@router.post("/groups/{group_id}/members", response_model=AddMembersResult)
def add_members(group_id: int, payload: AddMembersRequest, db: Session = Depends(get_db)):
    _get_group(db, group_id)
    users, unknown = _resolve_identifiers(db, payload)
    added, already = _add_links(db, user_groups, group_id, users)
    db.commit()
    return AddMembersResult(added=added, already_members=already, unknown=unknown)


@router.delete("/groups/{group_id}/members/{user_id}", response_model=MessageOut)
def remove_member(group_id: int, user_id: int, db: Session = Depends(get_db)):
    _get_group(db, group_id)
    result = db.execute(
        delete(user_groups).where(
            user_groups.c.group_id == group_id, user_groups.c.user_id == user_id
        )
    )
    db.commit()
    if result.rowcount == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="That user is not a member of this group"
        )
    return MessageOut(success=True, message="Member removed")


@router.post("/groups/{group_id}/instructors", response_model=AddMembersResult)
def add_instructors(group_id: int, payload: AddMembersRequest, db: Session = Depends(get_db)):
    """Assign people to teach this group.

    Being assigned also promotes a plain user to the instructor role -
    otherwise the assignment would exist but the instructor panel would
    still refuse them at the door, which reads as a bug. Existing admins
    are left alone: admin already outranks this.
    """
    _get_group(db, group_id)
    users, unknown = _resolve_identifiers(db, payload)
    added, already = _add_links(db, group_instructors, group_id, users)
    for user in users:
        if user.role is UserRole.user:
            user.role = UserRole.instructor
    db.commit()
    return AddMembersResult(added=added, already_members=already, unknown=unknown)


@router.delete("/groups/{group_id}/instructors/{user_id}", response_model=MessageOut)
def remove_instructor(group_id: int, user_id: int, db: Session = Depends(get_db)):
    """Unassign, and drop the role if this was their last group.

    An instructor with no groups can see nothing anyway, so leaving the
    role behind would only be a misleading label on their account.
    """
    _get_group(db, group_id)
    result = db.execute(
        delete(group_instructors).where(
            group_instructors.c.group_id == group_id, group_instructors.c.user_id == user_id
        )
    )
    if result.rowcount == 0:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="That user does not teach this group"
        )

    remaining = db.scalar(
        select(func.count()).select_from(group_instructors).where(
            group_instructors.c.user_id == user_id
        )
    )
    user = db.get(User, user_id)
    if user is not None and user.role is UserRole.instructor and not remaining:
        user.role = UserRole.user
    db.commit()
    return MessageOut(success=True, message="Instructor unassigned")


# ---- Quotas -----------------------------------------------------------


@router.get("/quotas", response_model=list[QuotaOut])
def list_quotas(db: Session = Depends(get_db)):
    rows = db.execute(
        select(GroupLabPermission, Group.name, Lab.name, Lab.access_policy)
        .join(Group, Group.id == GroupLabPermission.group_id)
        .join(Lab, Lab.id == GroupLabPermission.lab_id)
        .order_by(Group.name, Lab.name)
    ).all()
    return [
        _quota_out(permission, group_name, lab_name, policy)
        for permission, group_name, lab_name, policy in rows
    ]


@router.post("/groups/{group_id}/quotas", response_model=QuotaOut, status_code=201)
def create_quota(group_id: int, payload: QuotaCreate, db: Session = Depends(get_db)):
    group = _get_group(db, group_id)
    lab = db.get(Lab, payload.lab_id)
    if lab is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lab not found")

    permission = GroupLabPermission(
        group_id=group_id,
        lab_id=payload.lab_id,
        time_allowed_seconds=payload.time_allowed_seconds,
        priority=payload.priority,
        initialization_in_accounting=payload.initialization_in_accounting,
        enabled=payload.enabled,
    )
    db.add(permission)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This group already has a quota for that lab - edit it instead",
        )
    db.refresh(permission)
    return _quota_out(permission, group.name, lab.name, lab.access_policy)


@router.patch("/quotas/{quota_id}", response_model=QuotaOut)
def update_quota(quota_id: int, payload: QuotaUpdate, db: Session = Depends(get_db)):
    permission = db.get(GroupLabPermission, quota_id)
    if permission is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Quota not found")

    if payload.time_allowed_seconds is not None:
        permission.time_allowed_seconds = payload.time_allowed_seconds
    if payload.priority is not None:
        permission.priority = payload.priority
    if payload.initialization_in_accounting is not None:
        permission.initialization_in_accounting = payload.initialization_in_accounting
    if payload.enabled is not None:
        permission.enabled = payload.enabled

    db.commit()
    db.refresh(permission)
    return _quota_out(
        permission, permission.group.name, permission.lab.name, permission.lab.access_policy
    )


@router.delete("/quotas/{quota_id}", response_model=MessageOut)
def delete_quota(quota_id: int, db: Session = Depends(get_db)):
    permission = db.get(GroupLabPermission, quota_id)
    if permission is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Quota not found")
    # Worth spelling out, because deleting this row means two different
    # things depending on the lab: on an open board the group falls back
    # to the global session length, on a restricted one it loses access
    # outright. Admins have asked "where did my students go" for less.
    restricted = permission.lab.access_policy is LabAccessPolicy.groups
    db.delete(permission)
    db.commit()
    return MessageOut(
        success=True,
        message=(
            "Quota removed - this group can no longer use that lab"
            if restricted
            else "Quota removed - the global default applies again"
        ),
    )


# ---- Invitations ------------------------------------------------------


def _invitation_url(request: Request, token: str) -> str:
    return f"{str(request.base_url).rstrip('/')}/invite/{token}"


def _invitation_out(request: Request, invitation: Invitation, group_name: str) -> InvitationOut:
    usable, _ = invitation_service.usability(invitation)
    return InvitationOut(
        id=invitation.id,
        token=invitation.token,
        url=_invitation_url(request, invitation.token),
        group_id=invitation.group_id,
        group_name=group_name,
        created_at=invitation.created_at,
        expires_at=invitation.expires_at,
        max_uses=invitation.max_uses,
        uses_count=invitation.uses_count,
        allow_register=invitation.allow_register,
        is_active=invitation.is_active,
        is_usable=usable,
    )


@router.get("/invitations", response_model=list[InvitationOut])
def list_invitations(request: Request, db: Session = Depends(get_db)):
    rows = db.execute(
        select(Invitation, Group.name)
        .join(Group, Group.id == Invitation.group_id)
        .order_by(Invitation.created_at.desc())
    ).all()
    return [_invitation_out(request, invitation, group_name) for invitation, group_name in rows]


@router.post("/invitations", response_model=InvitationOut, status_code=201)
def create_invitation(
    payload: InvitationCreate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    group = _get_group(db, payload.group_id)
    if payload.expires_at is not None and payload.expires_at <= datetime.utcnow():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="The expiry date is already in the past"
        )

    invitation = Invitation(
        token=invitation_service.generate_token(),
        group_id=group.id,
        created_by_user_id=admin.id,
        expires_at=payload.expires_at,
        max_uses=payload.max_uses,
        allow_register=payload.allow_register,
    )
    db.add(invitation)
    db.commit()
    db.refresh(invitation)
    return _invitation_out(request, invitation, group.name)


@router.delete("/invitations/{invitation_id}", response_model=MessageOut)
def delete_invitation(invitation_id: int, db: Session = Depends(get_db)):
    """Revoke a link.

    The redemption rows go with it (CASCADE), but the enrolments they
    created stay - people who already joined are members of the group in
    their own right, and yanking a stale link must not quietly empty a
    course.
    """
    invitation = db.get(Invitation, invitation_id)
    if invitation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    db.delete(invitation)
    db.commit()
    return MessageOut(success=True, message="Invitation revoked")


@router.post("/invitations/{invitation_id}/disable", response_model=InvitationOut)
def disable_invitation(invitation_id: int, request: Request, db: Session = Depends(get_db)):
    """Switch a link off without losing the record of who used it."""
    invitation = db.get(Invitation, invitation_id)
    if invitation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    invitation.is_active = False
    db.commit()
    db.refresh(invitation)
    return _invitation_out(request, invitation, invitation.group.name)


@router.get("/invitations/{invitation_id}/redemptions", response_model=list[InvitationRedemptionOut])
def invitation_redemptions(invitation_id: int, db: Session = Depends(get_db)):
    invitation = db.get(Invitation, invitation_id)
    if invitation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    rows = db.execute(
        select(InvitationRedemption, User)
        .join(User, User.id == InvitationRedemption.user_id)
        .where(InvitationRedemption.invitation_id == invitation_id)
        .order_by(InvitationRedemption.redeemed_at)
    ).all()
    return [
        InvitationRedemptionOut(
            user_id=user.id,
            username=user.username,
            email=user.email,
            redeemed_at=redemption.redeemed_at,
        )
        for redemption, user in rows
    ]
