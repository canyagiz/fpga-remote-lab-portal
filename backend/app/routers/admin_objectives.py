"""Admin CRUD for the completion criteria of each board and mode.

Kept out of the code that evaluates them on purpose: what a criterion
*counts* is a property of the hardware traffic and belongs in
services/objectives.py, but how many of them, worded how, and whether
each is required is a teaching decision that changes between courses and
should never need a deploy.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_admin
from app.models import Lab, LabObjective, ObjectiveMetric, ReservationAccessType
from app.schemas import (
    LabObjectiveCreate,
    LabObjectiveOut,
    LabObjectiveUpdate,
    MessageOut,
    ObjectiveMetricOut,
)

router = APIRouter(prefix="/admin", tags=["admin-objectives"], dependencies=[Depends(require_admin)])


# The catalogue the admin UI turns into a menu. Every entry here has a
# matching branch in services/objectives.py::_apply (or, for the bitstream
# one, in the upload proxy) - if you add a member to ObjectiveMetric
# without teaching the proxy to derive it, this list is where it becomes
# obvious, because the description has nothing true to say.
_METRIC_CATALOGUE: tuple[tuple[ObjectiveMetric, str, str, str], ...] = (
    (
        ObjectiveMetric.inference_completed,
        "Inferences completed",
        "Counts each time the board returns a classification result on its LEDs. "
        "Repeated polls of the same result are not counted twice.",
        "Arty Z7 (MNIST demo)",
    ),
    (
        ObjectiveMetric.inference_custom_drawing,
        "Inferences on a self-drawn digit",
        "Same as above, but only for runs where the image sent to the board was "
        "one the student drew themselves rather than a preset MNIST digit.",
        "Arty Z7 (MNIST demo)",
    ),
    (
        ObjectiveMetric.drawing_created,
        "Digits drawn",
        "Counts each digit the student draws on the canvas, whether or not it is "
        "later sent to the board.",
        "Arty Z7 (MNIST demo)",
    ),
    (
        ObjectiveMetric.bitstream_programmed_ok,
        "Own bitstreams programmed",
        "Counts uploads the hardware host confirmed it programmed onto the FPGA. "
        "A rejected file does not count.",
        "Any board, Lab mode",
    ),
    (
        ObjectiveMetric.experiment_programmed,
        "Experiments programmed",
        "How many of the board's pre-built experiments (invert, sharpening, edge "
        "detection) were loaded at least once.",
        "Cyclone boards (image-processing demo)",
    ),
    (
        ObjectiveMetric.images_visited,
        "Distinct images viewed",
        "How many different images of the input carousel were shown. Moving back "
        "and forth between the same two does not raise it.",
        "Cyclone boards (image-processing demo)",
    ),
)


def _to_objective_out(objective: LabObjective) -> LabObjectiveOut:
    return LabObjectiveOut(
        id=objective.id,
        lab_id=objective.lab_id,
        access_type=objective.access_type,
        key=objective.key,
        label=objective.label,
        metric=objective.metric,
        target=objective.target,
        order_index=objective.order_index,
        is_required=objective.is_required,
        enabled=objective.enabled,
    )


def _get_objective(db: Session, objective_id: int) -> LabObjective:
    objective = db.get(LabObjective, objective_id)
    if objective is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Objective not found")
    return objective


@router.get("/objective-metrics", response_model=list[ObjectiveMetricOut])
def list_metrics():
    return [
        ObjectiveMetricOut(metric=metric, label=label, description=description, applies_to=applies)
        for metric, label, description, applies in _METRIC_CATALOGUE
    ]


@router.get("/objectives", response_model=list[LabObjectiveOut])
def list_objectives(
    lab_id: int | None = None,
    access_type: ReservationAccessType | None = None,
    db: Session = Depends(get_db),
):
    query = select(LabObjective)
    if lab_id is not None:
        query = query.where(LabObjective.lab_id == lab_id)
    if access_type is not None:
        query = query.where(LabObjective.access_type == access_type)
    query = query.order_by(
        LabObjective.lab_id, LabObjective.access_type, LabObjective.order_index, LabObjective.id
    )
    return [_to_objective_out(o) for o in db.scalars(query)]


@router.post("/objectives", response_model=LabObjectiveOut, status_code=201)
def create_objective(payload: LabObjectiveCreate, db: Session = Depends(get_db)):
    if db.get(Lab, payload.lab_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lab not found")
    objective = LabObjective(
        lab_id=payload.lab_id,
        access_type=payload.access_type,
        key=payload.key,
        label=payload.label,
        metric=payload.metric,
        target=payload.target,
        order_index=payload.order_index,
        is_required=payload.is_required,
        enabled=payload.enabled,
    )
    db.add(objective)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This board already has a criterion with that key in this mode - edit it instead",
        )
    db.refresh(objective)
    return _to_objective_out(objective)


@router.patch("/objectives/{objective_id}", response_model=LabObjectiveOut)
def update_objective(
    objective_id: int, payload: LabObjectiveUpdate, db: Session = Depends(get_db)
):
    objective = _get_objective(db, objective_id)
    # The key is deliberately not editable: sessions already in flight
    # carry their tallies against it, and renaming it mid-course would
    # orphan them. Retire the criterion and add a new one instead.
    for field, value in payload.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(objective, field, value)
    db.commit()
    db.refresh(objective)
    return _to_objective_out(objective)


@router.delete("/objectives/{objective_id}", response_model=MessageOut)
def delete_objective(objective_id: int, db: Session = Depends(get_db)):
    objective = _get_objective(db, objective_id)
    db.delete(objective)
    db.commit()
    return MessageOut(success=True, message="Criterion deleted")
