"""Which experiments a group - or one person - may run.

Presented throughout as a checklist of what is *enabled*, because that is
how the request arrived and how an admin thinks about it: "this course
does experiments 1 and 2, not 3". The storage underneath is the other way
up (a row means withheld - see models.ExperimentRestriction), so an
experiment added to the catalogue tomorrow is available to everyone
instead of vanishing for every group nobody remembered to tick.

Board access lives next door in admin_groups.py. The two are separate
because they answer different questions - who may hold the Cyclone at
all, versus what they may run on it - and a group can perfectly well have
one without the other.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_admin
from app.models import ExperimentRestriction, Group, User
from app.schemas import (
    ExperimentAccessUpdate,
    ExperimentOut,
    GroupExperimentAccessOut,
    MessageOut,
)
from app.services import experiments as experiment_service
from app.services.groups import ancestor_ids, member_group_ids

router = APIRouter(prefix="/admin", tags=["admin-experiments"], dependencies=[Depends(require_admin)])


def _experiment_out(experiment: experiment_service.Experiment) -> ExperimentOut:
    return ExperimentOut(
        key=experiment.key,
        name=experiment.name,
        description=experiment.description,
        boards=experiment.boards,
    )


@router.get("/experiments", response_model=list[ExperimentOut])
def list_experiments():
    """The catalogue itself. Code-defined - see services/experiments.py for
    why there is no table behind this."""
    return [_experiment_out(experiment) for experiment in experiment_service.CATALOGUE]


# ---- Per group --------------------------------------------------------


@router.get("/groups/{group_id}/experiments", response_model=list[GroupExperimentAccessOut])
def group_experiments(group_id: int, db: Session = Depends(get_db)):
    """What this group may run, and where each answer comes from.

    A block placed on a parent course reaches every term under it, so
    those are reported as inherited rather than silently shown as this
    group's own setting - otherwise unticking here would appear to do
    nothing, because the parent's row would still be in force.
    """
    group = db.get(Group, group_id)
    if group is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found")

    own = {
        row.experiment_key: row
        for row in db.scalars(
            select(ExperimentRestriction).where(ExperimentRestriction.group_id == group_id)
        ).all()
    }
    # Ancestors only - this group's own row is handled above, and
    # descendants do not restrict their parent.
    ancestors = ancestor_ids(db, {group_id}) - {group_id}
    inherited: dict[str, ExperimentRestriction] = {}
    if ancestors:
        for row in db.scalars(
            select(ExperimentRestriction).where(ExperimentRestriction.group_id.in_(ancestors))
        ).all():
            inherited.setdefault(row.experiment_key, row)

    entries = []
    for experiment in experiment_service.CATALOGUE:
        own_row = own.get(experiment.key)
        parent_row = inherited.get(experiment.key)
        blocking = own_row or parent_row
        entries.append(
            GroupExperimentAccessOut(
                experiment=_experiment_out(experiment),
                enabled=blocking is None,
                reason=blocking.reason if blocking else None,
                inherited_from_group_id=(
                    parent_row.group_id if own_row is None and parent_row else None
                ),
                inherited_from_group_name=(
                    parent_row.group.name if own_row is None and parent_row else None
                ),
            )
        )
    return entries


@router.put("/groups/{group_id}/experiments/{experiment_key}", response_model=MessageOut)
def set_group_experiment(
    group_id: int,
    experiment_key: str,
    payload: ExperimentAccessUpdate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Enable or withhold one experiment for one group.

    Idempotent in both directions: enabling something already enabled
    removes nothing and still answers 200, which is what lets the UI send
    the whole checklist's current state without diffing it first.
    """
    group = db.get(Group, group_id)
    if group is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found")
    experiment = experiment_service.BY_KEY.get(experiment_key)
    if experiment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown experiment")

    existing = db.scalar(
        select(ExperimentRestriction).where(
            ExperimentRestriction.experiment_key == experiment_key,
            ExperimentRestriction.group_id == group_id,
        )
    )

    if payload.enabled:
        if existing is not None:
            db.delete(existing)
            db.commit()
        return MessageOut(
            success=True, message=f'"{experiment.name}" is available to {group.name}'
        )

    if existing is not None:
        existing.reason = payload.reason
        db.commit()
        return MessageOut(success=True, message=f'"{experiment.name}" withheld from {group.name}')

    db.add(
        ExperimentRestriction(
            experiment_key=experiment_key,
            group_id=group_id,
            reason=payload.reason,
            created_by_user_id=admin.id,
            created_at=datetime.utcnow(),
        )
    )
    try:
        db.commit()
    except IntegrityError:
        # Two admins unticking the same box at once. The other one won and
        # the restriction exists, which is what was asked for.
        db.rollback()
    return MessageOut(success=True, message=f'"{experiment.name}" withheld from {group.name}')


# ---- Per person -------------------------------------------------------


@router.get("/users/{user_id}/experiments", response_model=list[GroupExperimentAccessOut])
def user_experiments(user_id: int, db: Session = Depends(get_db)):
    """What one person may run, and whether it is their own restriction.

    A per-user row is an override for an individual - the resit student
    who needs the experiment their cohort skipped, or the one being kept
    off it. Blocks reaching them through a group are shown as inherited
    from that group, so it is obvious which lever to pull.
    """
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    own = {
        row.experiment_key: row
        for row in db.scalars(
            select(ExperimentRestriction).where(ExperimentRestriction.user_id == user_id)
        ).all()
    }
    group_ids = member_group_ids(db, user_id)
    scope = ancestor_ids(db, group_ids) if group_ids else set()
    inherited: dict[str, ExperimentRestriction] = {}
    if scope:
        for row in db.scalars(
            select(ExperimentRestriction).where(ExperimentRestriction.group_id.in_(scope))
        ).all():
            inherited.setdefault(row.experiment_key, row)

    entries = []
    for experiment in experiment_service.CATALOGUE:
        own_row = own.get(experiment.key)
        group_row = inherited.get(experiment.key)
        blocking = own_row or group_row
        entries.append(
            GroupExperimentAccessOut(
                experiment=_experiment_out(experiment),
                enabled=blocking is None,
                reason=blocking.reason if blocking else None,
                inherited_from_group_id=(
                    group_row.group_id if own_row is None and group_row else None
                ),
                inherited_from_group_name=(
                    group_row.group.name if own_row is None and group_row else None
                ),
            )
        )
    return entries


@router.put("/users/{user_id}/experiments/{experiment_key}", response_model=MessageOut)
def set_user_experiment(
    user_id: int,
    experiment_key: str,
    payload: ExperimentAccessUpdate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Withhold or restore one experiment for one person.

    Enabling here only clears *their own* row. A block coming from their
    course stays, because this endpoint cannot speak for the group - the
    answer to "why is it still off" is on the group, and the response
    says so rather than reporting a success that changed nothing.
    """
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    experiment = experiment_service.BY_KEY.get(experiment_key)
    if experiment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown experiment")

    existing = db.scalar(
        select(ExperimentRestriction).where(
            ExperimentRestriction.experiment_key == experiment_key,
            ExperimentRestriction.user_id == user_id,
        )
    )

    if payload.enabled:
        if existing is not None:
            db.delete(existing)
            db.commit()
        still_blocked = experiment_key in experiment_service.blocked_keys(db, user)
        if still_blocked:
            return MessageOut(
                success=True,
                message=(
                    f'Personal block removed, but "{experiment.name}" is still withheld by one of '
                    f"{user.username}'s groups - change it there."
                ),
            )
        return MessageOut(
            success=True, message=f'"{experiment.name}" is available to {user.username}'
        )

    if existing is not None:
        existing.reason = payload.reason
        db.commit()
        return MessageOut(
            success=True, message=f'"{experiment.name}" withheld from {user.username}'
        )

    db.add(
        ExperimentRestriction(
            experiment_key=experiment_key,
            user_id=user_id,
            reason=payload.reason,
            created_by_user_id=admin.id,
            created_at=datetime.utcnow(),
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
    return MessageOut(success=True, message=f'"{experiment.name}" withheld from {user.username}')
