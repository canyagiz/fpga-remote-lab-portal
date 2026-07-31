"""Asking to join a group, and answering.

Enrolment used to be one-directional: an admin created an invitation link
and sent it to people they already knew about (see admin_groups.py). That
covers the start of term and nothing else. The student who registers in
week three, finds the board their course uses is restricted, and has
nobody to ask is the case this exists for.

Two routers, because the two halves have genuinely different audiences:

  * `router` - any logged-in account. Browse the groups that have opted
    into being asked, apply to one, withdraw.
  * `review_router` - instructors and admins. The inbox, scoped so an
    instructor only ever sees applications to the groups they teach.

Nothing here can enrol anyone by itself. An application is a request; a
human approves it. That is the whole difference between this and an
invitation link, and it is why a group can be listed publicly without
that listing being a way in.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user, require_instructor
from app.models import (
    Group,
    GroupJoinRequest,
    JoinRequestStatus,
    User,
    UserRole,
    user_groups,
)
from app.schemas import (
    JoinableGroupOut,
    JoinRequestCreate,
    JoinRequestDecision,
    JoinRequestOut,
    MessageOut,
)
from app.services.groups import descendant_ids, member_group_ids, taught_group_ids

router = APIRouter(prefix="/groups", tags=["groups"])
review_router = APIRouter(
    prefix="/group-requests", tags=["group-requests"], dependencies=[Depends(require_instructor)]
)


def _request_out(request: GroupJoinRequest) -> JoinRequestOut:
    return JoinRequestOut(
        id=request.id,
        group_id=request.group_id,
        group_name=request.group.name,
        user_id=request.user_id,
        username=request.user.username,
        email=request.user.email,
        status=request.status,
        message=request.message,
        created_at=request.created_at,
        decided_at=request.decided_at,
        decided_by_username=request.decided_by.username if request.decided_by else None,
        decision_note=request.decision_note,
    )


def _reviewable_group_ids(db: Session, user: User) -> set[int] | None:
    """Groups whose applications this user may act on. None = all of them.

    Same shape and same reasoning as services/groups.py::
    instructor_scope_group_ids - an instructor assigned an umbrella
    reviews for everything under it, and None for an admin lets callers
    skip the filter rather than build an IN over every group.
    """
    if user.role is UserRole.admin:
        return None
    return descendant_ids(db, taught_group_ids(db, user.id))


# ---- The applicant's side ---------------------------------------------


@router.get("/open", response_model=list[JoinableGroupOut])
def joinable_groups(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Groups that have opted into being asked, with the caller's own state.

    A guest gets an empty list rather than a 403: they have no account to
    enrol, and the honest answer to "which courses can I join" for someone
    who has not registered is "none yet", not an error.
    """
    if user.is_guest:
        return []

    groups = db.scalars(
        select(Group).where(Group.is_open_for_requests.is_(True)).order_by(Group.name)
    ).all()
    if not groups:
        return []

    member_of = member_group_ids(db, user.id)
    mine = {
        request.group_id: request
        for request in db.scalars(
            select(GroupJoinRequest).where(GroupJoinRequest.user_id == user.id)
        ).all()
    }

    entries = []
    for group in groups:
        request = mine.get(group.id)
        entries.append(
            JoinableGroupOut(
                id=group.id,
                name=group.name,
                description=group.description,
                is_member=group.id in member_of,
                request_status=request.status if request else None,
                request_id=request.id if request else None,
                # Only carried back for a refusal - on an approval the
                # membership itself is the answer, and an internal note
                # attached to a yes is not the applicant's business.
                decision_note=(
                    request.decision_note
                    if request and request.status is JoinRequestStatus.rejected
                    else None
                ),
            )
        )
    return entries


@router.post("/{group_id}/join-request", response_model=JoinableGroupOut, status_code=201)
def apply_to_group(
    group_id: int,
    payload: JoinRequestCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Ask to be let into a group.

    Re-applying after a refusal reuses the same row rather than adding
    another - see models.GroupJoinRequest. Re-applying while one is
    already pending is a no-op that returns the existing state, so a
    double-click does not read as an error to the person who made it.
    """
    if user.is_guest:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Register for a free account to join a course group.",
        )

    group = db.get(Group, group_id)
    # A group that has not opted in is treated as though it did not exist,
    # rather than answering 403 - the difference between "no" and "no, and
    # by the way this course is real" is exactly what the opt-in is for.
    if group is None or not group.is_open_for_requests:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found")

    if group_id in member_group_ids(db, user.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="You are already in this group"
        )

    existing = db.scalar(
        select(GroupJoinRequest).where(
            GroupJoinRequest.group_id == group_id, GroupJoinRequest.user_id == user.id
        )
    )
    if existing is not None and existing.status is JoinRequestStatus.pending:
        return JoinableGroupOut(
            id=group.id,
            name=group.name,
            description=group.description,
            is_member=False,
            request_status=existing.status,
            request_id=existing.id,
        )

    if existing is not None:
        # Reopening a decided row: the previous decision is cleared, or the
        # inbox would show a fresh application already stamped "rejected
        # by X last term".
        existing.status = JoinRequestStatus.pending
        existing.message = payload.message
        existing.created_at = datetime.utcnow()
        existing.decided_at = None
        existing.decided_by_user_id = None
        existing.decision_note = None
        request = existing
    else:
        request = GroupJoinRequest(
            group_id=group_id, user_id=user.id, message=payload.message
        )
        db.add(request)

    try:
        db.commit()
    except IntegrityError:
        # Two clicks racing each other into the unique constraint. The
        # other one won and the request exists, which is what was wanted.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="You have already applied to this group"
        )
    db.refresh(request)
    return JoinableGroupOut(
        id=group.id,
        name=group.name,
        description=group.description,
        is_member=False,
        request_status=request.status,
        request_id=request.id,
    )


@router.delete("/join-requests/{request_id}", response_model=MessageOut)
def withdraw_request(
    request_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """Take back your own pending application.

    Deleted rather than marked withdrawn: unlike a decision, which both
    sides may need to refer back to, an application nobody acted on has
    nothing worth keeping, and leaving it would block re-applying later.
    """
    request = db.get(GroupJoinRequest, request_id)
    if request is None or request.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")
    if request.status is not JoinRequestStatus.pending:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That request has already been decided",
        )
    db.delete(request)
    db.commit()
    return MessageOut(success=True, message="Request withdrawn")


@router.get("/my-requests", response_model=list[JoinableGroupOut])
def my_requests(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Every application the caller has made, including to groups that
    have since stopped accepting them - which /open would no longer
    list, leaving someone's pending application invisible to them."""
    if user.is_guest:
        return []
    member_of = member_group_ids(db, user.id)
    requests = db.scalars(
        select(GroupJoinRequest)
        .where(GroupJoinRequest.user_id == user.id)
        .order_by(GroupJoinRequest.created_at.desc())
    ).all()
    return [
        JoinableGroupOut(
            id=request.group_id,
            name=request.group.name,
            description=request.group.description,
            is_member=request.group_id in member_of,
            request_status=request.status,
            request_id=request.id,
            decision_note=(
                request.decision_note
                if request.status is JoinRequestStatus.rejected
                else None
            ),
        )
        for request in requests
    ]


# ---- The reviewer's side ----------------------------------------------


@review_router.get("", response_model=list[JoinRequestOut])
def list_requests(
    request_status: JoinRequestStatus | None = Query(default=JoinRequestStatus.pending),
    db: Session = Depends(get_db),
    user: User = Depends(require_instructor),
):
    """The review inbox. Defaults to pending, which is the only state that
    needs anyone to do anything; pass request_status to look at decided
    ones, or leave it empty for all."""
    query = select(GroupJoinRequest)
    scope = _reviewable_group_ids(db, user)
    if scope is not None:
        if not scope:
            return []
        query = query.where(GroupJoinRequest.group_id.in_(scope))
    if request_status is not None:
        query = query.where(GroupJoinRequest.status == request_status)
    requests = db.scalars(query.order_by(GroupJoinRequest.created_at)).all()
    return [_request_out(request) for request in requests]


def _load_for_review(db: Session, request_id: int, user: User) -> GroupJoinRequest:
    request = db.get(GroupJoinRequest, request_id)
    if request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")
    scope = _reviewable_group_ids(db, user)
    # 404 rather than 403 for a group outside their scope: an instructor
    # should not be able to probe for which other courses exist by
    # walking request ids.
    if scope is not None and request.group_id not in scope:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")
    if request.status is not JoinRequestStatus.pending:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"That request was already {request.status.value}",
        )
    return request


@review_router.post("/{request_id}/approve", response_model=JoinRequestOut)
def approve_request(
    request_id: int,
    payload: JoinRequestDecision,
    db: Session = Depends(get_db),
    user: User = Depends(require_instructor),
):
    """Approve, and enrol them in the same transaction.

    Approving without adding the membership would leave the applicant
    looking at a yes while still locked out of everything the group
    grants - the exact confusion this feature exists to remove.
    """
    request = _load_for_review(db, request_id, user)

    already = db.scalar(
        select(func.count())
        .select_from(user_groups)
        .where(
            user_groups.c.group_id == request.group_id,
            user_groups.c.user_id == request.user_id,
        )
    )
    if not already:
        db.execute(
            insert(user_groups).values(user_id=request.user_id, group_id=request.group_id)
        )

    request.status = JoinRequestStatus.approved
    request.decided_at = datetime.utcnow()
    request.decided_by_user_id = user.id
    request.decision_note = payload.note
    db.commit()
    db.refresh(request)
    return _request_out(request)


@review_router.post("/{request_id}/reject", response_model=JoinRequestOut)
def reject_request(
    request_id: int,
    payload: JoinRequestDecision,
    db: Session = Depends(get_db),
    user: User = Depends(require_instructor),
):
    request = _load_for_review(db, request_id, user)
    request.status = JoinRequestStatus.rejected
    request.decided_at = datetime.utcnow()
    request.decided_by_user_id = user.id
    request.decision_note = payload.note
    db.commit()
    db.refresh(request)
    return _request_out(request)
